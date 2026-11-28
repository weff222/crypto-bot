"""
Strategia: Breakout Scalper.
Wejście gdy cena przebija N-barowy high/low z potwierdzeniem volume.
Wyjście: TP 1.0*ATR, SL 0.6*ATR, max hold 10 świec.
"""
import logging
from typing import Optional
from strategies.base import StrategyBase, Signal
from indicators import compute_all

log = logging.getLogger("strategy_breakout")


class BreakoutScalper(StrategyBase):
    def on_candle(self, candles, indicators, market) -> Optional[Signal]:
        cfg = self.cfg
        lb = cfg.breakout_lookback
        if len(candles) < max(lb, cfg.atr_period, cfg.volume_sma) + 2:
            return None

        last = candles[-1]
        price = last["close"]
        atr = indicators["atr"][-1]
        vol = last["volume"]
        vol_sma = indicators["vol_sma"][-1]
        if atr is None or vol_sma is None or atr <= 0:
            return None
        if market.spread_bps() > cfg.max_spread_bps:
            return None

        window = candles[-lb-1:-1]
        hi = max(c["high"] for c in window)
        lo = min(c["low"] for c in window)
        volume_ok = vol >= cfg.volume_spike_mult * vol_sma

        # LONG breakout: cena przebija high
        if price > hi and volume_ok:
            sl = price - cfg.breakout_sl_atr * atr
            tp = price + cfg.breakout_tp_atr * atr
            return Signal(side="long", entry=price, stop_loss=sl, take_profit=tp,
                         reason=f"breakout long: price>{hi:.2f} vol={vol/vol_sma:.1f}x", confidence=0.55)

        # SHORT breakout: cena przebija low
        if price < lo and volume_ok:
            sl = price + cfg.breakout_sl_atr * atr
            tp = price - cfg.breakout_tp_atr * atr
            return Signal(side="short", entry=price, stop_loss=sl, take_profit=tp,
                         reason=f"breakout short: price<{lo:.2f} vol={vol/vol_sma:.1f}x", confidence=0.55)

        return None
