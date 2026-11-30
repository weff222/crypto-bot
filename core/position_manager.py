"""
Zarządzanie otwartą pozycją: SL/TP, breakeven, partial TP, trailing, cut, time-exit.

Zasada: bot nie trzyma stratnej pozycji "aż się odrobi". Pozycja jest zamykana,
gdy teza się łamie, gdy oddała większość wypracowanego MFE, albo gdy minął czas.
Zysk może przedłużyć życie pozycji, strata nie.
"""
from dataclasses import dataclass
from typing import List, Optional

from core.portfolio import Position


@dataclass
class Action:
    kind: str            # "close" | "partial" | "sl"
    qty: float = 1.0     # część obecnego rozmiaru (dla partial)
    price: float = 0.0   # cena wykonania (dla close/partial)
    reason: str = ""
    new_sl: float = 0.0


class PositionManager:
    def __init__(self, cfg):
        self.cfg = cfg
        self.rc = cfg.risk
        self.fee = float(getattr(cfg, "taker_fee", 0.00055))
        self.slip_bps = float(getattr(cfg, "slippage_bps", 2.0))

    # koszt round-trip jako ułamek ceny (2x taker + 2x poślizg)
    def cost_frac(self) -> float:
        return 2.0 * self.fee + 2.0 * self.slip_bps / 10000.0

    def _breakeven_sl(self, pos: Position) -> float:
        buf = pos.entry * self.cost_frac()
        return pos.entry + buf if pos.side == "long" else pos.entry - buf

    def _candle_against(self, pos: Position, closed_candles, ind) -> bool:
        if not closed_candles or len(closed_candles) < 2:
            return False
        c1, c2 = closed_candles[-2], closed_candles[-1]
        ema = 0.0
        try:
            ema = float((ind or {}).get("ema_fast", [0])[-1] or 0.0)
        except Exception:
            ema = 0.0
        if pos.side == "long":
            bearish = (c1["close"] < c1["open"] and c2["close"] < c2["open"])
            below = (not ema) or c2["close"] < ema
            return bearish and below
        bullish = (c1["close"] > c1["open"] and c2["close"] > c2["open"])
        above = (not ema) or c2["close"] > ema
        return bullish and above

    def review(self, pos: Position, price: float, atr: float = 0.0,
               ind: Optional[dict] = None, closed_candles=None,
               high: Optional[float] = None, low: Optional[float] = None,
               now: Optional[float] = None) -> List[Action]:
        """Zwraca listę akcji do wykonania. Pusta lista = trzymaj."""
        if pos.status != "open" or price <= 0:
            return []
        now = now or __import__("time").time()
        hi = max(high or price, price)
        lo = min(low or price, price) if (low or price) > 0 else price
        pos.update_extremes(hi, lo)

        atr = atr or pos.atr or 0.0
        r_now = pos.r_now(price)

        # 1) twardy SL / TP (z uwzględnieniem knotów, o ile pozycja była otwarta
        #    przed początkiem bieżącej świecy — to zapewnia wywołujący)
        if pos.side == "long":
            if lo <= pos.stop_loss:
                return [Action("close", 1.0, min(pos.stop_loss, price),
                               "trailing" if pos.trail_active else "stop_loss")]
            if hi >= pos.take_profit:
                return [Action("close", 1.0, pos.take_profit, "take_profit")]
        else:
            if hi >= pos.stop_loss:
                return [Action("close", 1.0, max(pos.stop_loss, price),
                               "trailing" if pos.trail_active else "stop_loss")]
            if lo <= pos.take_profit:
                return [Action("close", 1.0, pos.take_profit, "take_profit")]

        # 2) czas: strata zamyka od razu, bez przedłużania.
        #    Zysk może przedłużyć życie pozycji, ale maksymalnie 2x bazowy limit.
        if pos.max_hold_sec and (now - pos.opened_at) >= pos.max_hold_sec:
            return [Action("close", 1.0, price,
                           "time_exit_profit" if r_now > 0 else "time_exit")]
        base_limit = max(1, pos.max_hold_bars)
        if pos.bars_held >= base_limit + pos.hold_extends:
            if r_now >= 0.5 and pos.hold_extends < max(1, base_limit // 2):
                pos.hold_extends += 1
            else:
                return [Action("close", 1.0, price,
                               "time_exit_profit" if r_now > 0 else "time_exit")]

        actions: List[Action] = []

        # 3) partial TP + breakeven
        if not pos.partial_done and r_now >= self.rc.partial_tp_r:
            actions.append(Action("partial", self.rc.partial_pct, price, "partial_1R"))
            pos.partial_done = True
            be = self._breakeven_sl(pos)
            if (pos.side == "long" and be > pos.stop_loss) or \
               (pos.side == "short" and be < pos.stop_loss):
                pos.stop_loss = be
                actions.append(Action("sl", 0.0, 0.0, "breakeven", be))
        elif r_now >= self.rc.breakeven_r:
            be = self._breakeven_sl(pos)
            if (pos.side == "long" and be > pos.stop_loss) or \
               (pos.side == "short" and be < pos.stop_loss):
                pos.stop_loss = be
                pos.trail_active = True
                actions.append(Action("sl", 0.0, 0.0, "breakeven", be))

        # 4) trailing od trail_start_r — nigdy poniżej breakeven
        if r_now >= self.rc.trail_start_r and atr > 0:
            peak = pos.mfe_price or price
            dist = max(self.cfg.strategy.trail_dist_atr * atr, pos.risk_per_unit() * 0.8)
            be = self._breakeven_sl(pos)
            if pos.side == "long":
                new_sl = max(peak - dist, be)
                if new_sl > pos.stop_loss:
                    pos.stop_loss = new_sl
                    pos.trail_active = True
                    pos.peak_price = peak
                    actions.append(Action("sl", 0.0, 0.0, "trailing", new_sl))
            else:
                new_sl = min(peak + dist, be)
                if new_sl < pos.stop_loss:
                    pos.stop_loss = new_sl
                    pos.trail_active = True
                    pos.peak_price = peak
                    actions.append(Action("sl", 0.0, 0.0, "trailing", new_sl))

        # 5) oddanie MFE — zamknij, zanim zysk zamieni się w stratę
        if pos.mfe_r >= 0.8 and r_now < pos.mfe_r:
            given = (pos.mfe_r - r_now) / max(pos.mfe_r, 1e-9)
            if given >= self.rc.giveback_of_mfe:
                return [Action("close", 1.0, price, "oddane_mfe")]

        # 6) złamanie tezy: dwie świece przeciw + cena po złej stronie EMA
        if r_now < 0.2 and self._candle_against(pos, closed_candles, ind):
            return [Action("close", 1.0, price, "zlamanie_tezy")]

        # 7) blisko końca czasu, a pozycja na minusie i momentum przeciw
        if pos.max_hold_bars and pos.bars_held >= max(1, int(pos.max_hold_bars * 0.8)) \
                and r_now < 0 and self._candle_against(pos, closed_candles, ind):
            return [Action("close", 1.0, price, "koniec_czasu_strata")]

        return actions
