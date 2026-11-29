"""
Zarządzanie ryzykiem: walidacja sygnałów, limity, kill switch.
"""
import time
import logging
from typing import Tuple
from core.portfolio import Portfolio

log = logging.getLogger("risk")


class RiskManager:
    def __init__(self, cfg, portfolio: Portfolio):
        self.cfg = cfg.risk
        self.portfolio = portfolio
        self.day_start_ts = time.time()
        self.day_start_equity = portfolio.initial_capital
        self.trades_today = 0
        self.killed = False
        self.last_loss_ts = 0.0
        self.peak_equity = portfolio.initial_capital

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

    def validate_signal(self, signal, price: float, symbol: str) -> Tuple[bool, str, float]:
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

        eq = self.portfolio.equity()
        if eq <= 0:
            return False, "brak kapitału", 0.0

        risk_dist = abs(signal.entry - signal.stop_loss)
        reward_dist = abs(signal.take_profit - signal.entry)
        if risk_dist <= 0:
            return False, "risk_dist=0", 0.0
        # (usunięto filtr "zbyt ciasny stop" - dla crypto ATR jest mały względem ceny)
        rr = reward_dist / risk_dist
        if rr < self.cfg.min_rr - 1e-9:
            return False, f"R:R {rr:.2f} < {self.cfg.min_rr}", 0.0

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
        max_notional = eq * max(2.0, self.portfolio.leverage)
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
            # przy małym kapitale albo ciasnym stopie podnieś do 5 USDT, jeśli margines starcza
            margin_need = 5.0 / max(self.portfolio.leverage, 1.0)
            if eq >= 5 and margin_need <= free * 0.98:
                notional = 5.0
                size_base = notional / signal.entry
            else:
                return False, "size za mały (<5 USDT)", 0.0

        return True, "ok", size_base

    def record_trade_result(self, pnl: float):
        self.trades_today += 1
        if pnl < 0:
            self.last_loss_ts = time.time()

    def report(self) -> dict:
        return {
            "trades_today": self.trades_today,
            "killed": self.killed,
            "peak_equity": self.peak_equity,
        }
