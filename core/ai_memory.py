"""
Lokalna pamięć wniosków AI po każdej rundzie tradingu.

Zasady:
- po rundzie Gemini wystawia werdykt (czy warto było inwestować w tym przedziale),
- wpisy zapisują się lokalnie (bez ręcznego importu),
- bot czyta pamięć na początku każdej następnej rundy,
- po 5 szczegółowych wpisach, przy kolejnej (6.) rundzie, poprzednie pięć jest
  sklejanych do jednej, równie konkretnej notatki (żeby nie zapychać promptu),
- z okna „Pamięć AI" można skopiować gotowy prompt do czatu z AI
  albo wkleić tam odpowiedź z powrotem jako nowy wpis.
"""
import json
import os
import threading
import time
import uuid

MEMORY_DIR = os.path.join(os.path.expanduser("~"), ".config", "kryptobot")
MEMORY_FILE = os.path.join(MEMORY_DIR, "ai_memory.json")

DETAIL_LIMIT = 6       # szósty wpis kompaktuje poprzednie 5 szczegółowych
MAX_ENTRIES = 12       # tyle notatek trzymamy na dysku
CONTEXT_CHARS = 4200   # limit pamięci w jednym prompcie

EXPORT_HEADER = (
    "TO JEST TWOJA LOKALNA PAMIĘĆ Z POPRZEDNICH RUND TRADINGU.\n"
    "Zacznij każdą analizę od przeczytania jej w całości i traktuj wnioski jako "
    "doświadczenie, które ma realnie zmienić Twoje decyzje. Nie powtarzaj błędów, "
    "które już tu opisaliśmy. Pamiętaj o kwocie, czasie trwania rundy i o tym, "
    "czy inwestycja w tamtym przedziale miała sens. Po nowej rundzie dopisz kolejny, "
    "tak samo szczegółowy wpis (werdykt + liczby + wnioski na przyszłość).\n\n"
)

ROUND_SCHEMA = (
    '{"worth_it":true,"verdict":"WARTO|OSTROŻNIE|NIE WARTO","score":0-10,'
    '"analysis":"max 500 zn. - kwota, czas, liczby i czy miało sens",'
    '"lessons":["max 180 zn.","max 180 zn."],'
    '"next_rules":"max 300 zn. - konkretne zasady na kolejną rundę",'
    '"text":"max 900 zn. - gotowa, szczegółowa notatka do pamięci"}'
)


