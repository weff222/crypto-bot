"""
"Mózg" bota: LLM sam skanuje rynek i proponuje transakcje, gdy reguły milczą.

Nowy prompt (v1.3) wymaga od modelu przemyślanej analizy:
1) historia monety (także dane z fazy warmup),
2) sytuacja na świecie (sentymant, kapitalizacja, akcje, nagłówki),
3) co prawdopodobnie wpłynęło na ostatnie spadki,
4) czy ruch do TP jest realny w czasie, który bot ma dostępny.

Wynik jest zawsze walidowany przez RiskManager — AI nie ma ostatniego słowa.
"""
import logging
import time

log = logging.getLogger("ai_trader")

SYSTEM_PROMPT = (
    "Jesteś doświadczonym traderem quant na rynku krypto futures (USDT perp) w trybie paper/testnet. "
    "Twoim celem jest dodatnia expectancy przy ścisłej kontroli ryzyka. "
    "NIE losuj symboli. Najpierw analizujesz historię każdego kandydata, sytuację na świecie "
    "i to, czy cel zysku jest osiągalny w dostępnym czasie. "
    "Jeśli nie masz danych o przyczynie spadku, napisz wprost 'brak danych' — nie zmyślaj newsów. "
    "Zawsze zacznij od lektury pamięci poprzednich rund i zastosuj jej wnioski — "
    "to ma realnie podnosić winrate, nie być tylko opisem. "
    "Odpowiadasz wyłącznie poprawnym JSON, bez markdownu."
)

