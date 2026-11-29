"""
Interfejs strategii. Każda strategia implementuje on_candle() -> Signal | None.
Signal: {side, entry, sl, tp, reason, confidence}
"""
from dataclasses import dataclass, asdict
from typing import Optional, Dict


@dataclass
class Signal:
    side: str          # "long" | "short"
    entry: float       # sugerowana cena wejścia (market ~ last close)
    stop_loss: float
    take_profit: float
    reason: str
    confidence: float = 0.5   # 0..1

    def to_dict(self):
        return asdict(self)


class StrategyBase:
    def __init__(self, cfg):
        self.cfg = cfg

    def on_candle(self, candles: list, indicators: dict, market, htf_candles=None) -> Optional[Signal]:
        raise NotImplementedError
