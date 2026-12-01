"""
Testy poprawek v1.4:
- koszty odrzucają sygnał bez edge,
- przy 1x nie ma ukrytego 2x notionalu,
- PositionManager: breakeven, partial, time-exit, przedłużenie zyskownej pozycji,
- sygnały liczone tylko na zamkniętych świecach,
- AI: tp/hold spójne z realnym ruchem, size_pct jako % equity.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import BotConfig
from core.portfolio import Portfolio, Position
from core.risk import RiskManager
from core.position_manager import PositionManager
from core.market_data import closed_candles
from core.ai_trader import AITrader
from strategies.base import Signal


def _pos(entry=100.0, sl=99.5, tp=104.0, side="long", **kw):
    return Position(
        id="T1", symbol="BTC/USDT:USDT", side=side, entry=entry,
        size=0.5, notional=50.0, stop_loss=sl, take_profit=tp,
        opened_at=0.0, max_hold_bars=kw.pop("max_hold_bars", 8),
        atr=kw.pop("atr", 0.5), initial_stop=sl, initial_risk=abs(entry - sl),
        **kw)


def test_cost_gate_rejects_tiny_tp():
    cfg = BotConfig()
    pf = Portfolio(500.0, fee_rate=cfg.taker_fee, leverage=1.0)
    rm = RiskManager(cfg, pf)
    # ruch 0.3% nie pokrywa 3x kosztu round-trip (~0.17%)
    sig = Signal(side="long", entry=100.0, stop_loss=99.9, take_profit=100.3, reason="t")
    ok, why, _ = rm.validate_signal(sig, 100.0, "BTC/USDT:USDT")
    assert not ok, "sygnał bez edge powinien być odrzucony"
    assert "koszt" in why or "R:R" in why, why
    print("OK cost gate:", why)


def test_no_hidden_2x_notional_at_1x():
    cfg = BotConfig()
    cfg.initial_capital = 50.0
    cfg.exchange.leverage = 1
    cfg.risk.risk_per_trade = 0.005
    pf = Portfolio(50.0, fee_rate=cfg.taker_fee, leverage=1.0)
    rm = RiskManager(cfg, pf)
    # SL 0.4% od 100 -> sizing z ryzyka dałby 62.5 USDT notionalu
    sig = Signal(side="long", entry=100.0, stop_loss=99.6, take_profit=101.6, reason="t")
    ok, why, size = rm.validate_signal(sig, 100.0, "BTC/USDT:USDT")
    assert ok, why
    notional = size * 100.0
    assert notional <= 50.0 + 1e-9, f"notional {notional:.2f} > equity 50"
    print("OK leverage cap:", f"{notional:.2f} USDT")


def test_position_manager_breakeven_and_partial():
    cfg = BotConfig()
    pm = PositionManager(cfg)
    pos = _pos()
    price = pos.entry + 1.25 * pos.risk_per_unit()   # +1.25R > partial_tp_r
    acts = pm.review(pos, price, atr=0.5, high=price, low=price)
    kinds = [a.kind for a in acts]
    assert "partial" in kinds, kinds
    assert any(a.kind == "sl" and a.new_sl >= pos.entry for a in acts), acts
    print("OK partial/breakeven:", [(a.kind, a.reason, round(a.new_sl, 4)) for a in acts])


def test_position_manager_time_exit_on_loss():
    cfg = BotConfig()
    pm = PositionManager(cfg)
    pos = _pos(max_hold_bars=8)
    pos.bars_held = 8
    price = pos.entry - 0.3 * pos.risk_per_unit()   # -0.3R
    acts = pm.review(pos, price, atr=0.5, high=price, low=price)
    assert any(a.kind == "close" and "time_exit" in a.reason for a in acts), acts
    print("OK time exit:", [(a.kind, a.reason) for a in acts])


def test_position_manager_extends_profit_but_caps():
    cfg = BotConfig()
    pm = PositionManager(cfg)
    pos = _pos(max_hold_bars=8)
    pos.bars_held = 8
    price = pos.entry + 1.2 * pos.risk_per_unit()
    acts = pm.review(pos, price, atr=0.5, high=price, low=price)
    assert not any(a.kind == "close" for a in acts), acts
    assert pos.hold_extends == 1, pos.hold_extends
    # po wyczerpaniu przedłużeń pozycja jest zamykana
    pos.bars_held = 8 + 8
    pos.hold_extends = 8
    acts = pm.review(pos, price, atr=0.5, high=price, low=price)
    assert any(a.kind == "close" for a in acts), acts
    print("OK profit extension cap")


def test_closed_candles_excludes_forming():
    candles = [{"close": 1}, {"close": 2}, {"close": 3}]
    assert closed_candles(candles) == candles[:-1]
    assert closed_candles([]) == []
    print("OK closed candles")


def test_ai_tp_hold_consistency():
    cfg = BotConfig()
    ai = AITrader(cfg, overlay=None)
    snap = {"symbol": "BTC/USDT:USDT", "atr_pct": 0.01}   # 1% ATR
    risk_info = {"cost_pct": 0.17, "min_net_rr": 1.5,
                 "min_edge_cost_mult": 3.0, "tf_min": 15,
                 "allow_short": True}
    trade = ai.normalize_trade(
        {"symbol": "BTC/USDT:USDT", "side": "long", "sl_pct": 0.4,
         "tp_pct": 6.0, "hold_min": 15, "size_pct": 5,
         "confidence": 0.7, "reason": "test"},
        {"BTC/USDT:USDT": snap}, set(), risk_info, max_hold=120.0)
    assert trade is not None
    # 1 świeca 15m -> realistyczny ruch ~1.3 * 1% = 1.3%, nie 6%
    assert trade["tp_pct"] <= 1.31, trade["tp_pct"]
    assert trade["hold_min"] == 15
    assert trade["tp_pct"] >= trade["sl_pct"] * 1.5
    print("OK AI tp/hold:", trade["tp_pct"], trade["hold_min"])


def test_ai_rejects_impossible_tp():
    cfg = BotConfig()
    ai = AITrader(cfg, overlay=None)
    snap = {"symbol": "BTC/USDT:USDT", "atr_pct": 0.004}   # 0.4% ATR
    risk_info = {"cost_pct": 0.17, "min_net_rr": 1.5,
                 "min_edge_cost_mult": 3.0, "tf_min": 15,
                 "allow_short": True}
    trade = ai.normalize_trade(
        {"symbol": "BTC/USDT:USDT", "side": "long", "sl_pct": 0.4,
         "tp_pct": 1.2, "hold_min": 15, "size_pct": 5,
         "confidence": 0.7, "reason": "test"},
        {"BTC/USDT:USDT": snap}, set(), risk_info, max_hold=120.0)
    assert trade is None, "TP nieosiągalny w czasie powinien odrzucić trade"
    print("OK AI impossible TP rejected")


def test_fees_hit_pnl():
    cfg = BotConfig()
    pf = Portfolio(100.0, fee_rate=cfg.taker_fee, leverage=1.0)
    pos = _pos(entry=100.0, sl=99.5, tp=104.0)
    pos.size = 0.5
    pos.notional = 50.0
    pf.open_position(pos)
    pf.close_position(pos, 101.0, "test")
    gross = 1.0 * 0.5
    assert pos.fee > 0
    assert pos.pnl < gross, (pos.pnl, gross)
    print("OK fees:", round(pos.fee, 4), "pnl:", round(pos.pnl, 4))


def test_directional_exposure_guard():
    cfg = BotConfig()
    cfg.initial_capital = 100.0
    cfg.exchange.leverage = 1
    pf = Portfolio(100.0, fee_rate=cfg.taker_fee, leverage=1.0)
    rm = RiskManager(cfg, pf)
    # otwarty LONG zajmuje 80% equity -> kolejny LONG odrzucony, SHORT dozwolony
    p = _pos(entry=100.0, sl=99.5, tp=104.0)
    p.notional = 80.0
    p.size = 0.8
    pf.open_position(p)
    long_sig = Signal(side="long", entry=100.0, stop_loss=99.5, take_profit=102.0, reason="t")
    ok, why, _ = rm.validate_signal(long_sig, 100.0, "ETH/USDT:USDT")
    assert not ok and "ekspozycja LONG" in why, why
    short_sig = Signal(side="short", entry=100.0, stop_loss=100.5, take_profit=98.0, reason="t")
    ok2, why2, _ = rm.validate_signal(short_sig, 100.0, "ETH/USDT:USDT")
    assert ok2, why2
    print("OK directional exposure:", why)


def test_same_direction_concentration_guard():
    cfg = BotConfig()
    cfg.initial_capital = 1000.0
    cfg.exchange.leverage = 1
    cfg.risk.max_directional_exposure_pct = 0.99
    cfg.risk.max_same_direction_positions = 2
    pf = Portfolio(1000.0, fee_rate=cfg.taker_fee, leverage=1.0)
    rm = RiskManager(cfg, pf)
    for i in range(2):
        p = _pos(entry=100.0, sl=99.5, tp=104.0)
        p.id = f"T{i}"
        p.symbol = f"S{i}/USDT:USDT"
        p.notional = 10.0
        p.size = 0.1
        pf.open_position(p)
    sig = Signal(side="long", entry=100.0, stop_loss=99.5, take_profit=102.0, reason="t")
    ok, why, _ = rm.validate_signal(sig, 100.0, "NEW/USDT:USDT")
    assert not ok and "w jednym kierunku" in why, why
    print("OK same-direction guard:", why)


class _StubOverlay:
    def __init__(self, payload):
        self.payload = payload

    def available(self):
        return True

    def chat_json(self, *a, **k):
        return self.payload


def test_ai_returns_multiple_trades_up_to_cap():
    cfg = BotConfig()
    cfg.risk.allow_short = True
    syms = [f"C{i}/USDT:USDT" for i in range(8)]
    snaps = [{"symbol": s, "atr_pct": 0.01, "price": 100.0} for s in syms]
    payload = {"trades": [
        {"symbol": s, "side": "long", "sl_pct": 0.4, "tp_pct": 2.0,
         "hold_min": 60, "size_pct": 5, "confidence": 0.7, "reason": "t"}
        for s in syms
    ], "comment": "ok"}
    ai = AITrader(cfg, _StubOverlay(payload))
    risk_info = {"cost_pct": 0.17, "min_net_rr": 1.5, "min_edge_cost_mult": 3.0,
                 "tf_min": 15, "allow_short": True, "max_hold_min": 120}
    dec = ai.decide(snaps, [], risk_info)
    assert dec is not None
    assert 1 < len(dec["trades"]) <= 6, len(dec["trades"])
    print("OK AI multi-trade:", len(dec["trades"]))


def test_ai_rejects_open_symbol_duplicate():
    cfg = BotConfig()
    ai = AITrader(cfg, _StubOverlay({"trades": [
        {"symbol": "BTC/USDT:USDT", "side": "long", "sl_pct": 0.4, "tp_pct": 2.0,
         "hold_min": 60, "size_pct": 5, "confidence": 0.7, "reason": "t"}
    ]}))
    snaps = [{"symbol": "BTC/USDT:USDT", "atr_pct": 0.01, "price": 100.0}]
    risk_info = {"cost_pct": 0.17, "min_net_rr": 1.5, "min_edge_cost_mult": 3.0,
                 "tf_min": 15, "allow_short": True, "max_hold_min": 120}
    dec = ai.decide(snaps, [{"symbol": "BTC/USDT:USDT", "side": "long"}], risk_info)
    assert dec["trades"] == [], dec
    print("OK AI rejects duplicate symbol")


if __name__ == "__main__":
    test_cost_gate_rejects_tiny_tp()
    test_no_hidden_2x_notional_at_1x()
    test_position_manager_breakeven_and_partial()
    test_position_manager_time_exit_on_loss()
    test_position_manager_extends_profit_but_caps()
    test_closed_candles_excludes_forming()
    test_ai_tp_hold_consistency()
    test_ai_rejects_impossible_tp()
    test_fees_hit_pnl()
    test_directional_exposure_guard()
    test_same_direction_concentration_guard()
    test_ai_returns_multiple_trades_up_to_cap()
    test_ai_rejects_open_symbol_duplicate()
    print("ALL TESTS PASSED")
