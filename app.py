"""
Krypto Bot v1.3.0 - prosty interfejs desktopowy (Tkinter).

Co się zmieniło wobec 1.2.x:
- zniknął import 827 symboli i przycisk "Wszystkie",
- jest tylko 20 wyselekcjonowanych monet (15 głównych + 5 memecoinów),
- akcje są tylko kontekstem dla AI (bez handlu),
- wybierasz kierunek (long/short) i dźwignię (1x = bez dźwigni),
- AI dostaje historię monet, sytuację na świecie i ocenę realności zysku,
- interfejs ma jeden prosty schemat: kapitał -> AI (opcjonalnie) -> START.
"""
import asyncio
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (CONFIG, CURATED_SYMBOLS, CURATED_CRYPTO, CURATED_MEMES,
                    CONTEXT_STOCKS)
from main import run_bot

APP_VERSION = "1.3.0"
SETTINGS_VERSION = 3  # zmiana listy monet i nowe pola (kierunek, dźwignia)
SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".config", "kryptobot")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")

DEFAULT_SYMBOLS = ",".join(CURATED_SYMBOLS)
TF_HTF = {"1m": "15m", "5m": "1h", "15m": "1h", "1h": "4h"}
TF_MIN = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}
DIRECTIONS = ["Long + Short", "Tylko Long"]
LEVERAGES = ["1x (bez dźwigni)", "2x", "3x"]


def curated_symbols(raw):
    """Zostaw tylko wyselekcjonowane 20 symboli, w stałej kolejności."""
    wanted = {s.strip() for s in (raw or "").split(",") if s.strip()}
    out = [s for s in CURATED_SYMBOLS if s in wanted]
    return out or list(CURATED_SYMBOLS)


def safe_float(value, default):
    try:
        return float(value)
    except Exception:
        return default


def safe_int(value, default):
    try:
        return int(value)
    except Exception:
        return default


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(data):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        try:
            os.chmod(SETTINGS_DIR, 0o700)
        except Exception:
            pass
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, SETTINGS_FILE)
    except Exception:
        pass


class TradingApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"Krypto Bot v{APP_VERSION} - prosty AI trading")
        self.root.geometry("1080x820")
        self.root.minsize(960, 720)

        self.log_queue = queue.Queue()
        self.running = False
        self.thread = None
        self.loop = None
        self._task = None
        self.state = {}
        self.busy = False

        # zmienne ustawień (część widoczna, część w "Ustawieniach dodatkowych")
        self.mode_var = tk.StringVar(value="paper")
        self.capital_var = tk.StringVar(value="500")
        self.direction_var = tk.StringVar(value=DIRECTIONS[0])
        self.leverage_var = tk.StringVar(value=LEVERAGES[0])
        self.apikey_var = tk.StringVar(value=CONFIG.llm.api_key or "")
        self.remember_key_var = tk.BooleanVar(value=False)
        self.llm_enabled_var = tk.BooleanVar(value=False)
        self.symbols_var = tk.StringVar(value=DEFAULT_SYMBOLS)
        self.stocks_var = tk.BooleanVar(value=True)
        self.world_var = tk.BooleanVar(value=True)
        self.tf_var = tk.StringVar(value="15m")
        self.warmup_var = tk.StringVar(value="30")
        self.runtime_var = tk.StringVar(value="0")
        self.sizing_var = tk.StringVar(value="risk")
        self.pct_var = tk.StringVar(value="20")
        self.poll_var = tk.StringVar(value="3")
        self.max_hold_var = tk.StringVar(value="0")
        self.plan_var = tk.StringVar(value="4")
        self.scan_var = tk.StringVar(value="20")
        self.max_new_var = tk.StringVar(value="3")
        self.max_open_var = tk.StringVar(value="8")
        self.ai_review_var = tk.BooleanVar(value=True)
        self.demo_var = tk.BooleanVar(value=False)

        self._setup_style()
        self._build_ui()
        self._load_saved()
        self._poll()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- wygląd ----------
    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TLabel", font=("Segoe UI", 9))
        style.configure("H.TLabel", font=("Segoe UI", 10, "bold"))
        style.configure("Big.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Guide.TLabel", font=("Segoe UI", 9), foreground="#444444")
        style.configure("Start.TButton", font=("Segoe UI", 11, "bold"))
        style.configure("Treeview", rowheight=23, font=("Consolas", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def _build_ui(self):
        pad = {"padx": 6, "pady": 4}

        # --- nagłówek ---
        head = ttk.Frame(self.root, padding=(10, 7))
        head.pack(fill=tk.X)
        ttk.Label(head, text=f"Krypto Bot v{APP_VERSION}", style="Big.TLabel").pack(side=tk.LEFT)
        ttk.Label(head, text="   AI wybiera przemyślane okazje z 20 monet",
                  foreground="#666").pack(side=tk.LEFT)
        self.dot = tk.Label(head, text="●", fg="#999", font=("Segoe UI", 15))
        self.dot.pack(side=tk.RIGHT, padx=(0, 4))
        self.status_var = tk.StringVar(value="Gotowy do startu")
        ttk.Label(head, textvariable=self.status_var, style="H.TLabel").pack(side=tk.RIGHT)

        # --- prosta instrukcja ---
        guide = ttk.LabelFrame(self.root, text="Jak używać (3 kroki)", padding=7)
        guide.pack(fill=tk.X, padx=10, pady=(0, 4))
        ttk.Label(guide, text="1) Kapitał: wpisz kwotę, np. 100. Bot handluje tylko na paper/testnet.",
                  style="Guide.TLabel").pack(anchor=tk.W)
        ttk.Label(guide, text="2) AI (opcjonalnie): wklej klucz Gemini/OpenAI i zaznacz „Mózg AI”.",
                  style="Guide.TLabel").pack(anchor=tk.W)
        ttk.Label(guide, text="3) Kliknij START. Bot zbiera dane, analizuje świat i pokazuje kupno/sprzedaż w logu.",
                  style="Guide.TLabel").pack(anchor=tk.W)

        # --- ustawienia główne ---
        cfgbox = ttk.LabelFrame(self.root, text="Ustawienia główne", padding=8)
        cfgbox.pack(fill=tk.X, padx=10, pady=3)

        ttk.Label(cfgbox, text="Tryb:").grid(row=0, column=0, sticky=tk.W, **pad)
        ttk.Combobox(cfgbox, textvariable=self.mode_var, values=["paper", "testnet"],
                     width=9, state="readonly").grid(row=0, column=1, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Kapitał (USDT):").grid(row=0, column=2, sticky=tk.W, **pad)
        ttk.Entry(cfgbox, textvariable=self.capital_var, width=10).grid(row=0, column=3, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Kierunek:").grid(row=0, column=4, sticky=tk.W, **pad)
        ttk.Combobox(cfgbox, textvariable=self.direction_var, values=DIRECTIONS,
                     width=15, state="readonly").grid(row=0, column=5, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Dźwignia:").grid(row=0, column=6, sticky=tk.W, **pad)
        ttk.Combobox(cfgbox, textvariable=self.leverage_var, values=LEVERAGES,
                     width=16, state="readonly").grid(row=0, column=7, sticky=tk.W, **pad)

        ttk.Checkbutton(cfgbox, text="Mózg AI (analizuje historię + świat)",
                        variable=self.llm_enabled_var).grid(
            row=1, column=0, columnspan=3, sticky=tk.W, **pad)
        self.key_entry = ttk.Entry(cfgbox, textvariable=self.apikey_var, width=58, show="*")
        self.key_entry.grid(row=1, column=3, columnspan=4, sticky=tk.W, **pad)
        ttk.Button(cfgbox, text="Test AI", command=self.test_api).grid(row=1, column=7, sticky=tk.W, **pad)
        ttk.Checkbutton(cfgbox, text="Zapamiętaj klucz lokalnie",
                        variable=self.remember_key_var).grid(
            row=2, column=0, columnspan=3, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Monety:").grid(row=3, column=0, sticky=tk.W, **pad)
        self.symbols_label_var = tk.StringVar()
        ttk.Label(cfgbox, textvariable=self.symbols_label_var,
                  foreground="#0b5394").grid(row=3, column=1, columnspan=4, sticky=tk.W, **pad)
        ttk.Button(cfgbox, text="Wybierz monety", command=self.choose_symbols).grid(
            row=3, column=5, sticky=tk.W, **pad)
        ttk.Button(cfgbox, text="Ustawienia dodatkowe", command=self.open_advanced).grid(
            row=3, column=6, columnspan=2, sticky=tk.W, **pad)

        ttk.Checkbutton(cfgbox, text="Akcje w analizie AI (AAPL, TSLA, NVDA, MSFT, AMD — tylko podgląd, bez handlu)",
                        variable=self.stocks_var).grid(
            row=4, column=0, columnspan=6, sticky=tk.W, **pad)
        ttk.Checkbutton(cfgbox, text="Dane o świecie (sentymant, kapitalizacja, newsy)",
                        variable=self.world_var).grid(
            row=4, column=6, columnspan=2, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Czas działania (s, 0=bez limitu):").grid(
            row=5, column=0, columnspan=2, sticky=tk.W, **pad)
        ttk.Entry(cfgbox, textvariable=self.runtime_var, width=12).grid(
            row=5, column=2, sticky=tk.W, **pad)
        ttk.Label(cfgbox, text="Warmup (s):").grid(row=5, column=3, sticky=tk.W, **pad)
        ttk.Entry(cfgbox, textvariable=self.warmup_var, width=8).grid(
            row=5, column=4, sticky=tk.W, **pad)
        ttk.Label(cfgbox, text="Maks. czas pozycji (min, 0=AI):").grid(
            row=5, column=5, columnspan=2, sticky=tk.W, **pad)
        ttk.Entry(cfgbox, textvariable=self.max_hold_var, width=8).grid(
            row=5, column=7, sticky=tk.W, **pad)

        # --- przyciski ---
        btns = ttk.Frame(self.root)
        btns.pack(fill=tk.X, padx=10, pady=3)
        self.start_btn = ttk.Button(btns, text="▶ START", style="Start.TButton", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=3, ipadx=10)
        self.stop_btn = ttk.Button(btns, text="■ STOP", command=self.stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(btns, text="Co robi bot?", command=self.show_help).pack(side=tk.LEFT, padx=3)
        ttk.Button(btns, text="Ustawienia domyślne", command=self.reset_defaults).pack(side=tk.LEFT, padx=3)

        # --- portfel live ---
        live = ttk.LabelFrame(self.root, text="Portfel na żywo", padding=7)
        live.pack(fill=tk.X, padx=10, pady=4)
        specs = [
            ("equity", "Kapitał"), ("pnl", "Zysk"), ("growth", "Wzrost"),
            ("open", "Otwarte"), ("plan", "Plan"), ("trades", "Tradesy"),
            ("winrate", "Winrate"), ("ai", "AI"),
        ]
        self.vars = {}
        for i, (key, label) in enumerate(specs):
            ttk.Label(live, text=label + ":", foreground="#666").grid(
                row=0, column=i * 2, sticky=tk.W, padx=(4, 1), pady=2)
            v = tk.StringVar(value="--")
            lbl = tk.Label(live, textvariable=v, font=("Segoe UI", 10, "bold"), anchor="w")
            lbl.grid(row=0, column=i * 2 + 1, sticky=tk.W, padx=(0, 10), pady=2)
            self.vars[key] = (v, lbl)

        self.hint_var = tk.StringVar(value="Wpisz kapitał i kliknij START — bot zrobi resztę.")
        ttk.Label(live, textvariable=self.hint_var, foreground="#0b5394",
                  wraplength=1020, justify=tk.LEFT).grid(
            row=1, column=0, columnspan=16, sticky=tk.W, padx=4, pady=(3, 0))

        self.last_signal_var = tk.StringVar(value="Ostatni sygnał: --")
        ttk.Label(live, textvariable=self.last_signal_var, foreground="#1565c0").grid(
            row=2, column=0, columnspan=8, sticky=tk.W, padx=4)

        self.last_trade_var = tk.StringVar(value="Ostatni trade: --")
        ttk.Label(live, textvariable=self.last_trade_var, foreground="#1565c0",
                  wraplength=1020, justify=tk.LEFT).grid(
            row=3, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.ai_comment_var = tk.StringVar(value="")
        ttk.Label(live, textvariable=self.ai_comment_var, foreground="#6a1b9a",
                  wraplength=1020, justify=tk.LEFT).grid(
            row=4, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.prices_text = tk.Text(live, height=3, state=tk.DISABLED,
                                   font=("Consolas", 8), bg="#f7f7f7", relief=tk.FLAT)
        self.prices_text.grid(row=5, column=0, columnspan=16, sticky=tk.EW, padx=4, pady=(3, 0))

        # --- pozycje ---
        posbox = ttk.LabelFrame(self.root, text="Otwarte pozycje (maks. kilka naraz)", padding=4)
        posbox.pack(fill=tk.X, padx=10, pady=2)
        cols = ("symbol", "side", "entry", "sl", "tp", "pnl", "time", "source")
        self.tree = ttk.Treeview(posbox, columns=cols, show="headings", height=5)
        headings = {
            "symbol": "MONETA", "side": "STRONA", "entry": "KUPNO", "sl": "STOP",
            "tp": "CEL", "pnl": "ZYSK $", "time": "CZAS", "source": "ŹRÓDŁO",
        }
        widths = {"symbol": 160, "side": 80, "entry": 110, "sl": 110, "tp": 110,
                  "pnl": 100, "time": 80, "source": 110}
        for c in cols:
            self.tree.heading(c, text=headings[c])
            self.tree.column(c, width=widths[c], anchor=tk.CENTER)
        self.tree.pack(fill=tk.X)
        self.tree.tag_configure("long", foreground="#0a7d32")
        self.tree.tag_configure("short", foreground="#c62828")

        # --- log ---
        logbox = ttk.LabelFrame(self.root, text="Log (kupno / sprzedaż / myślenie AI)", padding=4)
        logbox.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 8))
        self.log_text = scrolledtext.ScrolledText(
            logbox, height=13, state=tk.DISABLED, font=("Consolas", 9),
            bg="#111318", fg="#d7dae0", insertbackground="#d7dae0")
        self.log_text.pack(fill=tk.BOTH, expand=True)
        for tag, color in (("info", "#d7dae0"), ("ok", "#6ee787"), ("warn", "#ffcc66"),
                           ("error", "#ff7b72"), ("ai", "#c792ea"), ("signal", "#79c0ff")):
            self.log_text.tag_configure(tag, foreground=color)

    # ---------- ustawienia zapisane ----------
    def _load_saved(self):
        s = load_settings()
        if not s:
            self._refresh_symbols_label()
            return
        upgraded = safe_int(s.get("settings_version", 1), 1) < SETTINGS_VERSION
        self.mode_var.set(s.get("mode", "paper"))
        self.capital_var.set(str(s.get("capital", 500)))
        self.direction_var.set(s.get("direction", DIRECTIONS[0])
                               if s.get("direction", DIRECTIONS[0]) in DIRECTIONS else DIRECTIONS[0])
        lev = f"{safe_int(s.get('leverage', 1), 1)}x"
        self.leverage_var.set(lev if lev in LEVERAGES else LEVERAGES[0])
        self.tf_var.set(s.get("timeframe", "15m"))
        self.warmup_var.set(str(s.get("warmup", 30)))
        self.runtime_var.set(str(s.get("runtime", 0)))
        self.sizing_var.set(s.get("sizing", "risk"))
        self.pct_var.set(str(s.get("pct", 20)))
        self.poll_var.set(str(s.get("poll", 3)))
        self.max_hold_var.set(str(s.get("max_hold", 0)))
        self.plan_var.set(str(s.get("plan_per_hour", 4)))
        self.scan_var.set(str(s.get("ai_scan", 20)))
        self.max_new_var.set(str(s.get("max_new", 3)))
        self.max_open_var.set(str(s.get("max_open", 8)))
        saved_symbols = DEFAULT_SYMBOLS if upgraded else s.get("symbols", DEFAULT_SYMBOLS)
        self.symbols_var.set(",".join(curated_symbols(saved_symbols)))
        self.llm_enabled_var.set(bool(s.get("ai_enabled", False)))
        self.demo_var.set(bool(s.get("demo_mode", False)))
        self.ai_review_var.set(bool(s.get("ai_review", True)))
        self.stocks_var.set(bool(s.get("stocks_context", True)))
        self.world_var.set(bool(s.get("world_context", True)))
        self.remember_key_var.set(bool(s.get("remember_key", False)))
        if s.get("remember_key") and s.get("api_key"):
            self.apikey_var.set(s["api_key"])
        self._refresh_symbols_label()

    def _collect_settings(self):
        return {
            "settings_version": SETTINGS_VERSION,
            "mode": self.mode_var.get(),
            "capital": self.capital_var.get(),
            "direction": self.direction_var.get(),
            "leverage": safe_int(self.leverage_var.get().split("x")[0], 1),
            "timeframe": self.tf_var.get(),
            "warmup": self.warmup_var.get(),
            "runtime": self.runtime_var.get(),
            "sizing": self.sizing_var.get(),
            "pct": self.pct_var.get(),
            "poll": self.poll_var.get(),
            "max_hold": self.max_hold_var.get(),
            "plan_per_hour": self.plan_var.get(),
            "ai_scan": self.scan_var.get(),
            "max_new": self.max_new_var.get(),
            "max_open": self.max_open_var.get(),
            "symbols": self.symbols_var.get(),
            "ai_enabled": self.llm_enabled_var.get(),
            "ai_review": self.ai_review_var.get(),
            "stocks_context": self.stocks_var.get(),
            "world_context": self.world_var.get(),
            "demo_mode": self.demo_var.get(),
            "remember_key": self.remember_key_var.get(),
            "api_key": self.apikey_var.get().strip() if self.remember_key_var.get() else "",
        }

    def _refresh_symbols_label(self):
        syms = curated_symbols(self.symbols_var.get())
        memes = [s for s in syms if s in CURATED_MEMES]
        self.symbols_label_var.set(
            f"{len(syms)} monet (w tym {len(memes)} memecoinów): "
            + ", ".join(s.split("/")[0] for s in syms[:8]) + " ...")

    # ---------- log ----------
    def log(self, msg):
        self.log_queue.put(str(msg))

    def _tag_for(self, msg):
        low = msg.lower()
        if "błąd" in low or "error" in low or "krytyczny" in low or "traceback" in low:
            return "error"
        if "uwaga" in low or "kill" in low or "backoff" in low:
            return "warn"
        if msg.startswith("AI") or "ai skan" in low or "ai take" in low or "ai adjust" in low:
            return "ai"
        if "wejście" in low or "sygnał" in low or "close" in low or "paper open" in low:
            return "signal"
        if "koniec" in low or "start" in low or "gotowe" in low or "final" in low:
            return "ok"
        return "info"

    def _insert_log(self, msg):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n", self._tag_for(msg))
        self.log_text.see(tk.END)
        try:
            if int(self.log_text.index("end-1c").split(".")[0]) > 3000:
                self.log_text.delete("1.0", "500.0")
        except Exception:
            pass
        self.log_text.config(state=tk.DISABLED)

    # ---------- pętla UI ----------
    def _poll(self):
        try:
            while True:
                self._insert_log(self.log_queue.get_nowait())
        except queue.Empty:
            pass
        self._update_live()
        self.root.after(120, self._poll)

    def _update_live(self):
        st = self.state
        if not st:
            return
        eq = st.get("equity", 0)
        pnl = st.get("total_pnl", 0)
        self.vars["equity"][0].set(f"{eq:,.2f} USDT")
        self.vars["pnl"][0].set(f"{pnl:+,.2f} USDT")
        self.vars["pnl"][1].config(fg="#0a7d32" if pnl >= 0 else "#c62828")
        growth = st.get("growth_pct", 0.0)
        self.vars["growth"][0].set(f"{growth:+.2f}%")
        self.vars["growth"][1].config(fg="#0a7d32" if growth >= 0 else "#c62828")
        self.vars["trades"][0].set(str(st.get("trades", 0)))
        self.vars["winrate"][0].set(f"{st.get('winrate', 0):.1f}%")
        max_open = st.get("max_open", CONFIG.risk.max_open_positions)
        self.vars["open"][0].set(f"{len(st.get('open_positions', []))}/{max_open}")
        pt, pd, prm = st.get("plan_target", 0), st.get("plan_done", 0), st.get("plan_remaining_min", 0)
        self.vars["plan"][0].set(f"{pd}/{pt}" if pt else "--")
        ai_status = st.get("ai_status", "--")
        self.vars["ai"][0].set(ai_status[:34])

        if self.running:
            if st.get("warmup"):
                self.status_var.set("Analizuję dane (warmup)...")
                self.dot.config(fg="#f0a020")
                self.hint_var.set("Bot zbiera historię monet i dane o świecie. Handel zacznie się po analizie.")
            else:
                self.status_var.set("Działa — szuka okazji")
                self.dot.config(fg="#2e9d4f")
                self.hint_var.set(
                    f"Plan: {pd}/{pt} | zostało {prm:.0f} min. "
                    "Bot otwiera kilka pozycji, jeśli znajdzie przemyślane okazje. "
                    "Szczegóły w logu.")
        elif not self.busy:
            self.status_var.set("Gotowy do startu")
            self.dot.config(fg="#999")
            self.hint_var.set("Wpisz kapitał i kliknij START — bot zrobi resztę.")

        self.last_signal_var.set("Ostatni sygnał: " + (st.get("last_signal") or "--"))
        comment = st.get("ai_comment") or ""
        self.ai_comment_var.set(("Myślenie AI: " + comment) if comment else "")

        lt = st.get("last_trade")
        if lt:
            def hhmmss(ts):
                try:
                    return time.strftime("%H:%M:%S", time.localtime(float(ts)))
                except Exception:
                    return "--:--:--"

            sym = lt.get("symbol", "")
            side = (lt.get("side") or "").upper()
            if lt.get("status") == "closed":
                pct, usd = lt.get("pct") or 0.0, lt.get("usd") or 0.0
                self.last_trade_var.set(
                    f"Ostatni trade: {sym} {side} | kupno {hhmmss(lt.get('buy_ts'))} "
                    f"po {lt.get('entry', 0):.6g} → sprzedaż {hhmmss(lt.get('sell_ts'))} "
                    f"po {lt.get('exit', 0):.6g} | {pct:+.2f}% | {usd:+.2f} USDT | "
                    f"powód: {lt.get('reason', '')}")
            else:
                pct, usd = lt.get("pct"), lt.get("usd")
                live = ""
                if pct is not None:
                    live = f" | teraz {pct:+.2f}%"
                    if usd is not None:
                        live += f" ({usd:+.2f} USDT)"
                self.last_trade_var.set(
                    f"Ostatni trade: {sym} {side} | kupno {hhmmss(lt.get('buy_ts'))} "
                    f"po {lt.get('entry', 0):.6g} | cel {lt.get('tp', 0):.6g} | "
                    f"stop {lt.get('sl', 0):.6g}{live} | OTWARTY")

        prices = st.get("prices", {})
        if prices:
            items = [f"{k.split('/')[0]}={v:.6g}" for k, v in prices.items()]
            rows = ["  ".join(items[i:i + 7]) for i in range(0, len(items), 7)]
            self.prices_text.config(state=tk.NORMAL)
            self.prices_text.delete("1.0", tk.END)
            self.prices_text.insert(tk.END, "\n".join(rows))
            self.prices_text.config(state=tk.DISABLED)

        existing = set(self.tree.get_children())
        for item in existing:
            self.tree.delete(item)
        for p in st.get("open_positions", []):
            age = st.get("elapsed", 0)
            opened = p.get("opened_at") or 0
            secs = max(0, (time.time() - opened)) if opened else age
            self.tree.insert("", tk.END, values=(
                p.get("symbol", ""), p.get("side", "").upper(),
                f"{p.get('entry', 0):.6g}", f"{p.get('sl', 0):.6g}",
                f"{p.get('tp', 0):.6g}", f"{p.get('pnl', 0):+.2f}",
                f"{int(secs)}s", p.get("strategy", ""),
            ), tags=(p.get("side", ""),))

    # ---------- start / stop ----------
    def start(self):
        if self.running:
            return
        capital = safe_float(self.capital_var.get(), 0)
        warmup = safe_int(self.warmup_var.get(), 30)
        runtime = safe_int(self.runtime_var.get(), 0)
        pct = safe_float(self.pct_var.get(), 20) / 100.0
        poll = safe_float(self.poll_var.get(), 3)
        max_hold = safe_int(self.max_hold_var.get(), 60)
        plan_per_hour = safe_int(self.plan_var.get(), 4)
        ai_scan = safe_int(self.scan_var.get(), 20)
        max_new = safe_int(self.max_new_var.get(), 3)
        max_open = safe_int(self.max_open_var.get(), 8)
        if capital <= 0:
            messagebox.showerror("Błąd", "Kapitał musi być większy od 0.")
            return

        symbols = curated_symbols(self.symbols_var.get())
        self.symbols_var.set(",".join(symbols))
        self._refresh_symbols_label()

        tf = self.tf_var.get()
        if tf == "auto":
            tf = "15m"
        htf = TF_HTF.get(tf, "1h")

        cfg = CONFIG
        cfg.mode = self.mode_var.get()
        cfg.initial_capital = capital
        cfg.symbols = symbols
        cfg.strategy.timeframe = tf
        cfg.strategy.htf_timeframe = htf
        cfg.risk.warmup_sec = max(0, warmup)
        cfg.risk.runtime_sec = max(0, runtime)
        cfg.risk.max_hold_min = max(0, min(240, max_hold))
        tf_min = TF_MIN.get(tf, 15)
        cfg.strategy.max_hold_bars = (max(1, int(max_hold / tf_min))
                                      if max_hold > 0 else 64)
        cfg.plan_trades_per_hour = max(1, min(60, plan_per_hour))
        cfg.ai_scan_interval_sec = max(5, min(300, ai_scan))
        cfg.max_new_positions_per_cycle = max(1, min(8, max_new))
        cfg.risk.max_open_positions = max(1, min(20, max_open))
        cfg.risk.position_sizing = self.sizing_var.get()
        cfg.risk.position_size_pct = pct
        cfg.risk.allow_short = self.direction_var.get() == DIRECTIONS[0]
        cfg.exchange.leverage = safe_int(self.leverage_var.get().split("x")[0], 1)
        cfg.exchange.testnet = (cfg.mode == "testnet")
        cfg.poll_interval_sec = max(1.0, poll)
        cfg.llm.api_key = self.apikey_var.get().strip()
        cfg.llm.enabled = bool(self.llm_enabled_var.get() or cfg.llm.api_key)
        cfg.ai_review_signals = bool(self.ai_review_var.get())
        cfg.context_stocks = list(CONTEXT_STOCKS) if self.stocks_var.get() else []
        cfg.use_world_context = bool(self.world_var.get())
        cfg.demo_mode = bool(self.demo_var.get())

        save_settings(self._collect_settings())

        self.running = True
        self.state = {}
        self.status_var.set("Uruchamianie...")
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        direction = "long/short" if cfg.risk.allow_short else "tylko long"
        self._insert_log(
            f"--- START v{APP_VERSION} | {cfg.mode} | {len(symbols)} monet | "
            f"{direction} {cfg.exchange.leverage}x | AI={'tak' if cfg.llm.enabled else 'nie'} ---")

        def worker():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            try:
                self._task = self.loop.create_task(
                    run_bot(cfg, log_callback=self.log, state=self.state))
                self.loop.run_until_complete(self._task)
            except asyncio.CancelledError:
                pass
            except Exception as e:
                self.log(f"ERROR: {e}")
            finally:
                try:
                    self.loop.close()
                except Exception:
                    pass
                self.running = False
                try:
                    self.root.after(0, self._on_stopped)
                except Exception:
                    pass

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()
        if cfg.llm.enabled:
            self.root.after(600, lambda: self._auto_detect_ai(cfg.llm.api_key))

    def _auto_detect_ai(self, key):
        def work():
            try:
                from core.ai_overlay import AIOverlay
                cfg = CONFIG
                cfg.llm.api_key = key
                cfg.llm.enabled = True
                ai = AIOverlay(cfg)
                ai.detect()
                st = ai.status()
                self.root.after(0, lambda: self._ai_detected(st))
            except Exception as e:
                self.root.after(0, lambda: self._ai_detected(f"błąd: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def _ai_detected(self, status):
        self._insert_log(f"AI: {status}")
        if self.state:
            self.state["ai_status"] = status

    def stop(self):
        if not self.running:
            return
        self.status_var.set("Zatrzymywanie...")
        self.stop_btn.config(state=tk.DISABLED)
        if self.state is not None:
            self.state["stop"] = True

    def _on_stopped(self):
        self.status_var.set("Gotowy do startu")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.dot.config(fg="#999")

    # ---------- wybór monet (tylko 20) ----------
    def choose_symbols(self):
        win = tk.Toplevel(self.root)
        win.title("Wybierz monety (tylko lista 20)")
        win.geometry("470x560")
        win.transient(self.root)
        ttk.Label(win, text="Zaznacz monety. Domyślnie zaznaczone są wszystkie 20.",
                  padding=6).pack(anchor=tk.W)
        frame = ttk.Frame(win)
        frame.pack(fill=tk.BOTH, expand=True, padx=8)
        lb = tk.Listbox(frame, selectmode=tk.MULTIPLE, height=24, font=("Consolas", 9))
        sb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=lb.yview)
        lb.config(yscrollcommand=sb.set)
        lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        for s in CURATED_SYMBOLS:
            lb.insert(tk.END, s)
        current = set(curated_symbols(self.symbols_var.get()))
        for i, s in enumerate(CURATED_SYMBOLS):
            if s in current:
                lb.selection_set(i)

        def select_subset(items):
            lb.selection_clear(0, tk.END)
            wanted = set(items)
            for i, s in enumerate(CURATED_SYMBOLS):
                if s in wanted:
                    lb.selection_set(i)

        bar = ttk.Frame(win)
        bar.pack(fill=tk.X, padx=8, pady=4)
        ttk.Button(bar, text="Wszystkie 20", command=lambda: select_subset(CURATED_SYMBOLS)).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="15 głównych", command=lambda: select_subset(CURATED_CRYPTO)).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="5 memecoinów", command=lambda: select_subset(CURATED_MEMES)).pack(side=tk.LEFT, padx=2)

        def apply():
            sel = [lb.get(i) for i in lb.curselection()]
            if not sel:
                messagebox.showwarning("Monety", "Zaznacz przynajmniej jedną monetę.", parent=win)
                return
            self.symbols_var.set(",".join(s for s in CURATED_SYMBOLS if s in sel))
            self._refresh_symbols_label()
            win.destroy()

        ttk.Button(win, text="Zastosuj", command=apply).pack(pady=8)

    def open_advanced(self):
        win = tk.Toplevel(self.root)
        win.title("Ustawienia dodatkowe (opcjonalne)")
        win.geometry("470x560")
        win.transient(self.root)
        ttk.Label(win, text="Zostaw domyślne, jeśli nie wiesz, co to robi.",
                  padding=8, foreground="#666").pack(anchor=tk.W)

        f = ttk.Frame(win, padding=8)
        f.pack(fill=tk.X)
        rows = [
            ("Interwał", ttk.Combobox(f, textvariable=self.tf_var,
                                     values=["auto", "1m", "5m", "15m", "1h"],
                                     width=16, state="readonly")),
            ("Warmup (s)", ttk.Entry(f, textvariable=self.warmup_var, width=16)),
            ("Czas działania (s, 0=bez limitu)", ttk.Entry(f, textvariable=self.runtime_var, width=16)),
            ("Wielkość pozycji", ttk.Combobox(f, textvariable=self.sizing_var,
                                             values=["risk", "pct", "full"],
                                             width=16, state="readonly")),
            ("% kapitału (dla pct)", ttk.Entry(f, textvariable=self.pct_var, width=16)),
            ("Odświeżanie (s)", ttk.Entry(f, textvariable=self.poll_var, width=16)),
            ("Trade'y na godzinę (cel)", ttk.Entry(f, textvariable=self.plan_var, width=16)),
            ("Skan AI co (s)", ttk.Entry(f, textvariable=self.scan_var, width=16)),
            ("Max nowych na cykl", ttk.Entry(f, textvariable=self.max_new_var, width=16)),
            ("Max otwartych pozycji", ttk.Entry(f, textvariable=self.max_open_var, width=16)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky=tk.W, pady=4)
            widget.grid(row=i, column=1, sticky=tk.W, pady=4)
        ttk.Checkbutton(win, text="AI ocenia też sygnały z reguł",
                        variable=self.ai_review_var).pack(anchor=tk.W, padx=10)
        ttk.Checkbutton(win, text="Tryb demo (5m, więcej trade'ów, mniej dokładny)",
                        variable=self.demo_var).pack(anchor=tk.W, padx=10)
        ttk.Button(win, text="Zamknij", command=win.destroy).pack(pady=12)

    def reset_defaults(self):
        self.mode_var.set("paper")
        self.capital_var.set("500")
        self.direction_var.set(DIRECTIONS[0])
        self.leverage_var.set(LEVERAGES[0])
        self.llm_enabled_var.set(False)
        self.symbols_var.set(DEFAULT_SYMBOLS)
        self.stocks_var.set(True)
        self.world_var.set(True)
        self.tf_var.set("15m")
        self.warmup_var.set("30")
        self.runtime_var.set("0")
        self.sizing_var.set("risk")
        self.pct_var.set("20")
        self.poll_var.set("3")
        self.max_hold_var.set("0")
        self.plan_var.set("4")
        self.scan_var.set("20")
        self.max_new_var.set("3")
        self.max_open_var.set("8")
        self.ai_review_var.set(True)
        self.demo_var.set(False)
        self._refresh_symbols_label()
        self._insert_log("Przywrócono ustawienia domyślne: 20 monet, long+short, 1x (bez dźwigni).")

    def show_help(self):
        messagebox.showinfo(
            "Jak działa bot",
            "1. Bot handluje tylko na paper/testnet — nie używa prawdziwych pieniędzy.\n"
            "2. Domyślnie ma 20 monet (15 głównych + 5 memecoinów) i otwiera kilka pozycji.\n"
            "3. Long = zarabia na wzrostach, Short = na spadkach. "
            "Dźwignia 1x oznacza handel bez dźwigni.\n"
            "4. Z AI bot analizuje historię monet, świat (akcje, sentymant, newsy) "
            "i odrzuca tradesy, których nie da się zarobić w dostępnym czasie.\n"
            "5. Akcje (AAPL, TSLA, NVDA, MSFT, AMD) są tylko kontekstem — nie handlujemy nimi.\n"
            "6. Czas masz pod kontrolą: w oknie głównym ustawiasz czas działania, warmup i "
            "maks. czas pozycji. AI wybiera długość pozycji tylko w tych granicach.")

    # ---------- test AI ----------
    def test_api(self):
        key = self.apikey_var.get().strip()
        if not key:
            messagebox.showwarning("Test AI", "Wklej klucz API (Gemini lub OpenAI).")
            return
        self.busy = True
        self.status_var.set("Testuję AI...")

        def work():
            from core.ai_overlay import AIOverlay
            cfg = CONFIG
            cfg.llm.api_key = key
            cfg.llm.enabled = True
            ai = AIOverlay(cfg)
            ai.detect()
            msg = f"AI: {ai.status()}"
            self.root.after(0, lambda: self._test_done(msg))

        threading.Thread(target=work, daemon=True).start()

    def _test_done(self, msg):
        self.busy = False
        self.status_var.set("Gotowy do startu")
        self._insert_log(msg)
        messagebox.showinfo("Test AI", msg)

    # ---------- zamknięcie ----------
    def _on_close(self):
        if self.running:
            if not messagebox.askyesno("Zamknij", "Bot działa. Zatrzymać i zamknąć?"):
                return
            self.state["stop"] = True
            if self.thread:
                self.thread.join(timeout=4)
        self.root.destroy()


def main():
    root = tk.Tk()
    TradingApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
