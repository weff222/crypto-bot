"""
"Mózg" bota: LLM sam skanuje rynek i proponuje transakcje, gdy reguły milczą.

Prompt wymaga analizy historii monety, sytuacji na świecie, przyczyny spadków
oraz realności TP w dostępnym czasie. AI podaje też własne sl_pct/tp_pct —
kod nie nadpisuje ich sztywnym 4xATR, tylko waliduje koszt i realność ruchu.

Wynik jest zawsze walidowany przez RiskManager — AI nie ma ostatniego słowa.
"""
import logging
import math
import time

log = logging.getLogger("ai_trader")

SYSTEM_PROMPT = (
    "Jesteś doświadczonym traderem quant na rynku krypto futures (USDT perp) w trybie paper/testnet. "
    "Twoim celem jest dodatnia expectancy po opłatach, nie liczba transakcji. "
    "NIE losuj symboli i NIE proponuj trade'a tylko dlatego, że plan jest w tyle. "
    "Najpierw analizujesz historię każdego kandydata, sytuację na świecie "
    "i to, czy cel zysku jest osiągalny w dostępnym czasie. "
    "Jeśli nie masz danych o przyczynie spadku, napisz wprost 'brak danych' — nie zmyślaj newsów. "
    "Zawsze zacznij od lektury pamięci poprzednich rund i zastosuj jej wnioski. "
    "Odpowiadasz wyłącznie poprawnym JSON, bez markdownu."
)

SCHEMA = (
    '{"trades":[{"symbol":"BTC/USDT:USDT","side":"long"|"short",'
    '"size_pct":2-12,"hold_min":10-180,"sl_pct":0.3-2.0,"tp_pct":0.6-6.0,'
    '"confidence":0.0-1.0,'
    '"history_check":"max 90 zn.","world_check":"max 90 zn.",'
    '"drop_cause":"max 90 zn.","profitability":"max 90 zn.",'
    '"reason":"max 120 zn."}],'
    '"comment":"max 220 zn. - co widzisz na rynku",'
    '"skipped":"max 180 zn. - dlaczego odrzuciłeś pozostałe monety"}'
)