def _num(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def _fmt_ts(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:
        return "?"


def _short(text, limit=900):
    text = str(text or "").strip()
    return text[:limit]


class AIMemory:
    """Dodaje, kompaktuje i udostępnia wnioski z poprzednich rund."""

    def __init__(self, path=None):
        self.path = path or MEMORY_FILE
        self._lock = threading.RLock()
        self.entries = []
        self.load()

    # ---------- dysk ----------
    def load(self):
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                items = data.get("entries", []) if isinstance(data, dict) else []
                self.entries = [e for e in items if isinstance(e, dict) and e.get("text")]
            except Exception:
                self.entries = []
        return self.entries

    def save(self):
        with self._lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                try:
                    os.chmod(os.path.dirname(self.path), 0o700)
                except Exception:
                    pass
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "entries": self.entries}, f,
                              ensure_ascii=False, indent=2)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except Exception:
                pass

    # ---------- odczyt ----------
    def context_text(self, max_chars=CONTEXT_CHARS):
        """Pamięć w formie gotowej do wklejenia na początku promptu."""
        with self._lock:
            chunks = []
            used = 0
            for e in reversed(self.entries):
                block = _short(e.get("text"), 1200)
                if not block:
                    continue
                if used + len(block) > max_chars:
                    chunks.append("(...starsze wpisy skrócone, żeby nie zapychać promptu)")
                    break
                chunks.append(block)
                used += len(block)
            return "\n\n".join(reversed(chunks))

    def export_prompt(self):
        ctx = self.context_text()
        if not ctx:
            return (EXPORT_HEADER + "Pamięć jest pusta — rozegraj pierwszą rundę, "
                    "a bot dopisze tu swój werdykt.\n")
        return EXPORT_HEADER + ctx + "\n\nMasz też podać wynik tej rundy w JSON: " + ROUND_SCHEMA

    def summary(self):
        with self._lock:
            details = sum(1 for e in self.entries if e.get("kind") != "compact")
            return {
                "count": len(self.entries),
                "details": details,
                "last": self.entries[-1] if self.entries else None,
            }

    # ---------- zapis ----------
    def _make_entry(self, stats, verdict, kind="detail"):
        stats = stats if isinstance(stats, dict) else {}
        text = verdict.get("text") or _local_note(stats, verdict)
        return {
            "id": uuid.uuid4().hex[:10],
            "ts": _num(stats.get("end_ts"), time.time()),
            "kind": kind,
            "source": verdict.get("source") or "auto",
            "worth_it": bool(verdict.get("worth_it", False)),
            "verdict": _short(verdict.get("verdict") or "WPIS", 60),
            "score": _num(verdict.get("score"), 0),
            "analysis": _short(verdict.get("analysis"), 700),
            "lessons": [str(x)[:200] for x in (verdict.get("lessons") or [])[:4]],
            "next_rules": _short(verdict.get("next_rules"), 400),
            "stats": {
                "start": stats.get("start", ""), "end": stats.get("end", ""),
                "duration_sec": round(_num(stats.get("duration_sec")), 1),
                "capital": round(_num(stats.get("capital")), 2),
                "final_equity": round(_num(stats.get("final_equity")), 2),
                "pnl": round(_num(stats.get("pnl")), 2),
                "pnl_pct": round(_num(stats.get("pnl_pct")), 2),
                "trades": int(_num(stats.get("trades"))),
                "winrate": round(_num(stats.get("winrate")), 1),
                "plan": stats.get("plan", ""),
                "mode": stats.get("mode", ""),
            },
            "text": _short(text, 1400),
        }

    def record(self, stats, ai=None, log=None):
        """Podsumowuje rundę (Gemini, albo lokalnie gdy AI niedostępne) i zapisuje."""
        verdict = None
        if ai is not None:
            try:
                verdict = ai.summarize_round(stats, self.context_text())
            except Exception as e:
                if log:
                    log(f"PAMIĘĆ AI: podsumowanie niedostępne ({e}) — zapisuję dane lokalnie.")
        if not isinstance(verdict, dict):
            if ai is not None and log:
                log("PAMIĘĆ AI: Gemini nie odpowiedział — zapisuję lokalny werdykt (liczby rundy).")
            verdict = _local_verdict(stats)
        else:
            verdict["source"] = getattr(ai, "provider", None) or "ai"
        entry = self._make_entry(stats, verdict)

        with self._lock:
            self.entries.append(entry)
            self._trim_locked()
        self.save()
        if log:
            log(f"PAMIĘĆ AI [{entry['verdict']}]: {entry['analysis'][:220]}")
        self.compact(ai, log=log)
        return entry

    def add_text(self, text, verdict="WPIS Z AI"):
        """Ręczny import notatki wklejonej z czatu AI."""
        text = _short(text, 1400)
        if not text:
            return None
        entry = {
            "id": uuid.uuid4().hex[:10], "ts": time.time(), "kind": "manual",
            "source": "manual", "worth_it": False, "verdict": _short(verdict, 60), "score": 0,
            "analysis": "", "lessons": [], "next_rules": "", "stats": {}, "text": text,
        }
        with self._lock:
            self.entries.append(entry)
            self._trim_locked()
        self.save()
        return entry

    def delete(self, entry_id):
        with self._lock:
            before = len(self.entries)
            self.entries = [e for e in self.entries if e.get("id") != entry_id]
        if len(self.entries) != before:
            self.save()
            return True
        return False

    def clear(self):
        with self._lock:
            self.entries = []
        self.save()

    def compact(self, ai=None, log=None):
        """Przy 6. wpisie sklei poprzednie 5 szczegółowych w jedną notatkę."""
        with self._lock:
            details = [e for e in self.entries if e.get("kind") != "compact"]
            if len(details) < DETAIL_LIMIT:
                return False
            older, newest = details[:-1], details[-1]
        merged = None
        if ai is not None:
            try:
                merged = ai.compact_memories([e.get("text", "") for e in older])
            except Exception as e:
                if log:
                    log(f"PAMIĘĆ AI: kompaktacja niedostępna ({e}) — zostawiam szczegóły.")
        if not isinstance(merged, dict):
            merged = {
                "text": "PODSUMOWANIE wcześniejszych rund:\n" + "\n\n".join(
                    e.get("text", "") for e in older),
                "verdict": "PODSUMOWANIE",
                "lessons": [],
            }
        if not merged.get("source"):
            merged["source"] = getattr(ai, "provider", None) or "auto"
        compact_entry = self._make_entry(
            {"start": _fmt_ts(older[0].get("ts")), "end": _fmt_ts(older[-1].get("ts")),
             "duration_sec": sum(_num(e.get("stats", {}).get("duration_sec")) for e in older),
             "capital": _num(older[0].get("stats", {}).get("capital")),
             "pnl": sum(_num(e.get("stats", {}).get("pnl")) for e in older),
             "trades": sum(int(_num(e.get("stats", {}).get("trades"))) for e in older),
             "end_ts": older[-1].get("ts")},
            merged, kind="compact")
        with self._lock:
            self.entries = [e for e in self.entries if e.get("id") not in
                            {x.get("id") for x in older}]
            self.entries.insert(0, compact_entry)
            self._trim_locked()
        self.save()
        if log:
            log(f"PAMIĘĆ AI: skompaktowano {len(older)} rund w jedną notatkę.")
        return True

    def _trim_locked(self):
        if len(self.entries) <= MAX_ENTRIES:
            return
        # najpierw wyrzucaj najstarsze kompakty, potem najstarsze wpisy
        while len(self.entries) > MAX_ENTRIES:
            compacts = [i for i, e in enumerate(self.entries) if e.get("kind") == "compact"]
            idx = compacts[0] if compacts else 0
            self.entries.pop(idx)


