"""
Egzekucja: otwieranie/zamykanie pozycji, trailing stop, TP/SL, time-exit.
Paper: symulacja fillu. Testnet/live: zlecenia market + reduceOnly.
"""
import logging
import time
from typing import Optional, Dict, Set

from core.portfolio import Portfolio, Position
from strategies.base import Signal

log = logging.getLogger("execution")


class Executor:
    def __init__(self, cfg, exchange, portfolio: Portfolio, risk=None, paper=None):
        self.cfg = cfg
        self.exchange = exchange
        self.portfolio = portfolio
        self.risk = risk
        self.paper = paper if paper is not None else (cfg.mode == "paper")
        self.mode = cfg.mode

    # ---------- otwieranie ----------
    async def open_position(self, signal: Signal, size_base: float, symbol: str,
                            atr: float = 0.0, max_hold_bars: Optional[int] = None,
                            strategy: str = "", ai_reason: str = "",
                            max_hold_sec: float = 0.0) -> Optional[Position]:
        side_ccxt = "buy" if signal.side == "long" else "sell"
        notional = size_base * signal.entry
        if notional <= 0 or size_base <= 0:
            return None
        if atr <= 0:
            atr = abs(signal.entry - signal.stop_loss) / max(self.cfg.strategy.sl_atr_mult, 1e-9)

        pos = Position(
            id=self.portfolio.new_id(),
            symbol=symbol,
            side=signal.side,
            entry=signal.entry,
            size=size_base,
            notional=notional,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            opened_at=time.time(),
            max_hold_bars=max_hold_bars or self.cfg.strategy.max_hold_bars,
            atr=atr,
            initial_stop=signal.stop_loss,
            peak_price=signal.entry,
            strategy=strategy,
            confidence=signal.confidence,
            ai_reason=ai_reason,
            max_hold_sec=max_hold_sec or 0.0,
        )

        if self.mode == "paper":
            self.portfolio.open_position(pos)
            log.info("PAPER OPEN %s %s %s size=%.6f entry=%.6g sl=%.6g tp=%.6g",
                     pos.id, pos.side, symbol, pos.size, pos.entry, pos.stop_loss, pos.take_profit)
            return pos

        # testnet / live: realne zlecenie market
        try:
            order = await self.exchange.create_order(
                symbol, side_ccxt, "market", size_base,
                params={"reduceOnly": False},
            )
            fill_price = float(order.get("average") or order.get("price") or signal.entry)
            # przesuń SL/TP proporcjonalnie do realnego fillu
            delta = fill_price - signal.entry
            pos.entry = fill_price
            pos.stop_loss = signal.stop_loss + delta
            pos.take_profit = signal.take_profit + delta
            pos.initial_stop = pos.stop_loss
            pos.peak_price = fill_price
            pos.notional = size_base * fill_price
            self.portfolio.open_position(pos)
            await self._place_exit_orders(pos, symbol)
            log.info("LIVE OPEN %s %s %s size=%.6f fill=%.6g", pos.id, pos.side, symbol, pos.size, fill_price)
            return pos
        except Exception as e:
            log.error("open_position failed %s: %s", symbol, e)
            return None

    async def _place_exit_orders(self, pos: Position, symbol: str):
        try:
            exit_side = "sell" if pos.side == "long" else "buy"
            await self.exchange.create_order(
                symbol, exit_side, "stop_market", pos.size,
                params={"stopPrice": pos.stop_loss, "reduceOnly": True},
            )
            await self.exchange.create_order(
                symbol, exit_side, "take_profit_market", pos.size,
                params={"stopPrice": pos.take_profit, "reduceOnly": True},
            )
        except Exception as e:
            log.warning("exit orders failed (polling fallback): %s", e)

    # ---------- zarządzanie ----------
    def _update_trailing(self, pos: Position, high: float, low: float, atr: float):
        """Ratchet trailing stop po osiągnięciu progu aktywacji."""
        cfg = self.cfg.strategy
        if atr is None or atr <= 0:
            atr = pos.atr or abs(pos.entry - pos.initial_stop) or 1e-9
        pos.atr = atr
        if pos.side == "long":
            if high >= pos.entry + cfg.trail_activate_atr * atr or pos.trail_active:
                pos.trail_active = True
                pos.peak_price = max(pos.peak_price or pos.entry, high)
                new_sl = pos.peak_price - cfg.trail_dist_atr * atr
                if new_sl > pos.stop_loss:
                    pos.stop_loss = new_sl
        else:
            if low <= pos.entry - cfg.trail_activate_atr * atr or pos.trail_active:
                pos.trail_active = True
                pos.peak_price = min(pos.peak_price or pos.entry, low)
                new_sl = pos.peak_price + cfg.trail_dist_atr * atr
                if new_sl < pos.stop_loss or pos.stop_loss <= 0:
                    pos.stop_loss = new_sl

    def _check_exit(self, pos: Position, high: float, low: float, close: float):
        """Zwraca (exit_price, reason) albo (None, None)."""
        if pos.side == "long":
            if low <= pos.stop_loss:
                return min(pos.stop_loss, close), ("trailing" if pos.trail_active else "stop_loss")
            if high >= pos.take_profit:
                return pos.take_profit, "take_profit"
        else:
            if high >= pos.stop_loss:
                return max(pos.stop_loss, close), ("trailing" if pos.trail_active else "stop_loss")
            if low <= pos.take_profit:
                return pos.take_profit, "take_profit"
        if pos.bars_held >= pos.max_hold_bars:
            return close, "time_exit"
        return None, None

    async def manage_all(self, prices: Dict[str, float], new_candle_symbols: Set[str],
                         atrs: Optional[Dict[str, float]] = None):
        """Wywoływane raz na cykl. bars_held rośnie tylko przy nowej świecy."""
        atrs = atrs or {}
        for pos in list(self.portfolio.positions):
            price = prices.get(pos.symbol)
            if price is None or price <= 0:
                continue
            atr = atrs.get(pos.symbol, pos.atr)
            hold_sec = getattr(pos, "max_hold_sec", 0) or 0
            if hold_sec and (time.time() - pos.opened_at) >= hold_sec:
                if pos.side == "long":
                    pct_now = (price - pos.entry) / pos.entry * 100 if pos.entry else 0.0
                else:
                    pct_now = (pos.entry - price) / pos.entry * 100 if pos.entry else 0.0
                extends = getattr(pos, "hold_extends", 0)
                # zysk powyżej opłat — zamknij; strata — daj jeszcze chwilę, max 3 razy
                if pct_now >= 0.08 or extends >= 3:
                    await self._close(pos, price, "time_exit")
                    continue
                pos.hold_extends = extends + 1
                pos.max_hold_sec = hold_sec + 45
            if pos.symbol in new_candle_symbols:
                pos.bars_held += 1
            # do trailingu używamy ceny; high/low = price (live, brak OHLC w tym momencie)
            self._update_trailing(pos, price, price, atr)
            exit_price, reason = self._check_exit(pos, price, price, price)
            if exit_price is not None:
                await self._close(pos, exit_price, reason)

    async def manage_positions(self, price: float, bar_index: int, atr: Optional[float] = None,
                               high: Optional[float] = None, low: Optional[float] = None):
        """Wariant dla backtestu (jedna świeca, jedna cena/symbol)."""
        hi = high if high is not None else price
        lo = low if low is not None else price
        for pos in list(self.portfolio.positions):
            pos.bars_held += 1
            self._update_trailing(pos, hi, lo, atr if atr else pos.atr)
            exit_price, reason = self._check_exit(pos, hi, lo, price)
            if exit_price is not None:
                await self._close(pos, exit_price, reason)

    async def _close(self, pos: Position, price: float, reason: str):
        if pos.status != "open":
            return
        if self.mode != "paper":
            side = "sell" if pos.side == "long" else "buy"
            try:
                await self.exchange.create_order(pos.symbol, side, "market", pos.size,
                                                params={"reduceOnly": True})
            except Exception as e:
                log.error("close order failed %s: %s", pos.id, e)
                return
        self.portfolio.close_position(pos, price, reason)
        if self.risk is not None:
            self.risk.record_trade_result(pos.pnl)
        log.info("CLOSE %s %s %s @ %.6g pnl=%+.4f (%s)",
                 pos.id, pos.side, pos.symbol, price, pos.pnl, reason)
