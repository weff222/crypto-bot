"""
Warstwa "myśląca" bota: LLM (Gemini / OpenAI) ocenia sygnały i skanuje rynek.
- Automatyczne wykrywanie providera po prefiksie klucza i najlepszego modelu.
- Twardy fallback do reguł, gdy brak klucza / błąd / limit API.
- Backoff po błędzie, żeby nie spamować requestami.
"""
import json
import logging
import time
import urllib.error
import urllib.request

log = logging.getLogger("ai_overlay")

# Modele, które w praktyce odpowiadają szybko i stabilnie. Nowe "gemini-4-*"
# bywają przeciążone (503/429), więc wybieramy je dopiero na końcu.
PREFERRED_GEMINI = (
    "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest",
    "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.6-flash",
    "gemini-3.7-flash", "gemini-3.8-flash",
)
SKIP_GEMINI = ("gemma", "nano-banana", "banana", "omni", "lyria", "hydrogen",
               "argon", "carbon", "neon")


class AIOverlay:
    def __init__(self, cfg):
        self.cfg = cfg.llm
        self.bot_cfg = cfg
        self.provider = None
        self.model = None
        self._detected = False
        self._detect_fail_until = 0.0
        self._fail_until = 0.0
        self._last_error = ""
        self._last_ok_ts = 0.0
        self._calls = 0

    # ---------- status ----------
    @property
    def enabled(self):
        return bool(self.cfg.enabled and self.cfg.api_key)

    def available(self):
        return self.enabled and time.time() >= self._fail_until

    def status(self):
        if not self.cfg.enabled:
            return "LLM wyłączony"
        if not self.cfg.api_key:
            return "brak klucza API"
        if not self._detected:
            return "gotowy (model wykryje się przy 1. sygnale)"
        if not self.provider or not self.model:
            return f"nie wykryto modelu ({self._last_error or 'brak odpowiedzi'})"
        if time.time() < self._fail_until:
            return f"{self.provider}/{self.model} (backoff: {self._last_error[:60]})"
        return f"{self.provider} / {self.model}"

    def describe(self):
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "model": self.model,
            "status": self.status(),
            "calls": self._calls,
            "last_error": self._last_error,
        }

    # ---------- wykrywanie ----------
    def detect(self, force=False):
        if self._detected and not force:
            return self.provider, self.model
        if not force and time.time() < self._detect_fail_until:
            return None, None  # spróbuj ponownie za chwilę, nie spamuj API
        key = self.cfg.api_key.strip()
        if not key:
            return None, None

        pref = key[:4]
        order = []
        prov_cfg = (self.cfg.provider or "auto").lower()
        if prov_cfg == "gemini":
            order = ["gemini"]
        elif prov_cfg == "openai":
            order = ["openai"]
        elif key.startswith("AIza"):
            order = ["gemini"]
        elif key.startswith("sk-"):
            order = ["openai"]
        else:
            order = ["gemini", "openai"]

        for prov in order:
            try:
                model = self._detect_gemini(key) if prov == "gemini" else self._detect_openai(key)
            except Exception as e:
                self._last_error = f"{prov}: {e}"
                model = None
            if not model and prov == "gemini":
                for fallback_model in PREFERRED_GEMINI:
                    try:
                        if self._probe_gemini(key, fallback_model):
                            model = fallback_model
                            break
                    except Exception:
                        pass
            if model:
                self.provider, self.model = prov, model
                self._detected = True
                self._last_error = ""
                log.info("Wykryto LLM: %s / %s", prov, model)
                return prov, model
        # nie blokuj na zawsze: za minutę spróbuj wykryć model ponownie
        self._detected = False
        self._detect_fail_until = time.time() + 60
        self.provider = self.model = None
        return None, None

    def _detect_gemini(self, key):
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        with urllib.request.urlopen(url, timeout=12) as r:
            data = json.loads(r.read())
        cands = []
        for m in data.get("models", []):
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            name = (m.get("name") or "").replace("models/", "")
            if not name:
                continue
            low = name.lower()
            if any(x in low for x in ("embedding", "aqa", "imagen", "veo", "image",
                                      "tts", "transcribe", "computer-use", "preview")):
                continue
            if any(x in low for x in SKIP_GEMINI):
                continue
            # modele 2.x wycofane dla nowych użytkowników (API zwraca 404)
            if low.startswith("gemini-2."):
                continue
            cands.append(name)
        if not cands:
            return None

        def ver(n):
            import re
            m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return float(m.group(1)) if m else 0.0

        def score(n):
            # wyższa wersja = nowszy model; flash szybszy i tańszy niż pro
            s = ver(n) * 1000
            if "flash" in n: s += 20
            if "pro" in n: s += 5
            return s

        cands.sort(key=score, reverse=True)
        # Najpierw sprawdź sprawdzone, lekkie modele — to one realnie odpowiadają
        # w darmowym limicie. Dopiero potem nowsze, jeśli te pierwsze padną.
        for name in PREFERRED_GEMINI:
            if name not in cands and name not in ("gemini-flash-latest",
                                                  "gemini-3.1-flash-lite"):
                continue
            # Lekki model potrafi odpowiedzieć po dłuższym "zimnym" starcie —
            # dajemy mu dwie szanse, zanim przejdziemy do cięższych modeli.
            for _attempt in range(2):
                try:
                    if self._probe_gemini(key, name):
                        return name
                except Exception:
                    continue
        for name in cands[:4]:
            try:
                if self._probe_gemini(key, name):
                    return name
            except Exception:
                continue
        return None

    def _probe_gemini(self, key, model):
        """Sprawdź czy model działa (minimalne zapytanie)."""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        body = {"contents": [{"parts": [{"text": "Reply OK"}]}],
                "generationConfig": {"maxOutputTokens": 10,
                                     "thinkingConfig": {"thinkingBudget": 0}}}
        data = json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            resp = json.loads(r.read())
        return bool(resp.get("candidates"))

    def _detect_openai(self, key):
        """Wykryj najlepszy dostępny model OpenAI."""
        req = urllib.request.Request(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {key}"},
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            data = json.loads(r.read())
        cands = []
        for m in data.get("data", []):
            n = m.get("id", "")
            low = n.lower()
            if any(x in low for x in ("embedding", "tts", "whisper", "dall-e", "moderation", "audio")):
                continue
            if low.startswith("gpt-") or low.startswith("o1") or low.startswith("o3") or low.startswith("o4"):
                cands.append(n)
        if not cands:
            return None

        def score(n):
            s = 0.0
            if "4o-mini" in n: s += 100
            elif "4o" in n: s += 90
            elif "4.1-mini" in n: s += 85
            elif "4.1" in n: s += 80
            elif "o4-mini" in n: s += 70
            elif "o3-mini" in n: s += 60
            if "mini" in n: s += 5
            return s

        cands.sort(key=score, reverse=True)
        return cands[0]

    # ---------- wywołanie ----------
    def _call(self, prompt, system=None, max_tokens=None, json_mode=True):
        prov, model = self.detect()
        if not prov or not model:
            raise RuntimeError("brak modelu LLM")
        max_tokens = max_tokens or self.cfg.max_tokens
        if prov == "gemini":
            url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
                   f"{model}:generateContent?key={self.cfg.api_key}")
            gen = {"temperature": self.cfg.temperature, "maxOutputTokens": max_tokens,
                   # Bez długiego "myślenia" w tle — bot musi zdążyć w runtime.
                   "thinkingConfig": {"thinkingBudget": 0}}
            if json_mode:
                gen["responseMimeType"] = "application/json"
            body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen}
            if system:
                body["systemInstruction"] = {"parts": [{"text": system}]}
            data = json.dumps(body).encode()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.cfg.timeout_sec) as r:
                resp = json.loads(r.read())
            cands = resp.get("candidates", [])
            if cands:
                parts = cands[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "")
            raise RuntimeError(f"pusta odpowiedź Gemini: {str(resp)[:120]}")

        # OpenAI
        body = {
            "model": model,
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}],
            "temperature": self.cfg.temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions", data=data,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.cfg.api_key}"},
        )
        with urllib.request.urlopen(req, timeout=self.cfg.timeout_sec) as r:
            resp = json.loads(r.read())
        choices = resp.get("choices", [])
        if choices:
            return choices[0].get("message", {}).get("content", "")
        raise RuntimeError(f"pusta odpowiedź OpenAI: {str(resp)[:120]}")

    def chat_json(self, prompt, system=None, max_tokens=None):
        """Zwraca dict albo None. Backoff po błędzie (30s)."""
        if not self.available():
            return None
        json_mode = True
        try:
            try:
                raw = self._call(prompt, system=system, max_tokens=max_tokens, json_mode=json_mode)
            except urllib.error.HTTPError as e:
                body = ""
                try:
                    body = e.read().decode()[:200]
                except Exception:
                    pass
                if json_mode and e.code in (400, 422):
                    log.warning("LLM HTTP %s z json_mode, ponawiam bez: %s", e.code, body)
                    raw = self._call(prompt, system=system, max_tokens=max_tokens, json_mode=False)
                else:
                    raise
            self._calls += 1
            self._last_ok_ts = time.time()
            obj = self._parse_json(raw)
            if obj is None:
                self._last_error = "niepoprawny JSON"
            return obj
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode()[:200]
            except Exception:
                pass
            self._last_error = f"HTTP {e.code}: {body}"
            self._fail_until = time.time() + 30
            # 404 = model wycofany -> wymuś ponowną detekcję przy następnym wywołaniu
            if e.code == 404:
                self._detected = False
                self.provider = self.model = None
                log.warning("LLM model niedostępny (404) - ponowna detekcja przy następnym wywołaniu")
            log.warning("LLM HTTP %s: %s", e.code, body)
            return None
        except Exception as e:
            self._last_error = str(e)[:200]
            self._fail_until = time.time() + 30
            log.warning("LLM call failed: %s", e)
            return None

    @staticmethod
    def _parse_json(raw):
        raw = (raw or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            return json.loads(raw[start:end + 1])
        except Exception:
            return None

    # ---------- ocena sygnału ----------
    def review_signal(self, signal, symbol, price, context, market_info=None):
        """Zwraca {action: take|skip|adjust, size_mult, reason}."""
        fallback = {"action": "take", "size_mult": 1.0, "reason": "fallback reguł"}
        if not self.enabled:
            return fallback
        if not self.available():
            return {**fallback, "reason": "LLM backoff"}

        mi = market_info or {}
        risk_dist = abs(signal.entry - signal.stop_loss)
        reward_dist = abs(signal.take_profit - signal.entry)
        rr = (reward_dist / risk_dist) if risk_dist > 0 else 0.0
        fee = float(getattr(self.bot_cfg, "taker_fee", 0.00055))
        slip = float(getattr(self.bot_cfg, "slippage_bps", 2.0))
        spread = float(mi.get("spread_bps", 2.0) or 2.0)
        cost_pct = (2 * fee + 2 * slip / 10000 + spread / 10000) * 100
        cost_px = signal.entry * cost_pct / 100
        net_rr = ((reward_dist - cost_px) / (risk_dist + cost_px)
                  if risk_dist > 0 else 0.0)
        prompt = (
            f"SYGNAŁ: {symbol} {signal.side.upper()}\n"
            f"entry={price:.6g} sl={signal.stop_loss:.6g} tp={signal.take_profit:.6g} "
            f"R:R brutto={rr:.2f} netto={net_rr:.2f} confidence={signal.confidence:.2f}\n"
            f"koszt round-trip ≈ {cost_pct:.2f}% (taker+spread+poślizg)\n"
            f"powód_reguł: {signal.reason}\n"
            f"rynek: trend_1h={mi.get('trend', '?')} rsi={mi.get('rsi', 0):.1f} "
            f"atr%={mi.get('atr_pct', 0)*100:.2f} vol={mi.get('vol_ratio', 0):.1f}x "
            f"spread={mi.get('spread_bps', 0):.1f}bps zmiana_1h={mi.get('chg1h', 0):+.2f}%\n"
            f"portfel: {context}\n\n"
            "Zadanie: oceń, czy TEN sygnał warto wykonać TERAZ.\n"
            "Zasady: TAKE tylko gdy nie ma przeciwwskazań i edge po kosztach jest dodatni. "
            "SKIP przy wyraźnym zagrożeniu (trend 1h przeciwny, ekstremalna zmienność, "
            "spread > 15bps, brak płynności, już duża ekspozycja w tę stronę, netto < 1.2R). "
            "ADJUST gdy warto zmniejszyć lub zwiększyć rozmiar. Przy niepewności wybierz SKIP.\n"
            'Zwróć TYLKO JSON: {"action":"take"|"skip"|"adjust","size_mult":0.0-2.0,'
            '"reason":"max 120 znaków po polsku"}'
        )
        system = ("Jesteś doświadczonym risk managerem quant tradingu na krypto futures. "
                  "Jesteś konkretny, ostrożny i nigdy nie kłamiesz. Odpowiadasz tylko JSON.")
        obj = self.chat_json(prompt, system=system, max_tokens=250)
        if not obj:
            return fallback
        action = str(obj.get("action", "take")).lower()
        if action not in ("take", "skip", "adjust"):
            action = "take"
        try:
            mult = float(obj.get("size_mult", 1.0))
        except Exception:
            mult = 1.0
        mult = max(0.0, min(2.0, mult))
        reason = str(obj.get("reason", ""))[:160]
        return {"action": action, "size_mult": mult, "reason": reason or "AI bez komentarza"}

    def review_position(self, pos_info, market_info=None):
        """Ocena otwartej pozycji: hold / close / partial / trail. Zamknięcie zawsze dozwolone."""
        if not self.enabled or not self.available():
            return None
        mi = market_info or {}
        p = pos_info or {}
        prompt = (
            f"OTWARTA POZYCJA: {p.get('symbol')} {str(p.get('side','')).upper()} "
            f"entry={float(p.get('entry', 0) or 0):.6g} cena={float(p.get('price', 0) or 0):.6g} "
            f"PnL={float(p.get('pnl', 0) or 0):+.2f} USDT R={float(p.get('r', 0) or 0):+.2f} "
            f"MFE={float(p.get('mfe_r', 0) or 0):+.2f}R MAE={float(p.get('mae_r', 0) or 0):+.2f}R "
            f"czas={float(p.get('held_min', 0) or 0):.0f}min/{float(p.get('max_min', 0) or 0):.0f}min\n"
            f"rynek: trend_1h={mi.get('trend', '?')} rsi={mi.get('rsi', 0):.1f} "
            f"atr%={mi.get('atr_pct', 0)*100:.2f} zmiana_1h={mi.get('chg1h', 0):+.2f}% "
            f"ostatnie8={mi.get('last8', '-')}\n\n"
            "Zadanie: czy teza pozycji nadal jest ważna? Odpowiedz jednym z: "
            "hold (trzymaj), trail (przesuń SL bliżej ceny), partial (zamknij część), "
            "close (zamknij teraz). Zamknięcie jest zawsze dozwolone, ale nie zamykaj "
            "zdrowej pozycji bez powodu. Nie proponuj zwiększania pozycji.\n"
            'Zwróć TYLKO JSON: {"action":"hold"|"trail"|"partial"|"close",'
            '"reason":"max 120 znaków po polsku"}'
        )
        system = ("Jesteś risk managerem pilnującym otwartych pozycji. "
                  "Masz chronić zysk i ciąć złamane tezy. Odpowiadasz tylko JSON.")
        obj = self.chat_json(prompt, system=system, max_tokens=220)
        if not isinstance(obj, dict):
            return None
        action = str(obj.get("action", "hold")).lower()
        if action not in ("hold", "trail", "partial", "close"):
            action = "hold"
        return {"action": action, "reason": str(obj.get("reason", ""))[:160]}


    # ---------- pamięć rund (werdykt i kompaktacja) ----------
    def summarize_round(self, stats, memory_context=""):
        """Werdykt Gemini: czy w tym przedziale czasu warto było inwestować."""
        from core.ai_memory import ROUND_SCHEMA

        s = stats if isinstance(stats, dict) else {}
        trades = s.get("trades_detail") or []
        trade_lines = []
        for t in trades[:12]:
            if not isinstance(t, dict):
                continue
            trade_lines.append(
                f"- {t.get('symbol', '?')} {str(t.get('side', ''))}, "
                f"PnL={float(t.get('pnl', 0) or 0):+.2f} USDT "
                f"({float(t.get('pct', 0) or 0):+.2f}%), "
                f"czas={float(t.get('duration_sec', 0) or 0):.0f}s, "
                f"powód={str(t.get('reason', ''))[:90]}"
            )
        prompt = (
            f"RUNDĘ ROZEGRANO: {s.get('start', '?')} -> {s.get('end', '?')} "
            f"(czas {float(s.get('duration_sec', 0) or 0)/60:.1f} min).\n"
            f"KAPITAŁ: {float(s.get('capital', 0) or 0):.2f} USDT, "
            f"końcowy equity {float(s.get('final_equity', 0) or 0):.2f}, "
            f"wynik {float(s.get('pnl', 0) or 0):+.2f} USDT "
            f"({float(s.get('pnl_pct', 0) or 0):+.2f}%).\n"
            f"TRANSAKCJE: {int(s.get('trades', 0))}, winrate "
            f"{float(s.get('winrate', 0) or 0):.1f}%, "
            f"otwarte na koniec {int(s.get('open_at_end', 0))}.\n"
            f"USTAWIENIA: {s.get('mode', '?')} | {s.get('direction', '?')} | "
            f"{s.get('leverage', 1)}x | {s.get('symbols', 0)} monet | "
            f"plan {s.get('plan', '?')}.\n"
            f"RYNEK: {str(s.get('world', ''))[:500] or 'brak danych zewnętrznych'}.\n"
            f"SZCZEGÓŁY TRANSAKCJI:\n" + ("\n".join(trade_lines) if trade_lines else "- brak transakcji") + "\n\n"
            f"POPRZEDNIA PAMIĘĆ (wnioski z wcześniejszych rund):\n"
            f"{str(memory_context or '')[:4200] or '- brak wcześniejszych wpisów'}\n\n"
            "Zadanie: oceń, czy w TYM przedziale czasu opłacało się inwestować — "
            "nie tylko patrz na PnL, ale też na kwotę, czas, liczbę transakcji, "
            "winrate, realność TP i to, czy rynek dawał okazje. Skoreluj wnioski "
            "z poprzednią pamięcią: co się potwierdziło, co się zmieniło. "
            "Napisz konkretne zasady, które mają podnieść winrate w kolejnej rundzie. "
            "Nie zmyślaj danych, których nie ma w podsumowaniu.\n"
            f"Zwróć TYLKO JSON: {ROUND_SCHEMA}"
        )
        system = (
            "Jesteś analitykiem tradingu krypto. Podsumowujesz rundę w jeden, "
            "szczegółowy i konkretny wpis do pamięci: kwoty, czasy, liczby, "
            "werdykt i wnioski na przyszłość. Odpowiadasz tylko JSON."
        )
        # werdykt rundy jest ważny: próbujemy go nawet gdy wcześniejszy skan dostał backoff
        prev_timeout = self.cfg.timeout_sec
        prev_backoff = self._fail_until
        self.cfg.timeout_sec = max(prev_timeout, 45)
        obj = None
        try:
            for _attempt in range(2):  # API bywa niestabilny — jedna ponowna próba
                self._fail_until = 0.0
                obj = self.chat_json(prompt, system=system, max_tokens=1300)
                if isinstance(obj, dict):
                    break
        finally:
            self.cfg.timeout_sec = prev_timeout
            self._fail_until = (0.0 if isinstance(obj, dict)
                                else max(self._fail_until, prev_backoff))
        if not isinstance(obj, dict):
            return None
        return {
            "worth_it": bool(obj.get("worth_it", False)),
            "verdict": str(obj.get("verdict") or "NIE WARTO")[:60],
            "score": max(0.0, min(10.0, float(obj.get("score", 5) or 5))),
            "analysis": str(obj.get("analysis", ""))[:700],
            "lessons": [str(x)[:200] for x in (obj.get("lessons") or [])[:4] if str(x).strip()],
            "next_rules": str(obj.get("next_rules", ""))[:400],
            "text": str(obj.get("text", ""))[:1400],
        }

    def compact_memories(self, notes):
        """Sklei kilka szczegółowych wpisów w jeden — bez utraty konkretów."""
        items = [str(n)[:1400] for n in (notes or []) if str(n).strip()][:6]
        if not items:
            return None
        prompt = (
            "Masz kilka szczegółowych wpisów z poprzednich rund tradingu. "
            "Połącz je w JEDEN tak samo szczegółowy wpis do pamięci: zachowaj "
            "kwoty, czasy, liczbę transakcji, winrate, PnL oraz wszystkie wnioski. "
            "Nie skracaj do ogólników typu 'było dobrze' — każda liczba i "
            "każda konkretna zasada ma zostać. Nie wymyślaj nowych danych.\n\n"
            + "\n\n---\n\n".join(items)
            + "\n\nZwróć TYLKO JSON: "
            '{"text":"max 1400 zn. - jedna, szczegółowa notatka",'
            '"verdict":"PODSUMOWANIE","lessons":["max 180 zn."],'
            '"next_rules":"max 300 zn."}'
        )
        system = ("Jesteś pamięcią bota tradingowego. Kompaktujesz notatki "
                  "bez utraty szczegółów. Odpowiadasz tylko JSON.")
        prev_timeout = self.cfg.timeout_sec
        prev_backoff = self._fail_until
        self.cfg.timeout_sec = max(prev_timeout, 45)
        obj = None
        try:
            for _attempt in range(2):
                self._fail_until = 0.0
                obj = self.chat_json(prompt, system=system, max_tokens=1500)
                if isinstance(obj, dict):
                    break
        finally:
            self.cfg.timeout_sec = prev_timeout
            self._fail_until = (0.0 if isinstance(obj, dict)
                                else max(self._fail_until, prev_backoff))
        if not isinstance(obj, dict):
            return None
        return {
            "text": str(obj.get("text", ""))[:1400],
            "verdict": "PODSUMOWANIE",
            "lessons": [str(x)[:200] for x in (obj.get("lessons") or [])[:4]],
            "next_rules": str(obj.get("next_rules", ""))[:400],
        }
