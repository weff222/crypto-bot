"""
Egzekucja: otwieranie/zamykanie pozycji, trailing stop, TP/SL, time-exit.
Paper: symulacja fillu. Testnet/live: zlecenia market + reduceOnly.

Zarządzanie otwartą pozycją odbywa się przez PositionManager (breakeven,
partial TP, cut, time-exit). Tutaj tylko wykonujemy jego decyzje.
"""
import logging
import time
from typing import Optional, Dict, Set, List

from core.portfolio import Portfolio, Position
from core.position_manager import PositionManager, Action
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
        self.pm = PositionManager(cfg)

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
            initial_risk=abs(signal.entry - signal.stop_loss),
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
            pos.initial_risk = abs(pos.entry - pos.stop_loss)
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
    def _position_range(self, pos: Position, price: float, candles) -> tuple:
        """Knoty bieżącej świecy tylko wtedy, gdy pozycja była otwarta przed jej startem."""
        if not candles:
            return price, price
        last = candles[-1]
        try:
            candle_start = float(last["timestamp"]) / 1000.0
        except Exception:
            return price, price
        if pos.opened_at >= candle_start:
            return price, price
        hi = max(float(last.get("high") or price), price)
        lo = min(float(last.get("low") or price), price)
        return hi, lo

    async def manage_all(self, prices: Dict[str, float], new_candle_symbols: Set[str],
                         atrs: Optional[Dict[str, float]] = None,
                         ind_cache: Optional[Dict[str, dict]] = None,
                         candles_map: Optional[Dict[str, list]] = None):
        """Wywoływane raz na cykl. bars_held rośnie tylko przy nowej zamkniętej świecy."""
        atrs = atrs or {}
        ind_cache = ind_cache or {}
        candles_map = candles_map or {}
        for pos in list(self.portfolio.positions):
            price = prices.get(pos.symbol)
            if price is None or price <= 0:
                continue
            if pos.symbol in new_candle_symbols:
                pos.bars_held += 1
            atr = atrs.get(pos.symbol) or pos.atr
            hi, lo = self._position_range(pos, price, candles_map.get(pos.symbol))
            actions = self.pm.review(
                pos, price, atr=atr,
                ind=ind_cache.get(pos.symbol),
                closed_candles=(candles_map.get(pos.symbol) or [])[:-1],
                high=hi, low=lo,
            )
            await self._apply_actions(pos, actions, price)

    async def _apply_actions(self, pos: Position, actions: List[Action], price: float):
        for a in actions:
            if a.kind == "sl":
                if pos.status == "open" and a.new_sl > 0:
                    pos.stop_loss = a.new_sl
                    log.info("SL %s %s -> %.6g (%s)", pos.id, pos.symbol, a.new_sl, a.reason)
                continue
            if a.kind == "partial":
                await self.partial_close(pos, a.qty, a.price or price, a.reason)
                continue
            if a.kind == "close":
                await self._close(pos, a.price or price, a.reason)
                return

    async def partial_close(self, pos: Position, qty_frac: float, price: float, reason: str):
        if pos.status != "open" or qty_frac <= 0:
            return
        qty = pos.size * min(1.0, qty_frac)
        if qty <= 0:
            return
        if self.mode != "paper":
            side = "sell" if pos.side == "long" else "buy"
            try:
                await self.exchange.create_order(pos.symbol, side, "market", qty,
                                                 params={"reduceOnly": True})
            except Exception as e:
                log.error("partial close failed %s: %s", pos.id, e)
                return
        self.portfolio.partial_close(pos, price, qty, reason)
        if self.risk is not None:
            self.risk.note_partial(pos.symbol)

    async def apply_ai_action(self, pos: Position, action: str, price: float,
                              atr: float, reason: str = ""):
        """Decyzja AI dla otwartej pozycji. Nie zwiększa pozycji i nie oddala SL."""
        action = (action or "").lower()
        if action == "close":
            await self._close(pos, price, "ai_close")
        elif action == "partial":
            await self.partial_close(pos, 0.5, price, "ai_partial")
        elif action == "trail" and atr > 0:
            cost = self.pm._breakeven_sl(pos)
            if pos.side == "long":
                new_sl = max(pos.stop_loss, price - 0.8 * atr, cost)
                if new_sl > pos.stop_loss:
                    pos.stop_loss = new_sl
                    pos.trail_active = True
            else:
                new_sl = min(pos.stop_loss, price + 0.8 * atr, cost)
                if new_sl < pos.stop_loss:
                    pos.stop_loss = new_sl
                    pos.trail_active = True
        if reason:
            pos.ai_reason = (pos.ai_reason + " | AI: " + reason)[-400:]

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
            # posprzątaj drugie zlecenie reduceOnly (SL/TP)
            try:
                orders = await self.exchange.fetch_open_orders(pos.symbol)
                for o in orders or []:
                    await self.exchange.cancel_order(o.get("id"), pos.symbol)
            except Exception as e:
                log.debug("cancel exit orders %s: %s", pos.symbol, e)
        self.portfolio.close_position(pos, price, reason)
        if self.risk is not None:
            self.risk.record_trade_result(pos.pnl, pos.symbol)
        log.info("CLOSE %s %s %s @ %.6g pnl=%+.4f R=%+.2f (%s)",
                 pos.id, pos.side, pos.symbol, price, pos.pnl, pos.r_now(price), reason)

    # ---------- backtest ----------
    async def manage_positions(self, price: float, bar_index: int, atr: Optional[float] = None,
                               high: Optional[float] = None, low: Optional[float] = None,
                               ind: Optional[dict] = None, candles=None):
        """Wariant dla backtestu: jedna świeca, jedna cena/symbol, te same reguły co live."""
        for pos in list(self.portfolio.positions):
            pos.bars_held += 1
            actions = self.pm.review(
                pos, price, atr=atr or pos.atr, ind=ind,
                closed_candles=(candles or [])[:-1],
                high=high, low=low,
            )
            await self._apply_actions(pos, actions, price)