class AITrader:
    def __init__(self, cfg, overlay):
        self.cfg = cfg
        self.overlay = overlay
        self.last_comment = ""
        self.last_ts = 0.0

    def available(self):
        return self.overlay.available()

    def build_context(self, snapshots, positions, risk_info, world=None):
        """Buduje opis rynku z historią (również z okna warmup)."""
        lines = []
        for s in snapshots[:20]:
            hist = s.get("history") or {}
            cg = s.get("cg") or {}
            line = (
                f"{s['symbol']}: px={s['price']:.6g} trend1h={s.get('trend', 0):+d} "
                f"rsi={s.get('rsi', 0):.1f} ema9={s.get('ema_fast', 0):.6g} "
                f"ema21={s.get('ema_slow', 0):.6g} atr%={s.get('atr_pct', 0)*100:.2f} "
                f"vol={s.get('vol_ratio', 0):.1f}x chg1h={s.get('chg1h', 0):+.2f}% "
                f"spread={s.get('spread_bps', 0):.1f}bps"
            )
            if hist:
                line += (
                    f" | HIST({hist.get('bars', 0)} świec): "
                    f"max={hist.get('high', 0):.6g} min={hist.get('low', 0):.6g} "
                    f"od_max={hist.get('drawdown', 0):+.2f}% odbicie={hist.get('recovery', 0):+.2f}% "
                    f"zmiana={hist.get('change', 0):+.2f}% zielone={hist.get('green_ratio', 0):.0%} "
                    f"ruch_max={hist.get('max_up', 0):+.2f}%/{hist.get('max_down', 0):+.2f}% "
                    f"ostatnie8={hist.get('last8', '-')}"
                )
            if cg:
                line += (
                    f" | CG#{cg.get('rank', '?')} 1h={float(cg.get('chg1h', 0) or 0):+.2f}% "
                    f"24h={float(cg.get('chg24h', 0) or 0):+.2f}% "
                    f"7d={float(cg.get('chg7d', 0) or 0):+.2f}% "
                    f"odATH={float(cg.get('ath_drop', 0) or 0):+.1f}%"
                )
            lines.append(line)

        pos = "; ".join(
            f"{p.get('symbol')} {p.get('side')} entry={p.get('entry', 0):.6g} "
            f"pnl={p.get('pnl', 0):+.2f}"
            for p in positions
        ) or "brak"

        world_text = ""
        if isinstance(world, dict):
            world_text = world.get("summary") or ""
        elif world:
            world_text = str(world)

        direction = ("LONG + SHORT" if risk_info.get("allow_short", True) else "TYLKO LONG")
        lev = risk_info.get("leverage", 1)
        memory = str(risk_info.get("memory") or "").strip()
        memory_block = (
            "PAMIĘĆ POPRZEDNICH RUND (czytaj pierwszą i sumuj jej wnioski z obecną sytuacją):\n"
            + memory[:4200] + "\n\n" if memory else ""
        )
        return (
            memory_block +
            f"Portfel: equity={risk_info.get('equity', 0):.2f} USDT, "
            f"cash={risk_info.get('cash', 0):.2f}, "
            f"otwarte={risk_info.get('open_count', 0)}/{risk_info.get('max_open', 8)}, "
            f"dzienny_pnl={risk_info.get('day_pnl', 0):+.2f}, "
            f"trades_dzis={risk_info.get('trades_today', 0)}, "
            f"dopuszczalne strony={direction}, dźwignia={lev}x\n"
            f"LIMIT: maks. {risk_info.get('plan_target', 4)} trade'ów/godz., "
            f"zrobiono {risk_info.get('plan_done', 0)}, zostało {risk_info.get('remaining_min', 60):.0f} min. "
            "Limit to sufit — brak okazji = brak trade'a.\n"
            f"KOSZTY: taker {float(risk_info.get('taker_fee', 0.00055))*100:.3f}%/strona, "
            f"poślizg {float(risk_info.get('slippage_bps', 2.0)):.1f}bps, "
            f"round-trip ≈ {float(risk_info.get('cost_pct', 0.15)):.2f}%. "
            f"Wymagane R:R netto >= {float(risk_info.get('min_net_rr', 1.5)):.2f}.\n"
            f"Otwarte pozycje: {pos}\n"
            f"SYTUACJA NA ŚWIECIE: {world_text or 'brak danych zewnętrznych — nie zmyślaj newsów.'}\n"
            f"HISTORIA I TECHNIKALIA (zamknięte świece + dane z warmup):\n" + "\n".join(lines)
        )

    def decide(self, snapshots, positions, risk_info, force=False):
        """Zwraca {'trades': [...], 'comment': str} albo None.

        force jest ignorowane celowo: plan nie może zmuszać do trade'a.
        """
        if not self.available():
            return None

        allow_short = bool(risk_info.get("allow_short", True))
        remaining_min = float(risk_info.get("remaining_min", 60) or 60)
        hard_cap = float(risk_info.get("max_hold_min", 0) or 0)
        if hard_cap > 0:
            max_hold = max(10.0, min(240.0, hard_cap))
        elif risk_info.get("runtime_sec"):
            # runda ma koniec: pozycja musi zdążyć przed STOP
            max_hold = max(10.0, min(240.0, remaining_min * 0.9))
        else:
            max_hold = 240.0
        ctx = self.build_context(
            snapshots, positions, risk_info, world=risk_info.get("world"))

        must = ""
        if not allow_short:
            must += "\nTylko LONG. Nigdy nie zwracaj side='short'.\n"

        prompt = (
            f"Masz {remaining_min:.0f} minut i sufit {risk_info.get('plan_target', 6)} trade'ów/godz. "
            f"(zrobiono {risk_info.get('plan_done', 0)}). Sufit to limit, nie cel: "
            "jeśli nie ma okazji po kosztach, zwróć pustą listę. Aktywnie szukaj wielu "
            "krótkoterminowych setupów LONG i SHORT (skalping), ale tylko z uzasadnieniem.\n\n"
            f"{ctx}\n\n"
            "OBOWIĄZKOWA ANALIZA (wewnętrznie, potem tylko JSON):\n"
            "1. Dla KAŻDEJ monety i obu kierunków oceń: trend 1h, lokalne szczyty/dołki, "
            "momentum, RSI, EMA9/21, ATR%, wolumen, spread, odległość od max/min z historii "
            "(HIST), zmianę 1h/24h (CG). Nie faworyzuj LONG ani SHORT z góry.\n"
            "2. Rozpoznaj typ setupu: pullback w trendzie, wybicie, odbicie z dołka, "
            "odrzucenie oporu, kontynuacja momentum, konsolidacja. Odrzuć 'losowe' ruchy.\n"
            "3. Oceń wartość oczekiwaną: prawdopodobny zysk netto vs strata netto po kosztach "
            "(taker+spread+slippage). Wylicz netto R:R. Nie wymyślaj prawdopodobieństw — "
            "jeśli brak podstaw, obniż confidence i odrzuć.\n"
            "4. Dobierz sl_pct, tp_pct, hold_min tak, by TP był realny w tym czasie "
            f"(ATR narasta ~sqrt(czasu)). Po kosztach netto >= {float(risk_info.get('min_net_rr', 1.5)):.1f}R "
            f"i TP >= {float(risk_info.get('min_edge_cost_mult', 3.0)):.0f}x koszt. Inaczej odrzuć.\n"
            "5. Sprawdź niezależność: czy nowa pozycja nie zależy od tego samego ruchu BTC "
            "co już otwarte? Nie otwieraj nadmiernie skorelowanych pozycji. Różne monety "
            "mogą dać kilka równoległych okazji, jeśli są niezależne.\n"
            "6. Pamięć rund: zastosuj jej wnioski (kwoty, czasy, werdykty) — nie powtarzaj błędów.\n"
            "7. Ranking: zwróć najlepsze okazje (do 6), każda z własnym uzasadnieniem i "
            "analysis. Jeśli brak edge'a po kosztach — pusta lista + 'skipped'.\n\n"
            "ZASADY:\n"
            "- size_pct 2-12 (5 = standardowy rozmiar z ryzyka). Kod nie przekroczy ryzyka.\n"
            "- sl_pct 0.3-2.0, tp_pct 0.6-6.0, tp_pct >= 1.5*sl_pct.\n"
            "- hold_min 5-180, spójny z tp_pct i ATR.\n"
            "- Nie powtarzaj otwartych symboli. Maks. 1 na bardzo podobną monetę.\n"
            "- Nie zamykaj pozycji przy pierwszym minimalnym zysku; oceniaj czy ruch ma "
            "szansę być kontynuowany.\n"
            f"{must}"
            f"Zwróć TYLKO JSON w formacie: {SCHEMA}"
        )
        obj = self.overlay.chat_json(prompt, system=SYSTEM_PROMPT, max_tokens=2000)
        if not obj:
            return None
        self.last_comment = str(obj.get("comment", ""))[:300]
        self.last_ts = time.time()
        raw = obj.get("trades", [])
        if not isinstance(raw, list):
            return {"trades": [], "comment": self.last_comment}
        allowed = {s["symbol"]: s for s in snapshots}
        open_syms = {p.get("symbol") for p in positions}
        out = []
        for t in raw[:8]:
            trade = self.normalize_trade(t, allowed, open_syms, risk_info, max_hold)
            if trade:
                out.append(trade)
        if not out and obj.get("skipped"):
            self.last_comment = (self.last_comment + " | " + str(obj["skipped"]))[:300]
        return {"trades": out[:6], "comment": self.last_comment}

    def normalize_trade(self, t, allowed, open_syms, risk_info, max_hold):
        """Waliduje pojedynczy trade AI. Zwraca dict albo None (czysta funkcja, testowalna)."""
        if not isinstance(t, dict):
            return None
        sym = str(t.get("symbol", ""))
        side = str(t.get("side", "")).lower()
        if sym not in allowed or sym in open_syms or side not in ("long", "short"):
            return None
        if side == "short" and not risk_info.get("allow_short", True):
            return None

        detail = " ".join(str(t.get(k, ""))[:90] for k in
                          ("history_check", "world_check", "drop_cause", "profitability")).strip()
        reason = str(t.get("reason", "")).strip()
        if not reason and not detail:
            return None

        snap = allowed[sym]
        atr_pct = max(0.05, float(snap.get("atr_pct", 0) or 0) * 100.0)
        cfg_sl = float(self.cfg.strategy.sl_atr_mult)
        cfg_tp = float(self.cfg.strategy.tp_atr_mult)
        try:
            sl_pct = float(t.get("sl_pct"))
        except Exception:
            sl_pct = atr_pct * cfg_sl
        try:
            tp_pct = float(t.get("tp_pct"))
        except Exception:
            tp_pct = sl_pct * (cfg_tp / max(cfg_sl, 1e-9))
        try:
            hold_min = float(t.get("hold_min", 60))
        except Exception:
            hold_min = 60.0
        try:
            conf = float(t.get("confidence", 0.6))
        except Exception:
            conf = 0.6
        try:
            size_pct = float(t.get("size_pct", 5))
        except Exception:
            size_pct = 5.0

        sl_pct = max(0.35, min(2.0, sl_pct))
        hold_min = max(5.0, min(max_hold, hold_min))
        tf_min = max(1.0, float(risk_info.get("tf_min", 15) or 15))
        hold_bars = max(1.0, hold_min / tf_min)
        # realistyczny ruch w czasie: ATR narasta ~ sqrt(czasu)
        max_move = atr_pct * math.sqrt(hold_bars) * 1.3
        tp_pct = max(0.6, min(6.0, tp_pct))
        if tp_pct > max_move:
            tp_pct = max_move
        if tp_pct < sl_pct * 1.5:
            return None

        cost_pct = float(risk_info.get("cost_pct", 0.15) or 0.15)
        net_rr = (tp_pct - cost_pct) / (sl_pct + cost_pct)
        if net_rr < float(risk_info.get("min_net_rr", 1.5)):
            return None
        if tp_pct < float(risk_info.get("min_edge_cost_mult", 3.0)) * cost_pct:
            return None

        return {
            "symbol": sym,
            "side": side,
            "size_pct": max(2.0, min(12.0, size_pct)),
            "hold_min": hold_min,
            "sl_pct": sl_pct,
            "tp_pct": tp_pct,
            "confidence": max(0.0, min(1.0, conf)),
            "reason": (reason or detail)[:160],
            "analysis": detail[:300],
        }
