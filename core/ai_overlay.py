"""
Warstwa "myśląca" bota: używa LLM (Gemini/OpenAI) do oceny sygnałów.
Automatycznie wykrywa dostępny model. Fallback: reguły (bez LLM) jeśli brak klucza/błąd.
"""
import json
import logging
import time
import urllib.request
import urllib.error

log = logging.getLogger("ai_overlay")


class AIOverlay:
    def __init__(self, cfg):
        self.cfg = cfg.llm
        self.provider = None
        self.model = None
        self._detected = False

    @property
    def enabled(self):
        return self.cfg.enabled and bool(self.cfg.api_key)

    def detect(self):
        """Wykryj providera i model. Zwraca (provider, model) lub (None, None)."""
        if self._detected:
            return self.provider, self.model
        key = self.cfg.api_key
        if not key:
            return None, None
        # hint z configu
        prov = self.cfg.provider.lower()
        if prov == "auto":
            if key.startswith("AIza"):
                prov = "gemini"
            elif key.startswith("sk-"):
                prov = "openai"
            else:
                # spróbuj gemini potem openai
                prov = "gemini"
        self.provider = prov

        if prov == "gemini":
            model = self._detect_gemini(key)
        else:
            model = self._detect_openai(key)

        if model:
            self.model = model
            self._detected = True
            log.info("Wykryto LLM: %s / %s", self.provider, self.model)
        else:
            self.provider = None
            self.model = None
        return self.provider, self.model

    def _detect_gemini(self, key):
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                data = json.loads(r.read())
        except Exception as e:
            log.warning("Gemini list models failed: %s", e)
            # fallback: spróbuj openai
            self.provider = "openai"
            return self._detect_openai(key)
        models = data.get("models", [])
        # wybierz modele obsługujące generateContent, preferuj najnowsze flash/pro
        candidates = []
        for m in models:
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            name = m.get("name", "").replace("models/", "")
            if not name:
                continue
            candidates.append(name)
        if not candidates:
            return None
        # preferuj: gemini-2.x-flash > gemini-1.5-pro > reszta, alfabetycznie malejąco
        def score(n):
            s = 0
            if "flash" in n:
                s += 10
            if "pro" in n:
                s += 5
            # wersja
            for v in ["2.5", "2.0", "1.5", "1.0"]:
                if v in n:
                    s += float(v) * 100
                    break
            return s
        candidates.sort(key=score, reverse=True)
        return candidates[0]

    def _detect_openai(self, key):
        url = "https://api.openai.com/v1/models"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read())
        except Exception as e:
            log.warning("OpenAI list models failed: %s", e)
            return None
        models = [m.get("id", "") for m in data.get("data", [])]
        # preferuj gpt-4o-mini / gpt-4o / gpt-4-turbo
        chat = [m for m in models if m.startswith("gpt-") or m.startswith("o")]
        if not chat:
            return None
        def score(n):
            s = 0
            if "4o" in n:
                s += 20
            if "mini" in n:
                s += 5
            if "turbo" in n:
                s += 3
            return s
        chat.sort(key=score, reverse=True)
        return chat[0]

    def review_signal(self, signal, symbol, price, context):
        """Zwraca dict: {action: 'take'|'skip'|'adjust', size_mult: float, reason: str}."""
        if not self.enabled:
            return {"action": "take", "size_mult": 1.0, "reason": "LLM wyłączony"}
        prov, model = self.detect()
        if not prov or not model:
            return {"action": "take", "size_mult": 1.0, "reason": "brak modelu LLM"}
        prompt = self._build_prompt(signal, symbol, price, context)
        try:
            raw = self._call(prov, model, prompt)
        except Exception as e:
            log.warning("LLM call failed: %s", e)
            return {"action": "take", "size_mult": 1.0, "reason": f"błąd LLM: {e}"}
        return self._parse(raw)

    def _build_prompt(self, signal, symbol, price, context):
        return (
            "Jesteś asystentem tradingowym. Oceń sygnał i zwróć TYLKO JSON: "
            '{"action":"take"|"skip"|"adjust","size_mult":0.0-2.0,"reason":"krótko"}.\n'
            f"Symbol: {symbol}\n"
            f"Strona: {signal.side}\n"
            f"Cena: {price}\n"
            f"SL: {signal.stop_loss}  TP: {signal.take_profit}\n"
            f"Pewność sygnału: {signal.confidence}\n"
            f"Powód sygnału: {signal.reason}\n"
            f"Kontekst: {context}\n"
            "Zasady: domyślnie TAKE. skip TYLKO jeśli ewidentne niebezpieczeństwo (np. ekstremalna zmienność, brak płynności). " \
            "adjust jeśli zmniejszyć rozmiar. Preferuj działanie nad bezczynnością. "
            "Odpowiedz tylko JSON."
        )

    def _call(self, prov, model, prompt):
        if prov == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.cfg.api_key}"
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": self.cfg.temperature, "maxOutputTokens": self.cfg.max_tokens},
            }
            data = json.dumps(body).encode()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.cfg.timeout_sec) as r:
                resp = json.loads(r.read())
            # extract text
            cands = resp.get("candidates", [])
            if cands:
                parts = cands[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "")
            return ""
        else:
            url = "https://api.openai.com/v1/chat/completions"
            body = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": self.cfg.temperature,
                "max_tokens": self.cfg.max_tokens,
            }
            data = json.dumps(body).encode()
            req = urllib.request.Request(url, data=data, headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.api_key}",
            })
            with urllib.request.urlopen(req, timeout=self.cfg.timeout_sec) as r:
                resp = json.loads(r.read())
            choices = resp.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "")
            return ""

    def _parse(self, raw):
        raw = (raw or "").strip()
        # znajdź JSON w odpowiedzi
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(raw[start:end + 1])
                action = obj.get("action", "take")
                if action not in ("take", "skip", "adjust"):
                    action = "take"
                mult = float(obj.get("size_mult", 1.0))
                mult = max(0.0, min(2.0, mult))
                reason = str(obj.get("reason", ""))[:200]
                return {"action": action, "size_mult": mult, "reason": reason}
            except Exception:
                pass
        # fallback: heurystyka
        low = raw.lower()
        if "skip" in low:
            return {"action": "skip", "size_mult": 0.0, "reason": raw[:200]}
        return {"action": "take", "size_mult": 1.0, "reason": raw[:200]}

    def status(self):
        prov, model = self.detect() if self.cfg.api_key else (None, None)
        if not self.cfg.enabled:
            return "LLM wyłączony"
        if not self.cfg.api_key:
            return "brak klucza API"
        if not prov or not model:
            return "nie wykryto modelu"
        return f"{prov} / {model}"
