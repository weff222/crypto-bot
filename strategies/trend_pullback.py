"""
Strategia główna: Trend Pullback (15m + filtr trendu 1h).

Logika (przetestowana na danych Bybit, 12 symboli, 31 dni):
  - Trend nadrzędny z 1h: nachylenie EMA20 (w górę / w dół).
  - Na 15m czekamy na cofnięcie w kierunku trendu:
      LONG  gdy trend 1h w górę, RSI < 45, cena przy/depnięta do EMA9,
            wolumen >= 0.8x średniej.
      SHORT symetrycznie (RSI > 55, cena przy EMA9 od góry).
  - SL = 1.0 * ATR, TP = 4.0 * ATR.
  - Po +1.5 ATR stop przechodzi w trailing (1.0 ATR od szczytu).
  - Time-exit po 64 świecach (16h).
  - Filtr opłacalności: ATR/price >= 0.08% (żeby ruch pokrył fees).
"""
import logging
from typing import Optional

from strategies.base import StrategyBase, Signal
from indicators import trend_from_htf

log = logging.getLogger("strategy_trend")


class TrendPullback(StrategyBase):
    name = "TrendPullback"

    def on_candle(self, candles, indicators, market, htf_candles=None) -> Optional[Signal]:
        cfg = self.cfg
        need = max(cfg.ema_slow, cfg.rsi_period, cfg.atr_period, cfg.volume_sma) + 3
        if len(candles) < need:
            return None

        last = candles[-1]
        price = last["close"]
        ema_f = indicators["ema_fast"][-1]
        ema_s = indicators["ema_slow"][-1]
        rsi = indicators["rsi"][-1]
        atr = indicators["atr"][-1]
        atr_p = indicators["atr_pct"][-1]
        vol_sma = indicators["vol_sma"][-1]

        if any(x is None for x in (ema_f, ema_s, rsi, atr, atr_p, vol_sma)):
            return None
        if atr <= 0 or atr_p < cfg.min_atr_pct:
            return None

        # spread / płynność (jeśli dostępne)
        if market is not None:
            try:
                if market.spread_bps() > cfg.max_spread_bps:
                    return None
            except Exception:
                pass

        trend = trend_from_htf(htf_candles, cfg.htf_ema)
        if trend == 0:
            return None

        vol_ratio = (last["volume"] / vol_sma) if vol_sma > 0 else 0.0
        if vol_ratio < cfg.volume_spike_mult:
            return None

        near = cfg.near_ema_atr * atr

        # LONG: trend 1h w górę + cofnięcie RSI + cena przy EMA9
        if trend > 0 and rsi < cfg.rsi_pullback_long and price <= ema_f + near:
            sl = price - cfg.sl_atr_mult * atr
            tp = price + cfg.tp_atr_mult * atr
            conf = 0.58
            if rsi < 35:
                conf += 0.12
            if vol_ratio >= 1.5:
                conf += 0.10
            if ema_f > ema_s:
                conf += 0.08
            if price <= ema_f:
                conf += 0.05
            return Signal(
                side="long", entry=price, stop_loss=sl, take_profit=tp,
                reason=(f"trend-pullback long: htf=+1 rsi={rsi:.1f} "
                        f"atr%={atr_p*100:.2f} vol={vol_ratio:.1f}x"),
                confidence=min(0.95, conf),
            )

        # SHORT: trend 1h w dół + odbicie RSI + cena przy EMA9
        if trend < 0 and rsi > cfg.rsi_pullback_short and price >= ema_f - near:
            sl = price + cfg.sl_atr_mult * atr
            tp = price - cfg.tp_atr_mult * atr
            conf = 0.58
            if rsi > 65:
                conf += 0.12
            if vol_ratio >= 1.5:
                conf += 0.10
            if ema_f < ema_s:
                conf += 0.08
            if price >= ema_f:
                conf += 0.05
            return Signal(
                side="short", entry=price, stop_loss=sl, take_profit=tp,
                reason=(f"trend-pullback short: htf=-1 rsi={rsi:.1f} "
                        f"atr%={atr_p*100:.2f} vol={vol_ratio:.1f}x"),
                confidence=min(0.95, conf),
            )

        return None
