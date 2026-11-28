"""
Aplikacja desktopowa (Linux) dla bota tradingowego.
Tkinter GUI: sterowanie, logi na żywo, status.
"""
import asyncio
import threading
import queue
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox

from config import CONFIG, BotConfig
from main import run_bot


class TradingApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Krypto Bot - Trading (paper/testnet)")
        self.root.geometry("900x650")
        self.log_queue = queue.Queue()
        self.running = False
        self.thread = None
        self.loop = None
        self.stop_event = None

        self._build_ui()
        self._poll_log_queue()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Tryb:").grid(row=0, column=0, sticky=tk.W)
        self.mode_var = tk.StringVar(value="paper")
        ttk.Combobox(top, textvariable=self.mode_var, values=["paper", "testnet"], width=10).grid(row=0, column=1, padx=4)

        ttk.Label(top, text="Kapitał (USDT):").grid(row=0, column=2, sticky=tk.W)
        self.capital_var = tk.StringVar(value="500")
        ttk.Entry(top, textvariable=self.capital_var, width=8).grid(row=0, column=3, padx=4)

        ttk.Label(top, text="Symbole (przecinek):").grid(row=1, column=0, sticky=tk.W)
        self.symbols_var = tk.StringVar(value="BTC/USDT:USDT,ETH/USDT:USDT,SOL/USDT:USDT,DOGE/USDT:USDT,XRP/USDT:USDT,PEPE/USDT:USDT,SHIB/USDT:USDT,WIF/USDT:USDT,BONK/USDT:USDT,ADA/USDT:USDT,AVAX/USDT:USDT,LINK/USDT:USDT,SUI/USDT:USDT,ARB/USDT:USDT,OP/USDT:USDT")
        ttk.Entry(top, textvariable=self.symbols_var, width=70).grid(row=1, column=1, columnspan=3, padx=4, pady=4)

        ttk.Label(top, text="Warmup (s):").grid(row=2, column=0, sticky=tk.W)
        self.warmup_var = tk.StringVar(value="120")
        ttk.Entry(top, textvariable=self.warmup_var, width=8).grid(row=2, column=1, padx=4, sticky=tk.W)
        ttk.Label(top, text="Czas trwania (s, 0=bez limitu):").grid(row=2, column=2, sticky=tk.W)
        self.runtime_var = tk.StringVar(value="0")
        ttk.Entry(top, textvariable=self.runtime_var, width=8).grid(row=2, column=3, padx=4, sticky=tk.W)

        ttk.Label(top, text="Pozycjonowanie:").grid(row=3, column=0, sticky=tk.W)
        self.sizing_var = tk.StringVar(value="risk")
        ttk.Combobox(top, textvariable=self.sizing_var, values=["risk", "pct", "full"], width=10).grid(row=3, column=1, padx=4, sticky=tk.W)
        ttk.Label(top, text="Pct kapitału (%):").grid(row=3, column=2, sticky=tk.W)
        self.pct_var = tk.StringVar(value="25")
        ttk.Entry(top, textvariable=self.pct_var, width=8).grid(row=3, column=3, padx=4, sticky=tk.W)

        ttk.Label(top, text="Klucz API (Gemini/OpenAI):").grid(row=4, column=0, sticky=tk.W)
        self.apikey_var = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.apikey_var, width=40, show="*").grid(row=4, column=1, columnspan=2, padx=4, sticky=tk.W)
        self.llm_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="AI myśli (LLM)", variable=self.llm_enabled_var).grid(row=4, column=3, padx=4, sticky=tk.W)

        btns = ttk.Frame(top)
        btns.grid(row=5, column=0, columnspan=4, pady=6)
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=4)
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=4)
        self.test_btn = ttk.Button(btns, text="Test API", command=self.test_api)
        self.test_btn.pack(side=tk.LEFT, padx=4)
        self.import_btn = ttk.Button(btns, text="Importuj symbole", command=self.import_symbols)
        self.import_btn.pack(side=tk.LEFT, padx=4)
        self.all_btn = ttk.Button(btns, text="Wszystkie (827)", command=self.load_all_symbols)
        self.all_btn.pack(side=tk.LEFT, padx=4)

        self.status_var = tk.StringVar(value="Zatrzymany")
        ttk.Label(top, textvariable=self.status_var, foreground="blue").grid(row=6, column=0, columnspan=4, sticky=tk.W)

        # log area
        # panel live
        live = ttk.LabelFrame(self.root, text="Portfel na żywo", padding=6)
        live.pack(fill=tk.X, padx=8, pady=4)
        self.live_equity = tk.StringVar(value="Equity: --")
        self.live_cash = tk.StringVar(value="Cash: --")
        self.live_pnl = tk.StringVar(value="PnL: --")
        self.live_trades = tk.StringVar(value="Trade'y: 0")
        self.live_open = tk.StringVar(value="Otwarte: 0")
        self.live_elapsed = tk.StringVar(value="Czas: 0s")
        self.live_signal = tk.StringVar(value="Sygnał: --")
        for i, v in enumerate([self.live_equity, self.live_cash, self.live_pnl, self.live_trades, self.live_open, self.live_elapsed, self.live_signal]):
            ttk.Label(live, textvariable=v).grid(row=i//4, column=i%4, sticky=tk.W, padx=6, pady=2)

        # ceny
        self.prices_var = tk.StringVar(value="Ceny: --")
        ttk.Label(live, textvariable=self.prices_var).grid(row=2, column=0, columnspan=4, sticky=tk.W, padx=6)

        # otwarte pozycje
        self.positions_text = tk.Text(live, height=4, state=tk.DISABLED, font=("Consolas", 8))
        self.positions_text.grid(row=3, column=0, columnspan=4, sticky=tk.EW, padx=6, pady=2)

        self.log_text = scrolledtext.ScrolledText(self.root, height=20, state=tk.DISABLED, font=("Consolas", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    def log(self, msg):
        self.log_queue.put(str(msg))

    def _poll_log_queue(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.config(state=tk.NORMAL)
                self.log_text.insert(tk.END, msg + "\n")
                self.log_text.see(tk.END)
                self.log_text.config(state=tk.DISABLED)
        except queue.Empty:
            pass
        # aktualizuj panel live
        st = getattr(self, "state", None)
        if st:
            self.live_equity.set(f"Equity: {st.get('equity',0):.2f} USDT")
            self.live_cash.set(f"Cash: {st.get('cash',0):.2f}")
            self.live_pnl.set(f"PnL: {st.get('total_pnl',0):+.4f}")
            self.live_trades.set(f"Trade'y: {st.get('trades',0)}")
            self.live_open.set(f"Otwarte: {len(st.get('open_positions',[]))}")
            el = st.get("elapsed", 0)
            self.live_elapsed.set(f"Czas: {int(el)}s")
            prices = st.get("prices", {})
            if prices:
                self.prices_var.set("Ceny: " + "  ".join(f"{k.split('/')[0]}={v:.4f}" for k,v in prices.items()))
            # otwarte pozycje
            ops = st.get("open_positions", [])
            lines = []
            for p in ops:
                lines.append(f"{p['symbol'].split('/')[0]} {p['side']} entry={p['entry']:.4f} pnl={p['pnl']:+.4f}")
            self.positions_text.config(state=tk.NORMAL)
            self.positions_text.delete("1.0", tk.END)
            self.positions_text.insert(tk.END, "\n".join(lines) if lines else "(brak otwartych)")
            self.positions_text.config(state=tk.DISABLED)
        self.root.after(100, self._poll_log_queue)

    def start(self):
        if self.running:
            return
        try:
            capital = float(self.capital_var.get())
            warmup = int(self.warmup_var.get())
            runtime = int(self.runtime_var.get())
            pct = float(self.pct_var.get()) / 100.0
        except ValueError:
            messagebox.showerror("Błąd", "Nieprawidłowe wartości liczbowe")
            return
        symbols = [s.strip() for s in self.symbols_var.get().split(",") if s.strip()]
        if not symbols:
            messagebox.showerror("Błąd", "Podaj przynajmniej jeden symbol")
            return
        mode = self.mode_var.get()

        cfg = CONFIG
        cfg.mode = mode
        cfg.initial_capital = capital
        cfg.symbols = symbols
        cfg.risk.warmup_sec = warmup
        cfg.risk.runtime_sec = runtime
        cfg.risk.position_sizing = self.sizing_var.get()
        cfg.risk.position_size_pct = pct
        cfg.llm.api_key = self.apikey_var.get().strip()
        cfg.llm.enabled = self.llm_enabled_var.get() or bool(cfg.llm.api_key)
        if mode == "testnet":
            cfg.exchange.testnet = True
        else:
            cfg.exchange.testnet = False

        self.running = True
        self.status_var.set(f"Działa ({mode})...")
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self._task = None
        self.state = {}

        def worker():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            try:
                self._task = self.loop.create_task(run_bot(cfg, log_callback=self.log, state=self.state))
                self.loop.run_until_complete(self._task)
            except (Exception, asyncio.CancelledError) as e:
                if not isinstance(e, asyncio.CancelledError):
                    self.log(f"ERROR: {e}")
            finally:
                self.running = False
                try:
                    self.root.after(0, self._on_stopped)
                except Exception:
                    pass

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def stop(self):
        if not self.running:
            return
        self.status_var.set("Zatrzymywanie...")
        # signal stop via setting a flag; run_bot checks KeyboardInterrupt only.
        # We'll cancel the loop
        if self.loop and self._task is not None:
            try:
                self.loop.call_soon_threadsafe(self._task.cancel)
            except Exception:
                pass
        self.running = False

    def _on_stopped(self):
        self.status_var.set("Zatrzymany")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)

    def test_api(self):
        key = self.apikey_var.get().strip()
        if not key:
            messagebox.showwarning("Test API", "Wklej klucz API")
            return
        self.status_var.set("Testuję API...")
        self.root.update()
        # test LLM
        import sys, os
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from config import CONFIG
        from core.ai_overlay import AIOverlay
        cfg = CONFIG
        cfg.llm.api_key = key
        cfg.llm.enabled = True
        ai = AIOverlay(cfg)
        prov, model = ai.detect()
        msg = f"LLM: {ai.status()}\n"
        # test exchange (public, no key needed)
        try:
            import asyncio
            from core.exchange import ExchangeClient
            ex_cfg = CONFIG.exchange
            # use bybit testnet? just public mainnet for ping
            ex_cfg.testnet = False
            ex = ExchangeClient(ex_cfg)
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(ex.connect())
            t = loop.run_until_complete(ex.fetch_ticker("BTC/USDT:USDT"))
            msg += f"Giełda (Bybit): OK, BTC={t.get('last')}"
            loop.run_until_complete(ex.close())
        except Exception as e:
            msg += f"Giełda: BŁĄD - {e}"
        messagebox.showinfo("Test API", msg)
        self.status_var.set("Zatrzymany")

    def import_symbols(self):
        self.status_var.set("Pobieram listę symboli...")
        self.root.update()
        import sys, os, asyncio
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from config import CONFIG
        from core.exchange import ExchangeClient
        ex_cfg = CONFIG.exchange
        ex_cfg.testnet = False
        ex = ExchangeClient(ex_cfg)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(ex.connect())
            syms = loop.run_until_complete(ex.list_usdt_perpetuals(limit=150))
            loop.run_until_complete(ex.close())
        except Exception as e:
            messagebox.showerror("Import", f"Błąd: {e}")
            self.status_var.set("Zatrzymany")
            return
        if not syms:
            messagebox.showwarning("Import", "Brak symboli")
            self.status_var.set("Zatrzymany")
            return
        # pokaż okno wyboru
        self._show_symbol_picker(syms)

    def load_all_symbols(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "symbols_bybit.txt")
        try:
            with open(path) as f:
                syms = [l.strip() for l in f if l.strip()]
        except Exception as e:
            messagebox.showerror("Błąd", f"Nie znaleziono pliku: {e}")
            return
        self.symbols_var.set(",".join(syms))
        self.status_var.set(f"Załadowano {len(syms)} symboli")

    def _show_symbol_picker(self, syms):
        win = tk.Toplevel(self.root)
        win.title("Wybierz symbole")
        win.geometry("400x500")
        lb = tk.Listbox(win, selectmode=tk.MULTIPLE, height=25)
        lb.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        for s in syms:
            lb.insert(tk.END, s)
        # domyślnie zaznacz popularne
        popular = {"BTC/USDT:USDT","ETH/USDT:USDT","SOL/USDT:USDT","DOGE/USDT:USDT","XRP/USDT:USDT","PEPE/USDT:USDT","SHIB/USDT:USDT","WIF/USDT:USDT","BONK/USDT:USDT","ADA/USDT:USDT","AVAX/USDT:USDT","LINK/USDT:USDT","SUI/USDT:USDT","ARB/USDT:USDT","OP/USDT:USDT"}
        for i, s in enumerate(syms):
            if s in popular:
                lb.selection_set(i)
        def apply():
            sel = [lb.get(i) for i in lb.curselection()]
            if sel:
                self.symbols_var.set(",".join(sel))
            win.destroy()
        ttk.Button(win, text="Zastosuj", command=apply).pack(pady=6)


    def _on_close(self):
        self.stop()
        self.root.destroy()

def main():
    root = tk.Tk()
    app = TradingApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
