"""
"Mózg" bota: LLM sam skanuje rynek i proponuje transakcje, gdy reguły milczą.
To uzupełnienie strategii TrendPullback - nie zastępuje risk managera.
Wynik jest zawsze walidowany przez RiskManager i może być odrzucony.
"""
import logging
import time

log = logging.getLogger("ai_trader")

SYSTEM_PROMPT = (
    "Jesteś doświadczonym traderem quant na rynku krypto futures (Bybit USDT perp). "
    "Handlujesz w trybie paper/testnet. Twoim celem jest dodatnia expectancy przy kontroli ryzyka. "
    "Masz skanować rynek i wskazywać okazje. Znajdź najlepsze 1-3 okazje i zaproponuj trade'y. "
    "Nie wymyślaj symboli spoza listy. Nie proponuj transakcji na symbolach, które już są otwarte. "
    "Preferuj akcję nad bezczynnością — zawsze spróbuj znaleźć przynajmniej 1 okazję. "
    "Odpowiadasz wyłącznie poprawnym JSON."
)

SCHEMA = (
    '{"trades":[{"symbol":"BTC/USDT:USDT","side":"long"|"short","size_pct":2-15,'
    '"hold_min":15-240,"confidence":0.0-1.0,"reason":"max 120 znaków"}],'
    '"comment":"max 200 znaków - co widzisz na rynku"}'
)


class AITrader:
    def __init__(self, cfg, overlay):
        self.cfg = cfg
        self.overlay = overlay
        self.last_comment = ""
        self.last_ts = 0.0

    def available(self):
        return self.overlay.available()

    def build_context(self, snapshots, positions, risk_info):
        lines = []
        for s in snapshots[:18]:
            lines.append(
                f"{s['symbol']}: px={s['price']:.6g} trend1h={s.get('trend',0):+d} "
                f"rsi={s.get('rsi', 0):.1f} ema9={s.get('ema_fast', 0):.6g} "
                f"ema21={s.get('ema_slow', 0):.6g} atr%={s.get('atr_pct', 0)*100:.2f} "
                f"vol={s.get('vol_ratio', 0):.1f}x chg1h={s.get('chg1h', 0):+.2f}% "
                f"spread={s.get('spread_bps', 0):.1f}bps"
            )
        pos = "; ".join(
            f"{p.get('symbol')} {p.get('side')} entry={p.get('entry', 0):.6g} pnl={p.get('pnl', 0):+.2f}"
            for p in positions
        ) or "brak"
        return (
            f"Portfel: equity={risk_info.get('equity', 0):.2f} USDT, "
            f"cash={risk_info.get('cash', 0):.2f}, "
            f"otwarte={risk_info.get('open_count', 0)}/{risk_info.get('max_open', 10)}, "
            f"dzienny_pnl={risk_info.get('day_pnl', 0):+.2f}, "
            f"trades_dzis={risk_info.get('trades_today', 0)}\n"
            f"PLAN: cel {risk_info.get('plan_target', 3)} trade'ów, zrobiono {risk_info.get('plan_done', 0)}, "
            f"zostało {risk_info.get('remaining_min', 60):.0f} min, "
            f"{'W TYLE - musisz działać!' if risk_info.get('behind') else 'na czasie'}\n"
            f"Otwarte pozycje: {pos}\n"
            f"Rynek (15m + trend 1h):\n" + "\n".join(lines)
        )

    def decide(self, snapshots, positions, risk_info, force=False):
        """Zwraca {'trades': [...], 'comment': str} albo None."""
        if not self.available():
            return None
        ctx = self.build_context(snapshots, positions, risk_info)
        must = ""
        if force:
            must = ("\nWAŻNE: Od dłuższego czasu nie było żadnego trade'u (lub plan jest w tyle). "
                    "MUSISZ zaproponować przynajmniej 1 trade, nawet z niższą pewnością. "
                    "Wybierz najlepszą dostępną okazję.\n")
        prompt = (
            f"Masz {risk_info.get('remaining_min', 60):.0f} minut i cel {risk_info.get('plan_target', 3)} trade'ów "
            f"(zrobiono {risk_info.get('plan_done', 0)}). "
            "Przeanalizuj rynek i zaproponuj 1-3 transakcje z najlepszym stosunkiem zysku do ryzyka TERAZ.\n\n"
            f"{ctx}\n\n"
            "Zasady:\n"
            "- ZAWSZE znajdź przynajmniej 1 okazję, jeśli jest jakikolwiek trend lub ruch. Nie zwracaj pustej listy bez powodu.\n"
            "- long gdy trend 1h w górę i RSI < 60; short gdy trend 1h w dół i RSI > 40.\n"
            "- Preferuj wysoką zmienność (atr% > 0.1%) i wolumen > 0.8x średniej.\n"
            "- Nie otwieraj pod prąd silnego trendu 1h (ale cofnięcie w trendzie to OK).\n"
            "- size_pct to % equity na pozycję (3-12). hold_min to planowany czas trzymania (15-120).\n"
            "- Jeśli rynek jest kompletnie płaski (atr% < 0.05% i brak trendu), zwróć pustą listę.\n"
            f"{must}"
            f"Zwróć TYLKO JSON w formacie: {SCHEMA}"
        )
        obj = self.overlay.chat_json(prompt, system=SYSTEM_PROMPT, max_tokens=800)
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
        for t in raw[:5]:
            if not isinstance(t, dict):
                continue
            sym = str(t.get("symbol", ""))
            side = str(t.get("side", "")).lower()
            if sym not in allowed or sym in open_syms or side not in ("long", "short"):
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
                "hold_min": max(5.0, min(480.0, hold_min)),
                "confidence": max(0.0, min(1.0, conf)),
                "reason": str(t.get("reason", ""))[:160],
            })
        return {"trades": out[:3], "comment": self.last_comment}
