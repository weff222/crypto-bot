import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import CONFIG, BotConfig
from core.portfolio import Portfolio
from core.risk import RiskManager
from strategies.base import Signal


def test_risk_blocks_second_position():
    cfg = BotConfig()
    pf = Portfolio(500.0)
    rm = RiskManager(cfg, pf)
    sig = Signal(side="long", entry=100.0, stop_loss=99.5, take_profit=101.2, reason="t")
    # pierwsza ok
    ok, _, size = rm.validate_signal(sig, 100.0, "BTC/USDT")
    assert ok
    # otwórz pozycję (symulacja)
    from core.portfolio import Position
    pf.open_position(Position(id="1", symbol="BTC/USDT", side="long", entry=100, size=size, notional=size*100, stop_loss=99.5, take_profit=101.2, opened_at=0, max_hold_bars=10))
    # druga odrzucona
    ok2, reason, _ = rm.validate_signal(sig, 100.0, "BTC/USDT")
    assert not ok2
    print("OK:", reason)


def test_daily_loss_kill():
    cfg = BotConfig()
    cfg.risk.daily_loss_limit = 0.03
    pf = Portfolio(500.0)
    rm = RiskManager(cfg, pf)
    # symuluj stratę 4%
    pf.cash = 500 * 0.96  # equity spadło
    killed, reason = rm.check_kill_switch()
    assert killed, reason
    print("KILL:", reason)


if __name__ == "__main__":
    test_risk_blocks_second_position()
    test_daily_loss_kill()
    print("ALL TESTS PASSED")
