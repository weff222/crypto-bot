"""
Strategia: Micro Mean Reversion Scalper.
Wejście gdy cena jest odchylona od EMA (X*ATR) i RSI w ekstremum + volume spike.
Wyjście: TP/SL na bazie ATR lub time-based.
Działa na 1m, pary płynne (BTC, ETH).
"""
import logging
from typing import Optional
from strategies.base import StrategyBase, Signal
from indicators import compute_all

log = logging.getLogger("strategy")


class MeanReversionScalper(StrategyBase):
    def on_candle(self, candles, indicators, market) -> Optional[Signal]:
        cfg = self.cfg
        if len(candles) < max(cfg.ema_slow, cfg.rsi_period, cfg.atr_period, cfg.volume_sma) + 2:
            return None

        last = candles[-1]
        price = last["close"]
        ema_f = indicators["ema_fast"][-1]
        ema_s = indicators["ema_slow"][-1]
        rsi = indicators["rsi"][-1]
        atr = indicators["atr"][-1]
        vol = last["volume"]
        vol_sma = indicators["vol_sma"][-1]
        vwap = indicators["vwap"][-1]

        if any(x is None for x in (ema_f, ema_s, rsi, atr, vol_sma, vwap)):
            return None
        if atr <= 0:
            return None

        # spread check
        if market.spread_bps() > cfg.max_spread_bps:
            return None

        volume_ok = vol >= cfg.volume_spike_mult * vol_sma

        # LONG: cena poniżej EMA o X*ATR, RSI oversold, volume spike
        dev = price - ema_s
        if dev < -cfg.entry_deviation_atr * atr and rsi < cfg.rsi_oversold and volume_ok:
            sl = price - cfg.sl_atr_mult * atr
            tp = price + cfg.tp_atr_mult * atr
            return Signal(
                side="long",
                entry=price,
                stop_loss=sl,
                take_profit=tp,
                reason=f"meanrev long: dev={dev:.2f} rsi={rsi:.1f} vol={vol/vol_sma:.1f}x",
                confidence=0.6,
            )

        # SHORT: cena powyżej EMA o X*ATR, RSI overbought, volume spike
        if dev > cfg.entry_deviation_atr * atr and rsi > cfg.rsi_overbought and volume_ok:
            sl = price + cfg.sl_atr_mult * atr
            tp = price - cfg.tp_atr_mult * atr
            return Signal(
                side="short",
                entry=price,
                stop_loss=sl,
                take_profit=tp,
                reason=f"meanrev short: dev={dev:.2f} rsi={rsi:.1f} vol={vol/vol_sma:.1f}x",
                confidence=0.6,
            )

        return None
