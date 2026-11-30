"""
Śledzenie pozycji i PnL.
Position: otwarta pozycja z entry, side, size, sl, tp, opened_at.
Portfolio: equity, realized pnl, lista pozycji, equity curve.
Multi-symbol: equity liczone z last_prices per symbol.

Dodatkowo: MFE/MAE w R (do oceny, ile zysku pozycja oddała) oraz
częściowe zamykanie (partial TP).
"""
import time
import logging
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict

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
    # trailing / metadane
    atr: float = 0.0
    initial_stop: float = 0.0
    initial_risk: float = 0.0
    trail_active: bool = False
    peak_price: float = 0.0
    strategy: str = ""
    confidence: float = 0.0
    ai_reason: str = ""
    margin: float = 0.0
    max_hold_sec: float = 0.0
    hold_extends: int = 0
    # jakość trade'a
    mfe_r: float = 0.0
    mae_r: float = 0.0
    mfe_price: float = 0.0
    mae_price: float = 0.0
    partial_done: bool = False
    gross_realized: float = 0.0

    def risk_per_unit(self) -> float:
        return self.initial_risk or abs(self.entry - self.initial_stop) or 0.0

    def r_now(self, price: float) -> float:
        rpu = self.risk_per_unit()
        if rpu <= 0 or price <= 0:
            return 0.0
        move = (price - self.entry) if self.side == "long" else (self.entry - price)
        return move / rpu

    def update_extremes(self, high: float, low: float):
        if high <= 0 or low <= 0:
            return
        best = high if self.side == "long" else low
        worst = low if self.side == "long" else high
        r_best = self.r_now(best)
        r_worst = self.r_now(worst)
        if r_best > self.mfe_r:
            self.mfe_r = r_best
            self.mfe_price = best
        elif not self.mfe_price:
            self.mfe_price = best
        if r_worst < self.mae_r:
            self.mae_r = r_worst
            self.mae_price = worst
        elif not self.mae_price:
            self.mae_price = worst

    def unrealized_pnl(self, price: float) -> float:
        if self.side == "long":
            return (price - self.entry) * self.size
        return (self.entry - price) * self.size

    def to_dict(self):
        return asdict(self)


class Portfolio:
    def __init__(self, initial_capital: float, fee_rate: float = 0.00055, leverage: float = 1.0):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.fee_rate = fee_rate
        self.leverage = max(1.0, float(leverage))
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
        if pos.initial_risk <= 0:
            pos.initial_risk = abs(pos.entry - pos.stop_loss)
        if not pos.initial_stop:
            pos.initial_stop = pos.stop_loss
        pos.margin = pos.notional / self.leverage
        self.cash -= pos.margin + fee
        self.positions.append(pos)
        self.last_prices[pos.symbol] = pos.entry

    def partial_close(self, pos: Position, exit_price: float, qty: float, reason: str):
        """Zamyka część pozycji, resztę zostawia otwartą (partial TP)."""
        if pos.status != "open" or qty <= 0:
            return
        qty = min(qty, pos.size)
        if qty >= pos.size * 0.999:
            self.close_position(pos, exit_price, reason)
            return
        part = qty / pos.size
        margin_part = pos.margin * part
        gross = ((exit_price - pos.entry) if pos.side == "long"
                 else (pos.entry - exit_price)) * qty
        fee = qty * exit_price * self.fee_rate
        pos.size -= qty
        pos.notional = pos.size * pos.entry
        pos.margin -= margin_part
        pos.gross_realized += gross
        pos.fee += fee
        pos.partial_done = True
        self.cash += margin_part + gross - fee
        self.last_prices[pos.symbol] = exit_price
        self._record_equity()
        log.info("PARTIAL %s %s qty=%.6f @ %.6g gross=%+.4f (%s)",
                 pos.id, pos.symbol, qty, exit_price, gross, reason)

    def close_position(self, pos: Position, exit_price: float, reason: str, fee_extra: float = 0.0):
        if pos.status != "open":
            return
        gross = ((exit_price - pos.entry) if pos.side == "long"
                 else (pos.entry - exit_price)) * pos.size
        exit_fee = pos.size * exit_price * self.fee_rate + fee_extra
        pos.gross_realized += gross
        pos.fee += exit_fee
        pos.pnl = pos.gross_realized - pos.fee
        pos.exit_price = exit_price
        pos.exit_reason = reason
        pos.closed_at = time.time()
        pos.status = "closed"
        self.cash += pos.margin + gross - exit_fee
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
            frozen += p.margin
        return self.cash + frozen + unreal

    def used_margin(self) -> float:
        return sum(p.margin for p in self.positions)

    def free_margin(self) -> float:
        return max(0.0, self.equity() - self.used_margin())

    def _record_equity(self):
        self.equity_curve.append({"ts": time.time(), "equity": self.equity()})

    def open_count(self) -> int:
        return len(self.positions)

    def daily_pnl(self, since_ts: float) -> float:
        return sum(t.pnl for t in self.closed_trades if (t.closed_at or 0) >= since_ts)

    def has_position_for(self, symbol: str) -> bool:
        return any(p.symbol == symbol and p.status == "open" for p in self.positions)