SCHEMA = (
    '{"trades":[{"symbol":"BTC/USDT:USDT","side":"long"|"short",'
    '"size_pct":2-12,"hold_min":10-180,"confidence":0.0-1.0,'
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
            f"PLAN: cel {risk_info.get('plan_target', 4)} trade'ów, zrobiono {risk_info.get('plan_done', 0)}, "
            f"zostało {risk_info.get('remaining_min', 60):.0f} min, "
            f"{'W TYLE - musisz działać!' if risk_info.get('behind') else 'na czasie'}\n"
            f"Otwarte pozycje: {pos}\n"
            f"SYTUACJA NA ŚWIECIE: {world_text or 'brak danych zewnętrznych — nie zmyślaj newsów.'}\n"
            f"HISTORIA I TECHNIKALIA (dane z okna analizy/warmup oraz świece):\n" + "\n".join(lines)
        )

    def decide(self, snapshots, positions, risk_info, force=False):
        """Zwraca {'trades': [...], 'comment': str} albo None."""
        if not self.available():
            return None

        allow_short = bool(risk_info.get("allow_short", True))
        remaining_min = float(risk_info.get("remaining_min", 60) or 60)
        # AI wybiera długość pozycji, ale nigdy poza czas ustawiony przez użytkownika.
        max_hold = max(10.0, min(240.0, remaining_min * 0.9))
        hard_cap = float(risk_info.get("max_hold_min", 0) or 0)
        if hard_cap > 0:
            max_hold = min(max_hold, hard_cap)
        ctx = self.build_context(
            snapshots, positions, risk_info, world=risk_info.get("world"))

        must = ""
        if force:
            must = (
                "\nWAŻNE: plan jest w tyle. Wybierz NAJLEPSZĄ dostępną okazję i zaproponuj "
                "przynajmniej 1 trade z niższą pewnością. Nie zmieniaj zasad analizy — "
                "nadal podaj historię, świat i realność zysku.\n"
            )
        if not allow_short:
            must += "\nTylko LONG. Nigdy nie zwracaj side='short'.\n"

        prompt = (
            f"Masz {remaining_min:.0f} minut i cel {risk_info.get('plan_target', 4)} trade'ów "
            f"(zrobiono {risk_info.get('plan_done', 0)}). "
            "Przeanalizuj dane i zaproponuj 1-3 najprzemyślniejsze transakcje TERAZ.\n\n"
            f"{ctx}\n\n"
            "OBOWIĄZKOWA ANALIZA (zrób ją wewnętrznie, potem zwróć tylko pola w JSON):\n"
            "1. Dla każdego kandydata sprawdź historię: trend, maximum/minimum, aktualne "
            "odchylenie od maximum, odbicie, zmienność ATR, wolumen i czy to jest cofnięcie "
            "w trendzie, czy odwrócenie. Wykorzystaj także dane z fazy analizy (HIST).\n"
            "2. Uwzględnij świat: strach/chciwość, zmianę kapitalizacji, dominację BTC, "
            "spadki/zwyżki akcji i nagłówki. Jeśli brak danych, napisz 'brak danych'.\n"
            "3. Zastanów się, co mogło wywołać ostatnie spadki danej monety "
            "(np. realizacja zysków po wzroście, słabszy sentymant, przecena całego rynku) "
            "i czy ryzyko się zmniejszyło. Nie zmyślaj konkretnych wydarzeń.\n"
            "4. Sprawdź realność zysku: zakładany TP musi być możliwy do przejścia w "
            f"hold_min (max {max_hold:.0f} min) przy podanym ATR i zmienności. "
            "Jeśli wymagany ruch jest nierealny, odrzuć monetę i napisz to w 'skipped'.\n"
            "5. Nie powtarzaj otwartych symboli. Nie losuj — wybierz najlepszy stosunek "
            "jakości analizy do ryzyka. Maks. 1 pozycja na bardzo podobną monetę.\n"
            "6. Jeśli pamięć poprzednich rund jest podana, dodaj jej wnioski do oceny: "
            "kwoty, czasy i werdykty z poprzednich rund mają zmienić wybór monety, "
            "rozmiaru i czasu trwania. Jeśli sytuacja się powtarza, nie powtarzaj błędu.\n\n"
            "ZASADY:\n"
            "- Long przy trendzie w górę lub odbiciu z wyraźnego dołka; short przy trendzie "
            "w dół lub odrzuceniu oporu. Nie wchodź pod prąd bez powodu.\n"
            "- size_pct = % equity na pozycję (2-12). hold_min = planowany czas (10-"
            f"{int(max_hold)}).\n"
            "- Jeśli żadna moneta nie spełnia kryteriów, zwróć pustą listę i wyjaśnij w 'skipped'.\n"
            f"{must}"
            f"Zwróć TYLKO JSON w formacie: {SCHEMA}"
        )
        obj = self.overlay.chat_json(prompt, system=SYSTEM_PROMPT, max_tokens=1400)
        if not obj:
            return None
        self.last_comment = str(obj.get("comment", ""))[:300]
        self.last_ts = time.time()
        raw = obj.get("trades", [])
        if not isinstance(raw, list):
            return {"trades": [], "comment": self.last_comment}
        allowed = {s["symbol"] for s in snapshots}
        open_syms = {p.get("symbol") for p in positions}
        out = []
        for t in raw[:6]:
            if not isinstance(t, dict):
                continue
            sym = str(t.get("symbol", ""))
            side = str(t.get("side", "")).lower()
            if sym not in allowed or sym in open_syms or side not in ("long", "short"):
                continue
            if side == "short" and not allow_short:
                continue
            detail = " ".join(str(t.get(k, ""))[:90] for k in
                              ("history_check", "world_check", "drop_cause", "profitability")).strip()
            reason = str(t.get("reason", "")).strip()
            if not reason and not detail:
                # AI podał trade bez uzasadnienia — odrzuć (ma być przemyślany, nie losowy)
                continue
            try:
                size_pct = float(t.get("size_pct", 5))
            except Exception:
                size_pct = 5.0
            try:
                hold_min = float(t.get("hold_min", 60))
            except Exception:
                hold_min = 60.0
            try:
                conf = float(t.get("confidence", 0.6))
            except Exception:
                conf = 0.6
            out.append({
                "symbol": sym,
                "side": side,
                "size_pct": max(1.0, min(20.0, size_pct)),
                "hold_min": max(5.0, min(max_hold, hold_min)),
                "confidence": max(0.0, min(1.0, conf)),
                "reason": (reason or detail)[:160],
                "analysis": detail[:300],
            })
        if not out and obj.get("skipped"):
            self.last_comment = (self.last_comment + " | " + str(obj["skipped"]))[:300]
        return {"trades": out[:3], "comment": self.last_comment}