def _local_verdict(stats):
    """Awaryjny werdykt bez AI — zawsze z kwotą, czasem i oceną sensu."""
    pnl = _num(stats.get("pnl"))
    trades = int(_num(stats.get("trades")))
    wr = _num(stats.get("winrate"))
    dur = _num(stats.get("duration_sec"))
    capital = _num(stats.get("capital"))
    worth = pnl > 0 and (wr >= 45 or trades == 0)
    verdict = "WARTO" if worth else ("OSTROŻNIE" if pnl >= 0 else "NIE WARTO")
    score = 7.0 if worth else (4.0 if pnl >= 0 else 2.0)
    lessons = []
    if not trades:
        lessons.append("Rynek nie dał okazji — bez handlu lepiej niż wymuszać transakcje.")
    if wr and wr < 45:
        lessons.append("Winrate poniżej 45% — za ciasne TP albo wejścia pod prąd trendu.")
    if pnl < 0:
        lessons.append("Runda stratna — zmniejsz rozmiar i sprawdź realność TP w danym czasie.")
    if not lessons:
        lessons.append("Zachowaj ten styl: kierunek, TP i czasy były opłacalne w tym przedziale.")
    return {
        "worth_it": worth, "verdict": verdict, "score": score,
        "analysis": (f"Kapitał {capital:.0f} USDT, czas {dur/60:.0f} min, {trades} trade'ów, "
                     f"winrate {wr:.0f}%, wynik {pnl:+.2f} USDT ({_num(stats.get('pnl_pct')):+.2f}%). "
                     f"Werdykt: {verdict}."),
        "lessons": lessons,
        "next_rules": "Przy podobnych danych porównaj winrate i PnL z tą rundą przed wejściem.",
        "text": "",
    }


def _local_note(stats, verdict):
    return (
        f"[RUNDA {stats.get('start', '?')} -> {stats.get('end', '?')} | "
        f"{_num(stats.get('duration_sec'))/60:.0f} min | "
        f"kapitał {_num(stats.get('capital')):.0f} USDT | "
        f"{int(_num(stats.get('trades')))} trade'ów | "
        f"winrate {_num(stats.get('winrate')):.0f}% | "
        f"PnL {_num(stats.get('pnl')):+.2f} USDT]\n"
        f"Werdykt: {verdict.get('verdict', '?')} ({_num(verdict.get('score')):.0f}/10). "
        f"{verdict.get('analysis', '')}\n"
        "Wnioski: " + "; ".join(verdict.get("lessons") or []) + "\n"
        f"Na przyszłość: {verdict.get('next_rules', '')}"
    )
