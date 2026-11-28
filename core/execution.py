"""
Egzekucja: otwieranie/zamykanie pozycji, zarządzanie TP/SL (polling-based),
integracja z giełdą lub paper traderem.
"""
import time
import logging
import asyncio
import uuid
from typing import Optional
from core.portfolio import Portfolio, Position
from strategies.base import Signal

log = logging.getLogger("execution")


class Executor:
    def __init__(self, cfg, exchange, portfolio: Portfolio, risk=None, paper=None):
        self.cfg = cfg
        self.exchange = exchange
        self.portfolio = portfolio
        self.risk = risk
        self.paper = paper
        self.mode = cfg.mode

    async def open_position(self, signal: Signal, size_base: float, symbol: str) -> Optional[Position]:
        side_ccxt = "buy" if signal.side == "long" else "sell"
        notional = size_base * signal.entry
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
            max_hold_bars=self.cfg.strategy.max_hold_bars,
        )

        if self.mode == "paper":
            # symulacja: fill po cenie wejścia (z małym slippage)
            fill = signal.entry
            pos.entry = fill
            self.portfolio.open_position(pos)
            log.info("PAPER OPEN %s %s size=%.6f entry=%.4f sl=%.4f tp=%.4f",
                     pos.id, pos.side, pos.size, pos.entry, pos.stop_loss, pos.take_profit)
            return pos

        # testnet / live: realne zlecenie market
        try:
            order = await self.exchange.create_order(
                symbol, side_ccxt, "market", size_base,
                params={"reduceOnly": False},
            )
            fill_price = float(order.get("average") or order.get("price") or signal.entry)
            pos.entry = fill_price
            self.portfolio.open_position(pos)
            # zlecenia SL/TP (stop market) - best effort
            await self._place_exit_orders(pos, symbol)
            log.info("LIVE OPEN %s %s size=%.6f fill=%.4f", pos.id, pos.side, pos.size, fill_price)
            return pos
        except Exception as e:
            log.error("open_position failed: %s", e)
            return None

    async def _place_exit_orders(self, pos: Position, symbol: str):
        """Zlecenia stop-loss i take-profit (reduceOnly)."""
        try:
            if pos.side == "long":
                sl_side, tp_side = "sell", "sell"
            else:
                sl_side, tp_side = "buy", "buy"
            await self.exchange.create_order(
                symbol, sl_side, "stop_market", pos.size,
                params={"stopPrice": pos.stop_loss, "reduceOnly": True},
            )
            await self.exchange.create_order(
                symbol, tp_side, "take_profit_market", pos.size,
                params={"stopPrice": pos.take_profit, "reduceOnly": True},
            )
        except Exception as e:
            log.warning("exit orders failed (polling fallback): %s", e)

    async def manage_positions(self, price: float, bar_index: int):
        """Sprawdza TP/SL/time-exit dla otwartych pozycji."""
        for pos in list(self.portfolio.positions):
            pos.bars_held += 1
            hit_tp = (pos.side == "long" and price >= pos.take_profit) or \
                     (pos.side == "short" and price <= pos.take_profit)
            hit_sl = (pos.side == "long" and price <= pos.stop_loss) or \
                     (pos.side == "short" and price >= pos.stop_loss)
            time_exit = pos.bars_held >= pos.max_hold_bars

            if hit_tp:
                await self._close(pos, price, "take_profit")
            elif hit_sl:
                await self._close(pos, price, "stop_loss")
            elif time_exit:
                await self._close(pos, price, "time_exit")

    async def _close(self, pos: Position, price: float, reason: str):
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
        # anuluj ewent. wiszące zlecenia
        if self.mode != "paper":
            try:
                await self.exchange.cancel_all_orders(pos.symbol) if hasattr(self.exchange, "cancel_all_orders") else None
            except Exception:
                pass
