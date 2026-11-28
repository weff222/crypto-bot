"""
Śledzenie pozycji i PnL.
Position: otwarta pozycja z entry, side, size, sl, tp, opened_at.
Portfolio: equity, realized pnl, lista pozycji, equity curve.
Multi-symbol: equity liczone z last_prices per symbol.
"""
import time
import logging
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict, Union

log = logging.getLogger("portfolio")


@dataclass
class Position:
    id: str
    symbol: str
    side: str
    entry: float
    size: float
    notional: float
    stop_loss: float
    take_profit: float
    opened_at: float
    max_hold_bars: int
    bars_held: int = 0
    status: str = "open"
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None
    closed_at: Optional[float] = None
    pnl: float = 0.0
    fee: float = 0.0

    def unrealized_pnl(self, price: float) -> float:
        if self.side == "long":
            return (price - self.entry) * self.size
        return (self.entry - price) * self.size

    def to_dict(self):
        return asdict(self)


class Portfolio:
    def __init__(self, initial_capital: float, fee_rate: float = 0.0004):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.fee_rate = fee_rate
        self.positions: List[Position] = []
        self.closed_trades: List[Position] = []
        self.equity_curve: List[Dict] = [{"ts": time.time(), "equity": initial_capital}]
        self.last_prices: Dict[str, float] = {}
        self._next_id = 1

    def new_id(self) -> str:
        i = self._next_id
        self._next_id += 1
        return f"T{i:05d}"

    def update_price(self, symbol: str, price: float):
        self.last_prices[symbol] = price

    def open_position(self, pos: Position):
        fee = pos.notional * self.fee_rate
        pos.fee += fee
        self.cash -= pos.notional + fee
        self.positions.append(pos)
        self.last_prices[pos.symbol] = pos.entry

    def close_position(self, pos: Position, exit_price: float, reason: str, fee_extra: float = 0.0):
        if pos.side == "long":
            pnl = (exit_price - pos.entry) * self.size if False else (exit_price - pos.entry) * pos.size
        else:
            pnl = (pos.entry - exit_price) * pos.size
        fee = pos.notional * self.fee_rate + fee_extra
        pos.pnl = pnl - fee
        pos.fee += fee
        pos.exit_price = exit_price
        pos.exit_reason = reason
        pos.closed_at = time.time()
        pos.status = "closed"
        self.cash += pos.notional + pnl - fee
        self.positions = [p for p in self.positions if p.id != pos.id]
        self.closed_trades.append(pos)
        self._record_equity()

    def equity(self, price=None) -> float:
        # price: jeśli podano (float), użyj dla wszystkich pozycji (legacy/backtest)
        unreal = 0.0
        frozen = 0.0
        for p in self.positions:
            if price is not None:
                px = price
            else:
                px = self.last_prices.get(p.symbol, p.entry)
            unreal += p.unrealized_pnl(px)
            frozen += p.notional
        return self.cash + frozen + unreal

    def _record_equity(self):
        self.equity_curve.append({"ts": time.time(), "equity": self.equity()})

    def open_count(self) -> int:
        return len(self.positions)

    def daily_pnl(self, since_ts: float) -> float:
        return sum(t.pnl for t in self.closed_trades if (t.closed_at or 0) >= since_ts)

    def has_position_for(self, symbol: str) -> bool:
        return any(p.symbol == symbol and p.status == "open" for p in self.positions)
