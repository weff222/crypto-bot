"""
Krypto Bot v1.1.0 - aplikacja desktopowa (Tkinter).
- TrendPullback 15m + filtr trendu 1h
- opcjonalny mózg AI (Gemini / OpenAI) z auto-wykrywaniem modelu
- panel portfela na żywo, tabela pozycji, kolorowe logi
- test API i import symboli w tle (GUI się nie zacina)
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

from config import CONFIG
from main import run_bot

APP_VERSION = "1.2.2"
SETTINGS_DIR = os.path.join(os.path.expanduser("~"), ".config", "kryptobot")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")

DEFAULT_SYMBOLS = ",".join([
    "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT",
    "DOGE/USDT:USDT", "LINK/USDT:USDT", "AVAX/USDT:USDT", "SUI/USDT:USDT",
    "ADA/USDT:USDT", "OP/USDT:USDT", "ARB/USDT:USDT", "WIF/USDT:USDT",
    "1000PEPE/USDT:USDT", "1000BONK/USDT:USDT", "BCH/USDT:USDT",
    "DOT/USDT:USDT", "NEAR/USDT:USDT", "INJ/USDT:USDT", "SEI/USDT:USDT",
    "LTC/USDT:USDT",
])

TF_HTF = {"1m": "15m", "5m": "1h", "15m": "1h", "1h": "4h"}


def resource_path(name):
    for base in (getattr(sys, "_MEIPASS", None),
                 os.path.dirname(os.path.abspath(__file__)),
                 os.path.dirname(sys.executable),
                 os.getcwd()):
        if not base:
            continue
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return name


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
        self.root.title(f"Krypto Bot v{APP_VERSION} - AI Trading (paper/testnet)")
        self.root.geometry("1060x760")
        self.root.minsize(920, 680)

        self.log_queue = queue.Queue()
        self.running = False
        self.thread = None
        self.loop = None
        self._task = None
        self.state = {}
        self._last_ui = 0.0
        self.busy = False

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
        style.configure("Big.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("Start.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Treeview", rowheight=22, font=("Consolas", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))

    def _build_ui(self):
        pad = {"padx": 6, "pady": 3}

        # --- nagłówek ---
        head = ttk.Frame(self.root, padding=(10, 8))
        head.pack(fill=tk.X)
        ttk.Label(head, text=f"Krypto Bot v{APP_VERSION}", style="Big.TLabel").pack(side=tk.LEFT)
        ttk.Label(head, text="  TrendPullback 15m + trend 1h + mózg AI",
                  foreground="#555").pack(side=tk.LEFT)
        self.dot = tk.Label(head, text="●", fg="#999", font=("Segoe UI", 14))
        self.dot.pack(side=tk.RIGHT, padx=(0, 4))
        self.status_var = tk.StringVar(value="Zatrzymany")
        ttk.Label(head, textvariable=self.status_var, style="H.TLabel").pack(side=tk.RIGHT)

        # --- ustawienia ---
        cfgbox = ttk.LabelFrame(self.root, text="Ustawienia", padding=8)
        cfgbox.pack(fill=tk.X, padx=10, pady=(0, 4))

        ttk.Label(cfgbox, text="Tryb:").grid(row=0, column=0, sticky=tk.W, **pad)
        self.mode_var = tk.StringVar(value="paper")
        ttk.Combobox(cfgbox, textvariable=self.mode_var, values=["paper", "testnet"],
                     width=9, state="readonly").grid(row=0, column=1, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Kapitał (USDT):").grid(row=0, column=2, sticky=tk.W, **pad)
        self.capital_var = tk.StringVar(value="500")
        ttk.Entry(cfgbox, textvariable=self.capital_var, width=9).grid(row=0, column=3, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Interwał:").grid(row=0, column=4, sticky=tk.W, **pad)
        self.tf_var = tk.StringVar(value="15m")
        ttk.Combobox(cfgbox, textvariable=self.tf_var, values=["auto", "1m", "5m", "15m", "1h"],
                     width=7, state="readonly").grid(row=0, column=5, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Warmup (s):").grid(row=0, column=6, sticky=tk.W, **pad)
        self.warmup_var = tk.StringVar(value="30")
        ttk.Entry(cfgbox, textvariable=self.warmup_var, width=7).grid(row=0, column=7, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Czas (s, 0=bez limitu):").grid(row=0, column=8, sticky=tk.W, **pad)
        self.runtime_var = tk.StringVar(value="0")
        ttk.Entry(cfgbox, textvariable=self.runtime_var, width=7).grid(row=0, column=9, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Pozycjonowanie:").grid(row=1, column=0, sticky=tk.W, **pad)
        self.sizing_var = tk.StringVar(value="risk")
        ttk.Combobox(cfgbox, textvariable=self.sizing_var, values=["risk", "pct", "full"],
                     width=9, state="readonly").grid(row=1, column=1, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="% kapitału:").grid(row=1, column=2, sticky=tk.W, **pad)
        self.pct_var = tk.StringVar(value="20")
        ttk.Entry(cfgbox, textvariable=self.pct_var, width=9).grid(row=1, column=3, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Odświeżanie (s):").grid(row=1, column=4, sticky=tk.W, **pad)
        self.poll_var = tk.StringVar(value="3")
        ttk.Entry(cfgbox, textvariable=self.poll_var, width=7).grid(row=1, column=5, sticky=tk.W, **pad)

        self.llm_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(cfgbox, text="Mózg AI (LLM)", variable=self.llm_enabled_var).grid(
            row=1, column=6, columnspan=2, sticky=tk.W, **pad)

        self.demo_mode_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(cfgbox, text="Tryb demo (5m, więcej trade'ów)",
                        variable=self.demo_mode_var).grid(
            row=1, column=8, columnspan=2, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Klucz API (Gemini/OpenAI):").grid(row=2, column=0, sticky=tk.W, **pad)
        self.apikey_var = tk.StringVar(value=CONFIG.llm.api_key or "")
        self.key_entry = ttk.Entry(cfgbox, textvariable=self.apikey_var, width=52, show="*")
        self.key_entry.grid(row=2, column=1, columnspan=5, sticky=tk.W, **pad)
        self.remember_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(cfgbox, text="Zapamiętaj klucz lokalnie",
                        variable=self.remember_key_var).grid(row=2, column=6, columnspan=2, sticky=tk.W, **pad)

        ttk.Label(cfgbox, text="Symbole (przecinek):").grid(row=3, column=0, sticky=tk.W, **pad)
        self.symbols_var = tk.StringVar(value=DEFAULT_SYMBOLS)
        ttk.Entry(cfgbox, textvariable=self.symbols_var, width=96).grid(
            row=3, column=1, columnspan=9, sticky=tk.W, **pad)

        # --- przyciski ---
        btns = ttk.Frame(self.root)
        btns.pack(fill=tk.X, padx=10, pady=2)
        self.start_btn = ttk.Button(btns, text="▶ START", style="Start.TButton", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=3)
        self.stop_btn = ttk.Button(btns, text="■ STOP", command=self.stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=3)
        ttk.Separator(btns, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)
        self.test_btn = ttk.Button(btns, text="Test API", command=self.test_api)
        self.test_btn.pack(side=tk.LEFT, padx=3)
        self.import_btn = ttk.Button(btns, text="Importuj symbole", command=self.import_symbols)
        self.import_btn.pack(side=tk.LEFT, padx=3)
        self.all_btn = ttk.Button(btns, text="Wszystkie (827)", command=self.load_all_symbols)
        self.all_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(btns, text="Auto-ustawienia", command=self.auto_settings).pack(side=tk.LEFT, padx=3)

        # --- panel live ---
        live = ttk.LabelFrame(self.root, text="Portfel na żywo", padding=6)
        live.pack(fill=tk.X, padx=10, pady=4)

        self.vars = {}
        specs = [
            ("equity", "Equity"), ("cash", "Cash"), ("pnl", "PnL"),
            ("growth", "Wzrost %"), ("winrate", "Winrate"), ("trades", "Trade'y"),
            ("open", "Otwarte"), ("elapsed", "Czas"), ("ai", "AI"),
        ]
        for i, (key, label) in enumerate(specs):
            ttk.Label(live, text=label + ":", foreground="#666").grid(
                row=0, column=i * 2, sticky=tk.W, padx=(4, 1), pady=2)
            v = tk.StringVar(value="--")
            lbl = tk.Label(live, textvariable=v, font=("Segoe UI", 10, "bold"), anchor="w")
            lbl.grid(row=0, column=i * 2 + 1, sticky=tk.W, padx=(0, 10), pady=2)
            self.vars[key] = (v, lbl)

        self.last_signal_var = tk.StringVar(value="Sygnał: --")
        ttk.Label(live, textvariable=self.last_signal_var, foreground="#0b5394").grid(
            row=1, column=0, columnspan=8, sticky=tk.W, padx=4)
        self.ai_comment_var = tk.StringVar(value="")
        ttk.Label(live, textvariable=self.ai_comment_var, foreground="#6a1b9a",
                  wraplength=1000, justify=tk.LEFT).grid(
            row=2, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.cycle_var = tk.StringVar(value="Cykl: --")
        self.last_trade_var = tk.StringVar(value="Ostatni trade: --")
        ttk.Label(live, textvariable=self.last_trade_var, foreground="#1565c0",
                  wraplength=1000, justify=tk.LEFT).grid(
            row=5, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.plan_var = tk.StringVar(value="Plan: --")
        ttk.Label(live, textvariable=self.plan_var, foreground="#6a1b9a",
                  wraplength=1000, justify=tk.LEFT).grid(
            row=6, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.hint_var = tk.StringVar(value="")
        ttk.Label(live, textvariable=self.hint_var, foreground="#888",
                  wraplength=1000, justify=tk.LEFT).grid(
            row=7, column=0, columnspan=16, sticky=tk.W, padx=4)

        self.prices_text = tk.Text(live, height=3, state=tk.DISABLED,
                                   font=("Consolas", 8), bg="#f7f7f7", relief=tk.FLAT)
        self.prices_text.grid(row=3, column=0, columnspan=16, sticky=tk.EW, padx=4, pady=(3, 0))

        # --- pozycje ---
        posbox = ttk.LabelFrame(self.root, text="Otwarte pozycje", padding=4)
        posbox.pack(fill=tk.X, padx=10, pady=2)
        cols = ("symbol", "side", "entry", "sl", "tp", "pnl", "bars", "trail", "strategy")
        self.tree = ttk.Treeview(posbox, columns=cols, show="headings", height=5)
        widths = {"symbol": 150, "side": 60, "entry": 100, "sl": 100, "tp": 100,
                  "pnl": 90, "bars": 60, "trail": 60, "strategy": 110}
        for c in cols:
            self.tree.heading(c, text=c.upper())
            self.tree.column(c, width=widths[c], anchor=tk.CENTER)
        self.tree.pack(fill=tk.X)
        self.tree.tag_configure("long", foreground="#0a7d32")
        self.tree.tag_configure("short", foreground="#c62828")

        # --- log ---
        logbox = ttk.LabelFrame(self.root, text="Log", padding=4)
        logbox.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 8))
        self.log_text = scrolledtext.ScrolledText(
            logbox, height=14, state=tk.DISABLED, font=("Consolas", 9),
            bg="#111318", fg="#d7dae0", insertbackground="#d7dae0")
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.tag_configure("info", foreground="#d7dae0")
        self.log_text.tag_configure("ok", foreground="#6ee787")
        self.log_text.tag_configure("warn", foreground="#ffcc66")
        self.log_text.tag_configure("error", foreground="#ff7b72")
        self.log_text.tag_configure("ai", foreground="#c792ea")
        self.log_text.tag_configure("signal", foreground="#79c0ff")

    # ---------- ustawienia zapisane ----------
    def _load_saved(self):
        s = load_settings()
        if not s:
            return
        self.mode_var.set(s.get("mode", "paper"))
        self.capital_var.set(str(s.get("capital", 500)))
        self.tf_var.set(s.get("timeframe", "15m"))
        self.warmup_var.set(str(s.get("warmup", 30)))
        self.runtime_var.set(str(s.get("runtime", 0)))
        self.sizing_var.set(s.get("sizing", "risk"))
        self.pct_var.set(str(s.get("pct", 20)))
        self.poll_var.set(str(s.get("poll", 3)))
        self.symbols_var.set(s.get("symbols", DEFAULT_SYMBOLS))
        self.llm_enabled_var.set(bool(s.get("ai_enabled", False)))
        self.demo_mode_var.set(bool(s.get("demo_mode", False)))
        self.remember_key_var.set(bool(s.get("remember_key", False)))
        if s.get("remember_key") and s.get("api_key"):
            self.apikey_var.set(s["api_key"])

    def _collect_settings(self):
        return {
            "mode": self.mode_var.get(),
            "capital": self.capital_var.get(),
            "timeframe": self.tf_var.get(),
            "warmup": self.warmup_var.get(),
            "runtime": self.runtime_var.get(),
            "sizing": self.sizing_var.get(),
            "pct": self.pct_var.get(),
            "poll": self.poll_var.get(),
            "symbols": self.symbols_var.get(),
            "ai_enabled": self.llm_enabled_var.get(),
            "demo_mode": self.demo_mode_var.get(),
            "remember_key": self.remember_key_var.get(),
            "api_key": self.apikey_var.get().strip() if self.remember_key_var.get() else "",
        }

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
        # limit historii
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
        self.vars["cash"][0].set(f"{st.get('cash', 0):,.2f}")
        self.vars["pnl"][0].set(f"{pnl:+,.2f} USDT")
        self.vars["pnl"][1].config(fg="#0a7d32" if pnl >= 0 else "#c62828")
        growth = st.get("growth_pct", 0.0)
        self.vars["growth"][0].set(f"{growth:+.2f}%")
        self.vars["growth"][1].config(fg="#0a7d32" if growth >= 0 else "#c62828")
        self.vars["winrate"][0].set(f"{st.get('winrate', 0):.1f}%")
        self.vars["trades"][0].set(str(st.get("trades", 0)))
        self.vars["open"][0].set(f"{len(st.get('open_positions', []))}/{CONFIG.risk.max_open_positions}")
        self.vars["elapsed"][0].set(f"{int(st.get('elapsed', 0))}s")
        ai_status = st.get("ai_status", "--")
        self.vars["ai"][0].set(ai_status[:38])
        self.cycle_var.set(
            f"Cykl #{st.get('cycle', 0)} | symboli: {len(st.get('prices', {}))} | "
            f"sygnałów w cyklu: {st.get('signals', 0)} | AI: {ai_status}")

        if self.running:
            if st.get("warmup"):
                self.status_var.set("Analiza rynku...")
                self.dot.config(fg="#f0a020")
            else:
                self.status_var.set("Działa")
                self.dot.config(fg="#2e9d4f")
        elif not self.busy:
            self.status_var.set("Zatrzymany")
            self.dot.config(fg="#999")

        self.last_signal_var.set("Sygnał: " + (st.get("last_signal") or "--"))
        comment = st.get("ai_comment") or ""
        self.ai_comment_var.set(("AI: " + comment) if comment else "")

        lt = st.get("last_trade")
        if lt:
            sym = lt.get("symbol", "")
            side = (lt.get("side") or "").upper()

            def hhmmss(ts):
                try:
                    return time.strftime("%H:%M:%S", time.localtime(float(ts)))
                except Exception:
                    return "--:--:--"

            status = lt.get("status", "open")
            if status == "closed":
                pct = lt.get("pct") or 0.0
                usd = lt.get("usd") or 0.0
                reason = lt.get("reason") or ""
                txt = (f"Ostatni trade: {sym} {side} | kupno {hhmmss(lt.get('buy_ts'))} "
                       f"po {lt.get('entry',0):.6g} → sprzedaż {hhmmss(lt.get('sell_ts'))} "
                       f"po {lt.get('exit',0):.6g} | {pct:+.2f}% | {usd:+.2f} USDT | "
                       f"powód: {reason}")
            else:
                pct = lt.get("pct")
                usd = lt.get("usd")
                live = ""
                if pct is not None:
                    live = f" | teraz {pct:+.2f}%"
                    if usd is not None:
                        live += f" ({usd:+.2f} USDT)"
                txt = (f"Ostatni trade: {sym} {side} | kupno {hhmmss(lt.get('buy_ts'))} "
                       f"po {lt.get('entry',0):.6g} | sprzedaż przy {lt.get('tp',0):.6g} | "
                       f"SL {lt.get('sl',0):.6g}{live} | OTWARTY")
            self.last_trade_var.set(txt)

        # Plan
        pt = st.get("plan_target", 0)
        pd = st.get("plan_done", 0)
        prm = st.get("plan_remaining_min", 0)
        if pt:
            self.plan_var.set(f"Plan: {pd}/{pt} trade'ów | zostało {prm:.0f} min | "
                              f"{'W TYLE - AI działa agresywniej' if pd < pt * 0.5 and prm < pt * 20 else 'na czasie'}")

        if self.running and not st.get("plan_done"):
            self.hint_var.set("Po analizie bot otwiera trade według planu czasu. "
                              "Widać cenę kupna, planowaną sprzedaż i wynik %.")
        else:
            self.hint_var.set("")

        prices = st.get("prices", {})
        if prices:
            items = [f"{k.split('/')[0]}={v:.6g}" for k, v in prices.items()]
            rows = ["  ".join(items[i:i + 7]) for i in range(0, len(items), 7)]
            self.prices_text.config(state=tk.NORMAL)
            self.prices_text.delete("1.0", tk.END)
            self.prices_text.insert(tk.END, "\n".join(rows))
            self.prices_text.config(state=tk.DISABLED)

        # tabela pozycji
        existing = set(self.tree.get_children())
        for item in list(existing):
            self.tree.delete(item)
        for p in st.get("open_positions", []):
            pnl_p = p.get("pnl", 0)
            self.tree.insert("", tk.END, values=(
                p.get("symbol", ""), p.get("side", "").upper(),
                f"{p.get('entry', 0):.6g}", f"{p.get('sl', 0):.6g}", f"{p.get('tp', 0):.6g}",
                f"{pnl_p:+.2f}", str(p.get("bars", 0)),
                "TAK" if p.get("trail") else "-", p.get("strategy", ""),
            ), tags=(p.get("side", ""),))

    # ---------- start / stop ----------
    def start(self):
        if self.running:
            return
        try:
            capital = float(self.capital_var.get())
            warmup = int(self.warmup_var.get())
            runtime = int(self.runtime_var.get())
            pct = float(self.pct_var.get()) / 100.0
            poll = float(self.poll_var.get())
            if capital <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Błąd", "Nieprawidłowe wartości liczbowe.")
            return
        symbols = [s.strip() for s in self.symbols_var.get().split(",") if s.strip()]
        if not symbols:
            messagebox.showerror("Błąd", "Podaj przynajmniej jeden symbol.")
            return
        if len(symbols) > 60:
            messagebox.showwarning("Uwaga", "Ponad 60 symboli może przekroczyć limity API.\n"
                                             "Zostanie użyte pierwsze 60.")
            symbols = symbols[:60]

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
        cfg.risk.position_sizing = self.sizing_var.get()
        cfg.risk.position_size_pct = pct
        cfg.poll_interval_sec = max(1.0, poll)
        cfg.llm.api_key = self.apikey_var.get().strip()
        cfg.llm.enabled = bool(self.llm_enabled_var.get() or cfg.llm.api_key)
        cfg.demo_mode = bool(self.demo_mode_var.get())
        cfg.exchange.testnet = (cfg.mode == "testnet")

        save_settings(self._collect_settings())

        self.running = True
        self.state = {}
        self.status_var.set("Uruchamianie...")
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self._insert_log(f"--- START v{APP_VERSION} | {cfg.mode} | {tf}/{htf} | "
                         f"{len(symbols)} symboli | AI={'tak' if cfg.llm.enabled else 'nie'} ---")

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

        # auto-test AI w tle, jeśli klucz podany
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
        self.status_var.set("Zatrzymany")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.dot.config(fg="#999")

    # ---------- test API ----------
    def test_api(self):
        key = self.apikey_var.get().strip()
        if not key:
            messagebox.showwarning("Test API", "Wklej klucz API (Gemini lub OpenAI).")
            return
        self.test_btn.config(state=tk.DISABLED)
        self.busy = True
        self.status_var.set("Testuję API...")

        def work():
            import copy
            from core.ai_overlay import AIOverlay
            from core.exchange import ExchangeClient
            cfg = CONFIG
            cfg.llm.api_key = key
            cfg.llm.enabled = True
            ai = AIOverlay(cfg)
            prov, model = ai.detect()
            msg = f"LLM: {ai.status()}\n"
            try:
                ex_cfg = copy.copy(cfg.exchange)
                ex_cfg.testnet = False
                ex = ExchangeClient(ex_cfg)
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(ex.connect())
                t = loop.run_until_complete(ex.fetch_ticker("BTC/USDT:USDT"))
                msg += f"Giełda Bybit: OK, BTC={t.get('last')}"
                loop.run_until_complete(ex.close())
            except Exception as e:
                msg += f"Giełda: BŁĄD - {e}"
            self.root.after(0, lambda: self._test_done(msg))

        threading.Thread(target=work, daemon=True).start()

    def _test_done(self, msg):
        self.test_btn.config(state=tk.NORMAL)
        self.busy = False
        self.status_var.set("Zatrzymany")
        self._insert_log(msg.replace("\n", " | "))
        messagebox.showinfo("Test API", msg)

    # ---------- import symboli ----------
    def import_symbols(self):
        self.import_btn.config(state=tk.DISABLED)
        self.busy = True
        self.status_var.set("Pobieram listę symboli...")

        def work():
            import copy
            from core.exchange import ExchangeClient
            ex_cfg = copy.copy(CONFIG.exchange)
            ex_cfg.testnet = False
            ex = ExchangeClient(ex_cfg)
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(ex.connect())
                syms = loop.run_until_complete(ex.list_usdt_perpetuals(limit=400))
                loop.run_until_complete(ex.close())
            except Exception as e:
                self.root.after(0, lambda: self._import_done(None, str(e)))
                return
            self.root.after(0, lambda: self._import_done(syms, None))

        threading.Thread(target=work, daemon=True).start()

    def _import_done(self, syms, err):
        self.import_btn.config(state=tk.NORMAL)
        self.busy = False
        self.status_var.set("Zatrzymany")
        if err:
            messagebox.showerror("Import", f"Błąd: {err}")
            return
        if not syms:
            messagebox.showwarning("Import", "Brak symboli.")
            return
        self._show_symbol_picker(syms)

    def load_all_symbols(self):
        path = resource_path("symbols_bybit.txt")
        try:
            with open(path, encoding="utf-8") as f:
                syms = [line.strip() for line in f if line.strip()]
        except Exception as e:
            messagebox.showerror("Błąd", f"Nie znaleziono pliku symbols_bybit.txt: {e}")
            return
        self.symbols_var.set(",".join(syms))
        self.status_var.set(f"Załadowano {len(syms)} symboli")
        self._insert_log(f"Załadowano {len(syms)} symboli z pliku.")

    def _show_symbol_picker(self, syms):
        win = tk.Toplevel(self.root)
        win.title("Wybierz symbole")
        win.geometry("420x540")
        win.transient(self.root)
        ttk.Label(win, text=f"Dostępne: {len(syms)}. Zaznacz i zatwierdź.",
                  padding=6).pack(anchor=tk.W)
        frame = ttk.Frame(win)
        frame.pack(fill=tk.BOTH, expand=True, padx=8)
        lb = tk.Listbox(frame, selectmode=tk.MULTIPLE, height=26, font=("Consolas", 9))
        sb = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=lb.yview)
        lb.config(yscrollcommand=sb.set)
        lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        for s in syms:
            lb.insert(tk.END, s)
        popular = {s.strip() for s in DEFAULT_SYMBOLS.split(",")}
        for i, s in enumerate(syms):
            if s in popular:
                lb.selection_set(i)

        def apply():
            sel = [lb.get(i) for i in lb.curselection()]
            if sel:
                self.symbols_var.set(",".join(sel))
                self._insert_log(f"Wybrano {len(sel)} symboli.")
            win.destroy()

        ttk.Button(win, text="Zastosuj", command=apply).pack(pady=8)

    def auto_settings(self):
        self.tf_var.set("15m")
        self.warmup_var.set("30")
        self.runtime_var.set("0")
        self.sizing_var.set("risk")
        self.pct_var.set("20")
        self.poll_var.set("3")
        self.symbols_var.set(DEFAULT_SYMBOLS)
        self._insert_log("Auto-ustawienia: 15m/1h, warmup 30s, risk 0.5%, 14 symboli.")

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
    app = TradingApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
