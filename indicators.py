"""
Wskaźniki techniczne - implementacja bez zewnętrznych bibliotek (numpy wystarczy).
Wszystkie funkcje przyjmują listę dictów świec: {open, high, low, close, volume, timestamp}.
Zwracają listę wartości (None gdzie brak danych).
"""
import math
from typing import List, Optional


def _closes(candles):
    return [c["close"] for c in candles]


def ema(values: List[float], period: int) -> List[Optional[float]]:
    out = [None] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    # seed SMA
    sma = sum(values[:period]) / period
    out[period - 1] = sma
    prev = sma
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values: List[float], period: int = 14) -> List[Optional[float]]:
    out = [None] * len(values)
    if len(values) < period + 1:
        return out
    gains, losses = [], []
    for i in range(1, period + 1):
        d = values[i] - values[i - 1]
        (gains if d > 0 else losses).append(abs(d))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period, len(values)):
        if i > period:
            d = values[i] - values[i - 1]
            g = d if d > 0 else 0.0
            l = -d if d < 0 else 0.0
            avg_gain = (avg_gain * (period - 1) + g) / period
            avg_loss = (avg_loss * (period - 1) + l) / period
        if avg_loss == 0:
            out[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i] = 100 - (100 / (1 + rs))
    return out


def atr(candles, period: int = 14) -> List[Optional[float]]:
    out = [None] * len(candles)
    if len(candles) < period + 1:
        return out
    trs = [0.0] * len(candles)
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i - 1]["close"]
        trs[i] = max(h - l, abs(h - pc), abs(l - pc))
    # seed
    val = sum(trs[1:period + 1]) / period
    out[period] = val
    for i in range(period + 1, len(candles)):
        val = (val * (period - 1) + trs[i]) / period
        out[i] = val
    return out


def volume_sma(candles, period: int = 20) -> List[Optional[float]]:
    vols = [c["volume"] for c in candles]
    out = [None] * len(vols)
    for i in range(period - 1, len(vols)):
        out[i] = sum(vols[i - period + 1:i + 1]) / period
    return out


def vwap(candles) -> List[Optional[float]]:
    """VWAP sesyjny (reset przy nowym dniu uproszczony - liczymy kumulatywnie)."""
    out = [None] * len(candles)
    pv = vol = 0.0
    for i, c in enumerate(candles):
        typical = (c["high"] + c["low"] + c["close"]) / 3
        pv += typical * c["volume"]
        vol += c["volume"]
        out[i] = pv / vol if vol > 0 else c["close"]
    return out


def spread_bps(bid: float, ask: float) -> float:
    mid = (bid + ask) / 2
    if mid <= 0:
        return float("inf")
    return (ask - bid) / mid * 10000


def atr_pct(candles, period: int = 14) -> List[Optional[float]]:
    """ATR jako procent ceny - do filtra opłacalności względem fees."""
    a = atr(candles, period)
    out = []
    for i, c in enumerate(candles):
        if a[i] is None or c["close"] <= 0:
            out.append(None)
        else:
            out.append(a[i] / c["close"])
    return out


def ema_slope(values: List[float], period: int = 20, lookback: int = 3) -> List[Optional[float]]:
    """Nachylenie EMA w czasie (wartość bezwzględna, w jednostkach ceny)."""
    e = ema(values, period)
    out = [None] * len(values)
    for i in range(lookback, len(values)):
        if e[i] is None or e[i - lookback] is None:
            continue
        out[i] = (e[i] - e[i - lookback]) / lookback
    return out


def trend_from_htf(htf_candles, ema_period: int = 20, lookback: int = 1) -> int:
    """Kierunek trendu nadrzędnego: 1 = wzrost, -1 = spadek, 0 = brak danych."""
    if not htf_candles or len(htf_candles) < ema_period + lookback + 1:
        return 0
    closes = [c["close"] for c in htf_candles]
    e = ema(closes, ema_period)
    if e[-1] is None or e[-1 - lookback] is None:
        return 0
    diff = e[-1] - e[-1 - lookback]
    return 1 if diff > 0 else (-1 if diff < 0 else 0)


def compute_all(candles, cfg) -> dict:
    """Zwraca dict z listami wskaźników wyrównanymi do candles."""
    closes = _closes(candles)
    return {
        "ema_fast": ema(closes, cfg.ema_fast),
        "ema_slow": ema(closes, cfg.ema_slow),
        "rsi": rsi(closes, cfg.rsi_period),
        "atr": atr(candles, cfg.atr_period),
        "atr_pct": atr_pct(candles, cfg.atr_period),
        "vol_sma": volume_sma(candles, cfg.volume_sma),
        "vwap": vwap(candles),
    }
