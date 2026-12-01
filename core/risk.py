"""
Zarządzanie ryzykiem: walidacja sygnałów, koszty, cooldown per moneta,
limity i kill switch.
"""
import time
import logging
from typing import Tuple, Dict

from core.portfolio import Portfolio

log = logging.getLogger("risk")


class RiskManager:
    def __init__(self, cfg, portfolio: Portfolio):
        self.cfg = cfg.risk
        self.portfolio = portfolio
        self.taker_fee = float(getattr(cfg, "taker_fee", 0.00055))
        self.slippage_bps = float(getattr(cfg, "slippage_bps", 2.0))
        self.day_start_ts = time.time()
        self.day_start_equity = portfolio.initial_capital
        self.trades_today = 0
        self.killed = False
        self.last_loss_ts = 0.0
        self.peak_equity = portfolio.initial_capital
        self.symbol_last_loss: Dict[str, float] = {}
        self.symbol_losses: Dict[str, int] = {}
        self.symbol_stats: Dict[str, dict] = {}

    def reset_day_if_needed(self):
        now = time.time()
        if now - self.day_start_ts >= 86400:
            self.day_start_ts = now
            self.day_start_equity = self.portfolio.equity()
            self.trades_today = 0
            log.info("Nowy dzień tradingowy. Start equity=%.2f", self.day_start_equity)

    def check_kill_switch(self) -> Tuple[bool, str]:
        if self.killed:
            return True, "bot zabity (kill switch)"
        eq = self.portfolio.equity()
        if eq > self.peak_equity:
            self.peak_equity = eq
        dd = (self.peak_equity - eq) / self.peak_equity if self.peak_equity > 0 else 0
        if dd >= self.cfg.max_drawdown:
            self.killed = True
            return True, f"max drawdown {dd:.2%} >= {self.cfg.max_drawdown:.2%}"
        day_pnl = eq - self.day_start_equity
        if day_pnl < 0 and abs(day_pnl) / self.day_start_equity >= self.cfg.daily_loss_limit:
            self.killed = True
            return True, f"dzienny limit straty {abs(day_pnl)/self.day_start_equity:.2%}"
        if self.trades_today >= self.cfg.max_trades_per_day:
            return True, "osiągnięto max trade'ów na dzień"
        return False, ""

    def round_trip_cost_pct(self, spread_bps: float = 2.0) -> float:
        """Koszt wejścia+wyjścia w procentach ceny (opłaty + poślizg + spread)."""
        return ((2.0 * self.taker_fee + 2.0 * self.slippage_bps / 10000.0
                 + float(spread_bps or 0.0) / 10000.0) * 100.0)

    def symbol_cooldown_left(self, symbol: str) -> float:
        ts = self.symbol_last_loss.get(symbol)
        if not ts:
            return 0.0
        limit = (self.cfg.symbol_cooldown_2loss_sec
                 if self.symbol_losses.get(symbol, 0) >= 2
                 else self.cfg.symbol_cooldown_sec)
        return max(0.0, limit - (time.time() - ts))

    def validate_signal(self, signal, price: float, symbol: str,
                        spread_bps: float = 2.0) -> Tuple[bool, str, float]:
        if self.killed:
            return False, "kill switch aktywny", 0.0
        if signal.confidence < self.cfg.min_confidence:
            return False, f"confidence {signal.confidence:.2f} < {self.cfg.min_confidence}", 0.0
        if time.time() - self.last_loss_ts < self.cfg.cooldown_after_loss_sec:
            return False, "cooldown po stracie", 0.0
        if self.portfolio.open_count() >= self.cfg.max_open_positions:
            return False, "max otwartych pozycji", 0.0
        if self.portfolio.has_position_for(symbol):
            return False, "już jest otwarta pozycja na ten symbol", 0.0

        # Kontrola ekspozycji kierunkowej: nie pozwól, by jeden kierunek
        # (LONG albo SHORT) zdominował portfel.
        max_dir = float(getattr(self.cfg, "max_directional_exposure_pct", 0.65) or 0.65)
        if max_dir > 0:
            eq = self.portfolio.equity()
            if eq > 0:
                long_not = sum(p.notional for p in self.portfolio.positions if p.side == "long")
                short_not = sum(p.notional for p in self.portfolio.positions if p.side == "short")
                if signal.side == "long" and long_not / eq >= max_dir:
                    return False, f"ekspozycja LONG {long_not/eq:.0%} >= limit {max_dir:.0%}", 0.0
                if signal.side == "short" and short_not / eq >= max_dir:
                    return False, f"ekspozycja SHORT {short_not/eq:.0%} >= limit {max_dir:.0%}", 0.0

        # Kontrola koncentracji kierunku: zbyt wiele pozycji po tej samej stronie
        # = w praktyce jeden zakład na ten sam ruch rynku.
        max_same = int(getattr(self.cfg, "max_same_direction_positions", 5) or 0)
        if max_same > 0:
            same = sum(1 for p in self.portfolio.positions if p.side == signal.side)
            if same >= max_same:
                return False, (f"{same} pozycji {signal.side.upper()} >= limit "
                               f"{max_same} w jednym kierunku"), 0.0

        left = self.symbol_cooldown_left(symbol)
        if left > 0:
            return False, f"cooldown {symbol} jeszcze {int(left)}s", 0.0

        eq = self.portfolio.equity()
        if eq <= 0:
            return False, "brak kapitału", 0.0

        risk_dist = abs(signal.entry - signal.stop_loss)
        reward_dist = abs(signal.take_profit - signal.entry)
        if risk_dist <= 0 or reward_dist <= 0 or signal.entry <= 0:
            return False, "nieprawidłowe SL/TP", 0.0

        gross_rr = reward_dist / risk_dist
        if gross_rr < self.cfg.min_rr - 1e-9:
            return False, f"R:R brutto {gross_rr:.2f} < {self.cfg.min_rr}", 0.0

        # koszty: cela musi pokryć round-trip z zapasem
        cost_pct = self.round_trip_cost_pct(spread_bps)
        cost_price = signal.entry * cost_pct / 100.0
        net_reward = reward_dist - cost_price
        net_risk = risk_dist + cost_price
        if net_reward <= 0:
            return False, "TP nie pokrywa kosztów", 0.0
        net_rr = net_reward / net_risk
        if net_rr < self.cfg.min_net_rr - 1e-9:
            return False, f"R:R netto {net_rr:.2f} < {self.cfg.min_net_rr}", 0.0
        if reward_dist / signal.entry * 100.0 < self.cfg.min_edge_cost_mult * cost_pct:
            return False, (f"ruch {reward_dist/signal.entry*100:.2f}% < "
                           f"{self.cfg.min_edge_cost_mult:.0f}x koszt {cost_pct:.2f}%"), 0.0

        sizing = self.cfg.position_sizing
        if sizing == "risk":
            risk_amount = eq * self.cfg.risk_per_trade
            size_base = risk_amount / risk_dist
        elif sizing == "pct":
            alloc = eq * self.cfg.position_size_pct
            size_base = alloc / signal.entry
        elif sizing == "full":
            avail = eq * 0.95
            size_base = avail / signal.entry
        else:
            risk_amount = eq * self.cfg.risk_per_trade
            size_base = risk_amount / risk_dist

        notional = size_base * signal.entry
        # spójnie z dźwignią: bez ukrytego 2x przy leverage=1
        max_notional = eq * max(1.0, self.portfolio.leverage)
        if notional > max_notional:
            notional = max_notional
            size_base = notional / signal.entry

        # limit wolnego marginesu (futures)
        margin = notional / max(self.portfolio.leverage, 1.0)
        free = self.portfolio.free_margin()
        if margin > free * 0.98:
            allowed = free * 0.98 * self.portfolio.leverage
            if allowed <= 0:
                return False, "brak wolnego marginesu", 0.0
            notional = allowed
            size_base = notional / signal.entry

        if size_base <= 0:
            return False, "size za mały", 0.0
        if notional < 5.0:
            margin_need = 5.0 / max(self.portfolio.leverage, 1.0)
            if eq >= 5 and margin_need <= free * 0.98:
                notional = 5.0
                size_base = notional / signal.entry
            else:
                return False, "size za mały (<5 USDT)", 0.0

        return True, "ok", size_base

    def record_trade_result(self, pnl: float, symbol: str = None):
        self.trades_today += 1
        if symbol:
            st = self.symbol_stats.setdefault(symbol, {"trades": 0, "wins": 0, "pnl": 0.0})
            st["trades"] += 1
            st["pnl"] += pnl
            if pnl > 0:
                st["wins"] += 1
        if pnl < 0:
            self.last_loss_ts = time.time()
            if symbol:
                self.symbol_last_loss[symbol] = time.time()
                self.symbol_losses[symbol] = self.symbol_losses.get(symbol, 0) + 1
        elif symbol:
            self.symbol_losses[symbol] = 0

    def note_partial(self, symbol: str):
        """Częściowe zamknięcie nie liczy się jako osobny trade ani cooldown."""
        return

    def report(self) -> dict:
        return {
            "trades_today": self.trades_today,
            "killed": self.killed,
            "peak_equity": self.peak_equity,
            "symbol_stats": self.symbol_stats,
        }
