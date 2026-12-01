"""
Główna pętla bota. Multi-symbol, strategia TrendPullback + opcjonalny mózg AI.
Tryby: paper (domyślnie) / testnet. Live zablokowany.

Zasady v1.4:
- sygnały liczone tylko na ZAMKNIĘTYCH świecach,
- limit trade'ów/godz. jest sufitem, nie celem (brak wymuszania),
- każda pozycja ma breakeven, partial TP, trailing i cut po złamaniu tezy,
- koszty (taker + poślizg + spread) wchodzą do decyzji,
- AI podaje własne sl_pct/tp_pct/hold_min, a kod je waliduje.
"""
import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONFIG, BotConfig, CURATED_SYMBOLS
from core.exchange import ExchangeClient
from core.market_data import MarketData, closed_candles
from core.market_context import WorldContextCache, base_asset
from core.portfolio import Portfolio
from core.risk import RiskManager
from core.execution import Executor
from core.ai_overlay import AIOverlay
from core.ai_trader import AITrader
from core.ai_memory import AIMemory
from strategies.trend_pullback import TrendPullback
from indicators import compute_all, trend_from_htf
from reporting import compute_metrics, format_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("main")


def _tf_minutes(tf: str) -> int:
    try:
        n = int(tf[:-1])
        return n * {"m": 1, "h": 60, "d": 1440}.get(tf[-1], 1)
    except Exception:
        return 15


async def run_bot(cfg: BotConfig, log_callback=None, state=None):
    def L(msg):
        log.info(msg)
        if log_callback:
            try:
                log_callback(msg)
            except Exception:
                pass

    err_ts = {}

    def log_err(key, msg):
        now = time.time()
        if now - err_ts.get(key, 0) >= 60:
            err_ts[key] = now
            L(f"UWAGA {msg}")

    cfg.validate()
    # tryb demo: 5m, luźniejsze progi, więcej trade'ów (mniej dokładne)
    if getattr(cfg, "demo_mode", False):
        cfg.strategy.timeframe = "5m"
        cfg.strategy.htf_timeframe = "1h"
        cfg.strategy.rsi_pullback_long = 48.0
        cfg.strategy.rsi_pullback_short = 52.0
        cfg.strategy.volume_spike_mult = 0.6
        cfg.strategy.near_ema_atr = 0.8
        cfg.strategy.min_atr_pct = 0.0005
        cfg.strategy.tp_atr_mult = 3.0
        cfg.strategy.sl_atr_mult = 1.0
        cfg.strategy.trail_activate_atr = 1.0
        cfg.strategy.trail_dist_atr = 0.8
        cfg.strategy.max_hold_bars = 24
        L("TRYB DEMO: 5m, luźniejsze progi.")
    # Bot działa tylko na wyselekcjonowanej liście (max 20). Koniec z importem 827 symboli.
    cfg.symbols = [s for s in (cfg.symbols or []) if s in CURATED_SYMBOLS][:20]
    if not cfg.symbols:
        cfg.symbols = list(CURATED_SYMBOLS[:20])
    if not getattr(cfg, "context_stocks", None):
        cfg.context_stocks = []
    state = state if state is not None else {}
    state.update({
        "running": True, "stop": False, "mode": cfg.mode,
        "equity": cfg.initial_capital, "cash": cfg.initial_capital,
        "total_pnl": 0.0, "trades": 0, "wins": 0, "winrate": 0.0,
        "open_positions": [], "prices": {}, "warmup": cfg.risk.warmup_sec > 0,
        "elapsed": 0.0, "cycle": 0, "signals": 0,
        "ai_status": "LLM wyłączony", "ai_comment": "", "last_signal": "",
        "last_trade": None, "growth_pct": 0.0,
        "plan_target": 0, "plan_done": 0, "plan_remaining_min": 0,
        "expectancy": 0.0, "avg_r": 0.0, "fees": 0.0,
        "ai_memory_count": 0, "ai_memory_last": None,
        "start_ts": time.time(),
    })

    direction = "LONG + SHORT" if cfg.risk.allow_short else "TYLKO LONG"
    L(f"Start bota | tryb={cfg.mode} | kapitał={cfg.initial_capital} USDT | "
      f"symboli={len(cfg.symbols)} | TF={cfg.strategy.timeframe} / trend {cfg.strategy.htf_timeframe}")
    L(f"Handel: {direction} | dźwignia {cfg.exchange.leverage}x "
      f"({'bez dźwigni' if cfg.exchange.leverage <= 1 else 'z dźwignią'}) | "
      f"max {cfg.risk.max_open_positions} pozycji")
    L(f"Strategia: TrendPullback (TP {cfg.strategy.tp_atr_mult}xATR, SL {cfg.strategy.sl_atr_mult}xATR, "
      f"trailing po {cfg.strategy.trail_start_r if hasattr(cfg.strategy, 'trail_start_r') else cfg.risk.trail_start_r}R)")
    L(f"Zarządzanie pozycją: breakeven po {cfg.risk.breakeven_r}R, partial {int(cfg.risk.partial_pct*100)}% "
      f"po {cfg.risk.partial_tp_r}R, cut po oddaniu {int(cfg.risk.giveback_of_mfe*100)}% MFE")

    portfolio = Portfolio(cfg.initial_capital, fee_rate=cfg.taker_fee,
                          leverage=cfg.exchange.leverage)
    risk = RiskManager(cfg, portfolio)
    ai = AIOverlay(cfg)
    ai_trader = AITrader(cfg, ai)
    memory = AIMemory()
    use_memory = bool(getattr(cfg, "use_ai_memory", True))
    memory_context = memory.context_text() if (ai.enabled and use_memory) else ""
    if memory_context:
        L(f"Pamięć AI: {memory.summary()['count']} wpisów z poprzednich rund — "
          "AI zaczyna analizę od tych wniosków.")
    world_ctx = WorldContextCache(ttl_sec=300)
    exchange = ExchangeClient(cfg.exchange)
    world = {}
    start_ts = time.time()
    plan_target = 0
    opened_n = 0
    write_memory = None
    try:
        await exchange.connect()
    except Exception as e:
        L(f"BŁĄD połączenia z giełdą: {e}")
        state["running"] = False
        return

    if cfg.mode != "paper" and cfg.exchange.leverage > 1:
        for sym in cfg.symbols:
            await exchange.set_leverage(cfg.exchange.leverage, sym)

    # Kontekst świata dla AI: sentymant, CoinGecko, akcje i nagłówki (tylko do analizy).
    # Pobieramy go RÓWNOLEGLE z danymi rynkowymi, żeby nie opóźniać startu analizy.
    world_task = None
    if getattr(cfg, "use_world_context", True):
        world_task = asyncio.create_task(asyncio.to_thread(
            world_ctx.get, cfg.symbols, cfg.context_stocks, True))

    # źródło danych: darmowe publiczne API (Binance) bez klucza, żeby nie uderzać w limity Bybit
    data_exchange = None
    if getattr(cfg, "data_source", "binance") == "binance":
        try:
            from core.exchange import ExchangeClient as _EC
            from config import ExchangeConfig
            dc = ExchangeConfig(name="binance", market_type="future", testnet=False)
            data_exchange = _EC(dc)
            await data_exchange.connect()
            L("Dane rynkowe: Binance public (bez klucza API, wyższe limity).")
        except Exception as e:
            L(f"Binance data source niedostępny ({e}) -> używam Bybit.")
            data_exchange = None

    markets = {s: MarketData(exchange, s, cfg.strategy.timeframe, cfg.candle_limit,
                             data_exchange=data_exchange) for s in cfg.symbols}
    strategies = {s: [TrendPullback(cfg.strategy)] for s in cfg.symbols}
    executor = Executor(cfg, exchange, portfolio, risk=risk, paper=(cfg.mode == "paper"))
    tf_min = _tf_minutes(cfg.strategy.timeframe)
    if cfg.risk.max_hold_min <= 0:
        # 0 = domyślnie tyle samo, ile limit świec strategii (10 x 15m = 2.5h)
        cfg.risk.max_hold_min = max(15, int(cfg.strategy.max_hold_bars * tf_min))

    L("Pobieram dane startowe...")
    res = await asyncio.gather(*[m.refresh_candles() for m in markets.values()], return_exceptions=True)
    for sym, r in zip(markets.keys(), res):
        if isinstance(r, Exception):
            log_err(f"init:{sym}", f"nie pobrano świec {sym}: {r}")
    res = await asyncio.gather(*[m.refresh_htf(cfg.strategy.htf_timeframe, cfg.htf_limit)
                                 for m in markets.values()], return_exceptions=True)
    for sym, r in zip(markets.keys(), res):
        if isinstance(r, Exception):
            log_err(f"inithtf:{sym}", f"nie pobrano trendu {sym}: {r}")
    ok_markets = sum(1 for m in markets.values()
                     if len(m.candles) >= 50 and len(m.htf_candles) >= cfg.strategy.htf_ema + 2)
    L(f"Dane gotowe: {ok_markets}/{len(cfg.symbols)} symboli ma świece + trend.")
    if world_task is not None:
        try:
            world = await world_task
            L("Kontekst świata: " + world.get("summary", "brak danych")[:200])
        except Exception as e:
            L(f"Kontekst świata niedostępny: {e}")
            world = {"summary": "brak danych zewnętrznych", "coin_stats": {}, "news": []}

    if ai.enabled:
        L(f"AI: {ai.status()} | skan co {cfg.ai_scan_interval_sec}s, ocena sygnałów="
          f"{'tak' if cfg.ai_review_signals else 'nie'}")
    else:
        L("AI: wyłączone (bot działa na regułach). Wklej klucz Gemini/OpenAI, aby włączyć mózg AI.")

    start_ts = time.time()
    warmup_end = start_ts + max(0, cfg.risk.warmup_sec)
    in_warmup = cfg.risk.warmup_sec > 0

    # LIMIT (nie cel): ile trade'ów bot może otworzyć w ciągu godziny
    max_per_hour = max(1, int(cfg.plan_trades_per_hour))
    if cfg.risk.runtime_sec and cfg.risk.runtime_sec > 0:
        plan_target = max(1, int(cfg.risk.runtime_sec / 3600.0 * max_per_hour))
        plan_horizon = cfg.risk.runtime_sec
    else:
        plan_target = max_per_hour
        plan_horizon = 3600
    cost_pct = risk.round_trip_cost_pct(2.0)
    L(f"LIMIT: maks. {max_per_hour} trade'ów/godz. (w tej rundzie ~{plan_target}). "
      "Brak okazji = brak trade'a; nic nie jest wymuszane.")
    L(f"Koszty: taker {cfg.taker_fee*100:.3f}%/strona + poślizg {cfg.slippage_bps:.1f}bps "
      f"-> round-trip ~{cost_pct:.2f}%; wymagane R:R netto {cfg.risk.min_net_rr:.1f}")
    if in_warmup:
        L(f"FAZA ANALIZY przez {cfg.risk.warmup_sec}s - zbieram dane, bez handlu.")

    last_closed_ts = {s: None for s in cfg.symbols}
    signaled_candle = {}
    ind_cache = {}
    ind_ts = {}
    atrs = {}
    prices = {}
    trade_times = []
    last_candle_refresh = 0.0
    last_htf_refresh = 0.0
    last_report = 0.0
    last_ai_scan = 0.0
    last_pos_review = 0.0
    pos_review_ts = {}
    last_warmup_log = 0.0
    last_no_signal_log = 0.0
    last_world_refresh = time.time()

    def write_memory():
        """Werdykt Gemini po rundzie + lokalny zapis wniosków do następnej rundy."""
        if not use_memory:
            return
        try:
            closed = list(portfolio.closed_trades)
            wins = sum(1 for t in closed if t.pnl > 0)
            eq = portfolio.equity()
            details = []
            for t in closed:
                entry = t.entry or 0
                exit_px = t.exit_price or entry
                pct = ((exit_px - entry) / entry * 100 if t.side == "long"
                       else (entry - exit_px) / entry * 100) if entry else 0.0
                details.append({
                    "symbol": t.symbol, "side": t.side, "pnl": t.pnl, "pct": pct,
                    "duration_sec": max(0.0, (t.closed_at or time.time()) - (t.opened_at or time.time())),
                    "reason": t.exit_reason or t.strategy or t.ai_reason or "",
                    "mfe_r": t.mfe_r, "mae_r": t.mae_r, "fee": t.fee,
                    "r": (t.pnl / (t.initial_risk * t.size)) if t.initial_risk and t.size else 0.0,
                })
            m = compute_metrics([t.to_dict() for t in closed])
            stats = {
                "start": time.strftime("%Y-%m-%d %H:%M", time.localtime(start_ts)),
                "end": time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time())),
                "end_ts": time.time(),
                "duration_sec": time.time() - start_ts,
                "capital": cfg.initial_capital, "final_equity": eq,
                "pnl": sum(t.pnl for t in closed),
                "pnl_pct": ((eq - cfg.initial_capital) / cfg.initial_capital * 100
                            if cfg.initial_capital else 0.0),
                "trades": len(closed),
                "wins": wins,
                "winrate": (wins / len(closed) * 100) if closed else 0.0,
                "open_at_end": len(portfolio.positions),
                "plan": f"{opened_n}/{plan_target} (limit)",
                "mode": cfg.mode,
                "direction": "LONG+SHORT" if cfg.risk.allow_short else "LONG",
                "leverage": cfg.exchange.leverage,
                "symbols": len(cfg.symbols),
                "world": (world or {}).get("summary", ""),
                "trades_detail": details,
                "expectancy": m.get("expectancy", 0.0),
                "avg_r": m.get("avg_r", 0.0),
                "fees": m.get("fees", 0.0),
                "mfe_giveback_pct": m.get("mfe_giveback_pct", 0.0),
                "per_symbol": risk.report().get("symbol_stats", {}),
            }
            entry = memory.record(stats, ai if ai.enabled else None, log=L)
            state["ai_memory_count"] = memory.summary()["count"]
            state["ai_memory_last"] = entry
            state["ai_memory_context"] = memory.context_text()
        except Exception as e:
            L(f"PAMIĘĆ AI: nie zapisano wniosków: {e}")

    def market_info(sym, ind):
        m = markets[sym]
        cc = closed_candles(m.candles)
        rsi = ind["rsi"][-1] if ind and ind["rsi"] else 50.0
        atrp = ind["atr_pct"][-1] if ind and ind["atr_pct"] else 0.0
        last = cc[-1] if cc else {"volume": 0}
        vs = ind["vol_sma"][-1] if ind and ind["vol_sma"] else 0
        return {
            "trend": trend_from_htf(m.htf_candles[:-1], cfg.strategy.htf_ema),
            "rsi": rsi or 50.0,
            "atr_pct": atrp or 0.0,
            "vol_ratio": (last["volume"] / vs) if vs else 0.0,
            "spread_bps": m.spread_bps() or 2.0,
            "chg1h": m.htf_change_pct(),
        }

    def history_info(m):
        """Podsumowanie całej historii, którą bot zebrał także w fazie warmup."""
        candles = closed_candles(m.candles)[-300:]
        if len(candles) < 5:
            return {}
        closes = [float(c["close"]) for c in candles]
        first, last = closes[0], closes[-1]
        hi, lo = max(closes), min(closes)
        if first <= 0 or last <= 0:
            return {}
        steps = [(closes[i] / closes[i - 1] - 1.0) * 100.0
                 for i in range(1, len(closes)) if closes[i - 1] > 0]
        greens = sum(1 for c in candles if float(c["close"]) >= float(c["open"]))
        vols = [float(c.get("volume") or 0) for c in candles]
        avg_vol = sum(vols) / len(vols) if vols else 0
        recent_vol = (sum(vols[-5:]) / 5) if len(vols) >= 5 else avg_vol
        return {
            "bars": len(candles),
            "high": hi,
            "low": lo,
            "change": (last / first - 1.0) * 100.0,
            "drawdown": (last / hi - 1.0) * 100.0,
            "recovery": (last / lo - 1.0) * 100.0,
            "green_ratio": greens / len(candles),
            "max_up": max(steps) if steps else 0.0,
            "max_down": min(steps) if steps else 0.0,
            "last8": "".join("+" if c["close"] >= c["open"] else "-"
                             for c in candles[-8:]),
            "vol_recent": (recent_vol / avg_vol) if avg_vol > 0 else 1.0,
        }

    def cap_size(size, price):
        max_notional = portfolio.equity() * max(1.0, portfolio.leverage)
        max_size = max_notional / price if price > 0 else 0
        free_notional = portfolio.free_margin() * portfolio.leverage * 0.98
        return max(0.0, min(size, max_size, free_notional / price if price > 0 else 0))

    def hour_cap_ok(now):
        while trade_times and now - trade_times[0] >= 3600:
            trade_times.pop(0)
        return len(trade_times) < max_per_hour

    def make_entry(sig, sym, atr, mi):
        """Cena wejścia po ask/bid + poślizg; odrzuca, gdy rynek odjechał od sygnału."""
        mid = prices.get(sym)
        if not mid or mid <= 0:
            return None
        max_slip = max((atr or 0) * cfg.strategy.entry_slippage_atr, mid * 0.0025)
        if abs(mid - sig.entry) > max_slip:
            return None
        half_cost = ((float(mi.get("spread_bps", 2.0) or 2.0) / 2.0
                      + cfg.slippage_bps) / 10000.0)
        sig.entry = mid * (1.0 + half_cost) if sig.side == "long" else mid * (1.0 - half_cost)
        return sig

    async def validate_and_open(sig, sym, mi, strategy, size_mult=1.0,
                                max_hold_bars=None, max_hold_sec=0.0):
        nonlocal opened_n
        now2 = time.time()
        if not hour_cap_ok(now2):
            return None
        price = prices.get(sym)
        if not price:
            return None
        ok, why, base = risk.validate_signal(
            sig, price, sym, spread_bps=float(mi.get("spread_bps", 2.0) or 2.0))
        if not ok:
            log.debug("odrzucony %s: %s", sym, why)
            return None
        size = cap_size(base * max(0.1, size_mult), sig.entry)
        if size <= 0:
            return None
        pos = await executor.open_position(
            sig, size, sym, atr=atrs.get(sym), max_hold_bars=max_hold_bars,
            strategy=strategy, ai_reason=sig.reason, max_hold_sec=max_hold_sec)
        if not pos:
            return None
        opened_n += 1
        trade_times.append(now2)
        state["last_signal"] = f"{sig.side.upper()} {sym} @ {sig.entry:.6g}"
        state["last_trade"] = {
            "symbol": sym, "side": sig.side, "entry": sig.entry,
            "buy_ts": time.time(), "sl": sig.stop_loss, "tp": sig.take_profit,
            "status": "open", "pct": None, "usd": None,
        }
        pct_plan = ((sig.take_profit - sig.entry) / sig.entry * 100 if sig.side == "long"
                    else (sig.entry - sig.take_profit) / sig.entry * 100)
        L(f"WEJŚCIE {sig.side.upper()} {sym} @ {sig.entry:.6g} size={size:.6f} "
          f"SL={sig.stop_loss:.6g} TP={sig.take_profit:.6g} ({pct_plan:+.2f}%) "
          f"[{strategy}] {sig.reason}")
        return pos

    try:
        while True:
            if state.get("stop"):
                L("Zatrzymano przez użytkownika.")
                break
            now = time.time()
            if cfg.risk.runtime_sec and (now - start_ts) >= cfg.risk.runtime_sec:
                L(f"Minął ustawiony czas ({cfg.risk.runtime_sec}s). Stop.")
                for pos in list(portfolio.positions):
                    px = prices.get(pos.symbol) or pos.entry
                    await executor._close(pos, px, "koniec_czasu")
                break
            risk.reset_day_if_needed()

            # 0) odśwież kontekst świata co 5 minut (nie blokuje pętli AI)
            if (getattr(cfg, "use_world_context", True)
                    and now - last_world_refresh >= 300):
                last_world_refresh = now
                try:
                    world = await asyncio.to_thread(
                        world_ctx.get, cfg.symbols, cfg.context_stocks, True)
                    L("AI kontekst świata: " + world.get("summary", "brak danych")[:160])
                except Exception as e:
                    log_err("world", f"kontekst świata: {e}")

            # 1) ceny live - jeden zbiorczy request (Binance public)
            try:
                dex = data_exchange if data_exchange is not None else exchange
                tickers = await dex.fetch_tickers(cfg.symbols)
                for sym, t in (tickers or {}).items():
                    if sym in markets:
                        markets[sym].set_ticker(t)
            except Exception as e:
                log_err("tickers", f"tickery: {e}")
                try:
                    await asyncio.gather(
                        *[asyncio.to_thread(m.scrape_price) for m in markets.values()],
                        return_exceptions=True)
                except Exception:
                    pass

            # 2) świece sygnałowe co candle_refresh_sec
            if now - last_candle_refresh >= cfg.candle_refresh_sec:
                res = await asyncio.gather(*[m.refresh_candles() for m in markets.values()],
                                           return_exceptions=True)
                for sym, r in zip(markets.keys(), res):
                    if isinstance(r, Exception):
                        log_err(f"candles:{sym}", f"świece {sym}: {r}")
                last_candle_refresh = now

            # 3) trend HTF co htf_refresh_sec
            if now - last_htf_refresh >= cfg.htf_refresh_sec:
                res = await asyncio.gather(*[m.refresh_htf(cfg.strategy.htf_timeframe, cfg.htf_limit)
                                             for m in markets.values()], return_exceptions=True)
                for sym, r in zip(markets.keys(), res):
                    if isinstance(r, Exception):
                        log_err(f"htf:{sym}", f"trend {sym}: {r}")
                last_htf_refresh = now

            # 4) ceny + wykrycie nowej ZAMKNIĘTEJ świecy
            prices = {}
            new_closed = set()
            for sym, m in markets.items():
                if not m.candles:
                    continue
                px = m.mid_price() or m.candles[-1]["close"]
                if px and px > 0:
                    prices[sym] = px
                    portfolio.update_price(sym, px)
                if len(m.candles) >= 2:
                    ts = m.candles[-2]["timestamp"]
                    if ts != last_closed_ts[sym]:
                        last_closed_ts[sym] = ts
                        new_closed.add(sym)

            if in_warmup and now >= warmup_end:
                in_warmup = False
                L("KONIEC FAZY ANALIZY -> start handlu (tylko realne okazje).")
                last_ai_scan = now

            # 5) wskaźniki na zamkniętych świecach (wspólne dla sygnałów i pozycji)
            need = max(cfg.strategy.ema_slow, cfg.strategy.rsi_period,
                       cfg.strategy.atr_period, cfg.strategy.volume_sma) + 3
            for sym, m in markets.items():
                cc = closed_candles(m.candles)
                if len(cc) < need:
                    continue
                ts = cc[-1]["timestamp"]
                if ind_ts.get(sym) != ts or sym not in ind_cache:
                    ind_cache[sym] = compute_all(cc, cfg.strategy)
                    ind_ts[sym] = ts
                a = ind_cache[sym]["atr"][-1] if ind_cache[sym]["atr"] else 0
                atrs[sym] = a or 0

            # 6) zarządzanie pozycjami (SL/TP, breakeven, partial, trailing, cut, czas)
            prev_closed = len(portfolio.closed_trades)
            await executor.manage_all(
                prices, new_closed, atrs, ind_cache,
                {sym: m.candles for sym, m in markets.items()})
            if len(portfolio.closed_trades) > prev_closed:
                last = portfolio.closed_trades[-1]
                entry = last.entry
                exitp = last.exit_price or prices.get(last.symbol, entry)
                if last.side == "long":
                    pct = (exitp - entry) / entry * 100 if entry else 0.0
                else:
                    pct = (entry - exitp) / entry * 100 if entry else 0.0
                state["last_trade"] = {
                    "symbol": last.symbol, "side": last.side,
                    "entry": entry, "exit": exitp,
                    "pct": pct, "usd": last.pnl,
                    "reason": last.exit_reason or "",
                    "buy_ts": last.opened_at, "sell_ts": last.closed_at or time.time(),
                    "status": "closed",
                }

            # 6b) AI ocenia otwarte pozycje: priorytet zagrożone / oddające MFE /
            # po nowej świecy. Kilka pozycji na cykl, ale z limitem, by nie spamować LLM.
            if ai.enabled and portfolio.positions:
                candidates = []
                for p in portfolio.positions:
                    px = prices.get(p.symbol)
                    if not px:
                        continue
                    rv = p.r_now(px)
                    held_min = (now - p.opened_at) / 60.0
                    max_min = (p.max_hold_sec / 60.0 if p.max_hold_sec
                               else p.max_hold_bars * tf_min)
                    near_time = max_min > 0 and held_min / max_min >= 0.75
                    gave_back = p.mfe_r >= 0.8 and rv < p.mfe_r * 0.5
                    fresh = p.symbol in new_closed
                    # priorytet: głęboka strata > oddane MFE > blisko czasu > świeca
                    score = 0.0
                    if rv < 0.5:
                        score += 3.0 + max(0.0, -rv)
                    if gave_back:
                        score += 2.5
                    if near_time:
                        score += 1.5
                    if fresh:
                        score += 0.8
                    if score > 0:
                        candidates.append((score, p, px, rv))
                candidates.sort(key=lambda x: x[0], reverse=True)
                reviewed = 0
                for score, p, px, rv in candidates:
                    if reviewed >= 3:
                        break
                    # ta sama pozycja nie częściej niż co interwał
                    if now - pos_review_ts.get(p.id, 0.0) < cfg.ai_position_review_sec:
                        continue
                    pos_review_ts[p.id] = now
                    mi = market_info(p.symbol, ind_cache.get(p.symbol)) if p.symbol in markets else {}
                    info = {
                        "symbol": p.symbol, "side": p.side, "entry": p.entry, "price": px,
                        "pnl": p.unrealized_pnl(px), "r": rv,
                        "mfe_r": p.mfe_r, "mae_r": p.mae_r,
                        "held_min": (now - p.opened_at) / 60.0,
                        "max_min": p.max_hold_sec / 60.0 if p.max_hold_sec else p.max_hold_bars * tf_min,
                    }
                    try:
                        dec = await asyncio.to_thread(ai.review_position, info, mi)
                    except Exception as e:
                        dec = None
                        log_err("posreview", f"AI review: {e}")
                    reviewed += 1
                    if dec and dec.get("action") in ("close", "partial", "trail"):
                        L(f"AI POZYCJA {p.symbol}: {dec['action']} — {dec.get('reason','')}")
                        await executor.apply_ai_action(
                            p, dec["action"], px, atrs.get(p.symbol) or p.atr,
                            reason=dec.get("reason", ""))

            # 7) sygnały reguł tylko na nowo zamkniętej świecy
            # Progi strategii są stałe. Brak setupu = brak wejścia; nie luzujemy
            # kryteriów tylko dlatego, że minęło 15 czy 30 minut.
            signals = []
            if not in_warmup:
                for sym in cfg.symbols:
                    if sym not in new_closed:
                        continue
                    m = markets[sym]
                    cc = closed_candles(m.candles)
                    ind = ind_cache.get(sym)
                    if len(cc) < 2 or not ind:
                        continue
                    closed_ts = cc[-1]["timestamp"]
                    if signaled_candle.get(sym) == closed_ts:
                        continue
                    # Nie handluj sygnałem ze świecy, która zamknęła się dawno temu
                    # (np. po restarcie bota w środku interwału).
                    candle_close = closed_ts / 1000.0 + tf_min * 60
                    if now - candle_close > max(120.0, tf_min * 60 * 0.6):
                        signaled_candle[sym] = closed_ts
                        continue
                    for strat in strategies[sym]:
                        try:
                            sig = strat.on_candle(cc, ind, m, m.htf_candles[:-1])
                            signaled_candle[sym] = closed_ts
                        except Exception as e:
                            log_err(f"strat:{sym}", f"strategia {sym}: {e}")
                            sig = None
                        if (sig and sig.confidence >= cfg.risk.min_confidence
                                and (cfg.risk.allow_short or sig.side == "long")):
                            signals.append((sig, sym, strat.name))

            # log "brak sygnału" co 5 min, żeby użytkownik widział że bot żyje
            if (not signals and not in_warmup and not portfolio.positions
                    and (now - last_no_signal_log) > 300):
                last_no_signal_log = now
                L(f"Skanuję {len(cfg.symbols)} symboli — brak setupu. "
                  "Nie otwieram na siłę; czekam na ruch z trendem, wolumenem i sensownym R:R.")

            executed = 0
            if not in_warmup and signals:
                signals.sort(key=lambda x: x[0].confidence, reverse=True)
                for sig, sym, sname in signals:
                    if (executed >= cfg.max_new_positions_per_cycle
                            or portfolio.open_count() >= cfg.risk.max_open_positions
                            or not hour_cap_ok(now)):
                        break
                    atr = atrs.get(sym) or 0
                    ind = ind_cache.get(sym)
                    mi = market_info(sym, ind) if ind else {}
                    sig2 = make_entry(sig, sym, atr, mi)
                    if not sig2:
                        log.debug("poślizg %s: cena odjechała od sygnału", sym)
                        continue
                    ai_reason = ""
                    mult = 1.0
                    if ai.enabled and cfg.ai_review_signals:
                        ctx = (f"equity={portfolio.equity():.2f} cash={portfolio.cash:.2f} "
                               f"open={portfolio.open_count()}/{cfg.risk.max_open_positions} "
                               f"day_pnl={portfolio.equity()-risk.day_start_equity:+.2f} "
                               f"trades_dzis={risk.trades_today}")
                        dec = await asyncio.to_thread(
                            ai.review_signal, sig2, sym, prices.get(sym), ctx, mi)
                        if dec["action"] == "skip":
                            L(f"AI SKIP {sym}: {dec['reason']}")
                            continue
                        if dec["action"] == "adjust":
                            mult = max(0.2, min(1.0, dec["size_mult"]))
                            L(f"AI ADJUST {sym} x{mult:.2f}: {dec['reason']}")
                        else:
                            L(f"AI TAKE {sym}: {dec['reason']}")
                        ai_reason = dec["reason"]
                        sig2.reason = (sig2.reason + " | AI: " + ai_reason)[:300]
                    pos = await validate_and_open(sig2, sym, mi, sname, size_mult=mult)
                    if pos:
                        executed += 1

            # 8) mózg AI: dokłada pozycje tylko gdy widzi realny edge
            if (not in_warmup and executed < cfg.max_new_positions_per_cycle
                    and ai_trader.available()
                    and now - last_ai_scan >= cfg.ai_scan_interval_sec
                    and portfolio.open_count() < cfg.risk.max_open_positions
                    and hour_cap_ok(now)):
                last_ai_scan = now
                remaining_sec = ((cfg.risk.runtime_sec - (now - start_ts))
                                 if cfg.risk.runtime_sec else
                                 (plan_horizon - ((now - start_ts) % plan_horizon)))
                remaining_sec = max(1, remaining_sec)
                snaps = []
                for sym in cfg.symbols:
                    m = markets[sym]
                    ind = ind_cache.get(sym)
                    if not ind or not m.candles or sym not in prices:
                        continue
                    mi = market_info(sym, ind)
                    snaps.append({
                        "symbol": sym, "price": prices[sym],
                        "rsi": mi["rsi"], "atr_pct": mi["atr_pct"],
                        "ema_fast": ind["ema_fast"][-1] or prices[sym],
                        "ema_slow": ind["ema_slow"][-1] or prices[sym],
                        "vol_ratio": mi["vol_ratio"], "trend": mi["trend"],
                        "chg1h": mi["chg1h"], "spread_bps": mi["spread_bps"],
                        "history": history_info(m),
                        "cg": (world.get("coin_stats") or {}).get(base_asset(sym), {}),
                    })
                risk_info = {
                    "equity": portfolio.equity(), "cash": portfolio.cash,
                    "open_count": portfolio.open_count(),
                    "max_open": cfg.risk.max_open_positions,
                    "day_pnl": portfolio.equity() - risk.day_start_equity,
                    "trades_today": risk.trades_today,
                    "plan_target": max_per_hour,
                    "plan_done": opened_n,
                    "remaining_min": remaining_sec / 60.0,
                    "behind": False,
                    "allow_short": cfg.risk.allow_short,
                    "leverage": cfg.exchange.leverage,
                    "runtime_sec": cfg.risk.runtime_sec,
                    "max_hold_min": cfg.risk.max_hold_min,
                    "world": world,
                    "memory": memory_context,
                    "cost_pct": cost_pct,
                    "min_net_rr": cfg.risk.min_net_rr,
                    "min_edge_cost_mult": cfg.risk.min_edge_cost_mult,
                    "taker_fee": cfg.taker_fee,
                    "slippage_bps": cfg.slippage_bps,
                    "tf_min": tf_min,
                }
                positions_info = [{
                    "symbol": p.symbol, "side": p.side, "entry": p.entry,
                    "pnl": p.unrealized_pnl(prices.get(p.symbol, p.entry)),
                } for p in portfolio.positions]
                decision = await asyncio.to_thread(
                    ai_trader.decide, snaps, positions_info, risk_info)
                if decision is not None:
                    state["ai_comment"] = decision.get("comment", "")
                    if decision.get("comment"):
                        L(f"AI SKAN: {decision['comment']}")
                    for t in decision.get("trades", []):
                        if (executed >= cfg.max_new_positions_per_cycle
                                or portfolio.open_count() >= cfg.risk.max_open_positions
                                or not hour_cap_ok(now)):
                            break
                        sym = t["symbol"]
                        price = prices.get(sym)
                        atr = atrs.get(sym) or 0
                        if not price or atr <= 0:
                            continue
                        side = t["side"]
                        if side == "short" and not cfg.risk.allow_short:
                            continue
                        if t.get("analysis"):
                            L(f"AI ANALIZA {sym}: {t['analysis'][:180]}")
                        sl_dist = price * t["sl_pct"] / 100.0
                        tp_dist = price * t["tp_pct"] / 100.0
                        if side == "long":
                            sl, tp = price - sl_dist, price + tp_dist
                        else:
                            sl, tp = price + sl_dist, price - tp_dist
                        from strategies.base import Signal
                        sig = Signal(side=side, entry=price, stop_loss=sl, take_profit=tp,
                                     reason=f"AI: {t['reason']}", confidence=t["confidence"])
                        mi = market_info(sym, ind_cache.get(sym)) if sym in markets else {}
                        sig2 = make_entry(sig, sym, atr, mi)
                        if not sig2:
                            continue
                        hold_bars = max(1, int(round(t["hold_min"] / max(tf_min, 1))))
                        pos = await validate_and_open(
                            sig2, sym, mi, "AI",
                            size_mult=max(0.2, min(1.0, t["size_pct"] / 5.0)),
                            max_hold_bars=hold_bars)
                        if pos:
                            executed += 1

            # 9) kill switch
            killed, reason = risk.check_kill_switch()
            if killed:
                L(f"KILL SWITCH: {reason}. Zatrzymuję bota.")
                break

            # 10) stan dla GUI
            closed = portfolio.closed_trades
            wins = sum(1 for t in closed if t.pnl > 0)
            equity = portfolio.equity()
            elapsed = now - start_ts
            remaining_sec = ((cfg.risk.runtime_sec - elapsed) if cfg.risk.runtime_sec
                             else (plan_horizon - (elapsed % plan_horizon)))
            remaining_sec = max(1, remaining_sec)
            mtr = compute_metrics([t.to_dict() for t in closed])
            state.update({
                "equity": equity,
                "cash": portfolio.cash,
                "total_pnl": sum(t.pnl for t in closed),
                "trades": len(closed),
                "wins": wins,
                "winrate": (wins / len(closed) * 100) if closed else 0.0,
                "growth_pct": (equity - cfg.initial_capital) / cfg.initial_capital * 100,
                "plan_target": plan_target,
                "plan_done": opened_n,
                "plan_remaining_min": remaining_sec / 60.0,
                "max_open": cfg.risk.max_open_positions,
                "open_positions": [{
                    "symbol": p.symbol, "side": p.side, "entry": p.entry, "size": p.size,
                    "sl": p.stop_loss, "tp": p.take_profit, "bars": p.bars_held,
                    "trail": p.trail_active, "strategy": p.strategy,
                    "opened_at": p.opened_at, "r": p.r_now(prices.get(p.symbol, p.entry)),
                    "mfe_r": p.mfe_r, "mae_r": p.mae_r,
                    "pnl": p.unrealized_pnl(prices.get(p.symbol, p.entry)),
                } for p in portfolio.positions],
                "prices": prices,
                "warmup": in_warmup,
                "elapsed": now - start_ts,
                "cycle": state.get("cycle", 0) + 1,
                "signals": len(signals),
                "ai_status": ai.status(),
                "ai_comment": ai_trader.last_comment,
                "last_trade": state.get("last_trade"),
                "expectancy": mtr.get("expectancy", 0.0),
                "avg_r": mtr.get("avg_r", 0.0),
                "fees": mtr.get("fees", 0.0),
                "mfe_giveback_pct": mtr.get("mfe_giveback_pct", 0.0),
            })
            lt = state.get("last_trade") or {}
            if lt.get("status") == "open":
                px = prices.get(lt.get("symbol"))
                entry = lt.get("entry") or 0
                if px and entry:
                    if lt.get("side") == "long":
                        pct_now = (px - entry) / entry * 100
                    else:
                        pct_now = (entry - px) / entry * 100
                    size_open = 0.0
                    for p in portfolio.positions:
                        if p.symbol == lt.get("symbol"):
                            size_open = p.size
                            break
                    lt["pct"] = pct_now
                    lt["usd"] = pct_now / 100.0 * entry * size_open
                    state["last_trade"] = lt

            if in_warmup and now - last_warmup_log >= 15:
                last_warmup_log = now
                L(f"ANALIZA: {int(max(0, warmup_end - now))}s do startu, "
                  f"dane={ok_markets}/{len(cfg.symbols)}")

            if now - last_report >= cfg.report_interval_sec:
                last_report = now
                L(format_report(mtr, portfolio.equity(), portfolio.open_count()))

            await asyncio.sleep(max(0.5, cfg.poll_interval_sec))

    except (KeyboardInterrupt, asyncio.CancelledError):
        L("Przerwano.")
    except Exception as e:
        log.exception("Nieoczekiwany błąd pętli")
        L(f"BŁĄD KRYTYCZNY: {e}")
    finally:
        state["running"] = False
        if write_memory is not None:
            write_memory()
        try:
            await exchange.close()
        except Exception:
            pass
        try:
            if data_exchange is not None:
                await data_exchange.close()
        except Exception:
            pass
        m = compute_metrics([t.to_dict() for t in portfolio.closed_trades])
        L("=== FINAL ===")
        L(format_report(m, portfolio.equity(), portfolio.open_count()))


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["paper", "testnet"], default="paper")
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--symbols", type=str, default=None)
    p.add_argument("--timeframe", type=str, default=None)
    p.add_argument("--warmup", type=int, default=None)
    p.add_argument("--runtime", type=int, default=None)
    p.add_argument("--no-ai", action="store_true")
    p.add_argument("--long-only", action="store_true", help="Wyłącz shorty")
    p.add_argument("--leverage", type=int, choices=[1, 2, 3], default=None,
                   help="Dźwignia: 1 = bez dźwigni")
    p.add_argument("--demo", action="store_true", help="Tryb demo: 5m, luźniejsze progi")
    args = p.parse_args()

    cfg = CONFIG
    cfg.mode = args.mode
    if args.capital:
        cfg.initial_capital = args.capital
    if args.symbols:
        cfg.symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if args.timeframe:
        cfg.strategy.timeframe = args.timeframe
    if args.warmup is not None:
        cfg.risk.warmup_sec = args.warmup
    if args.runtime is not None:
        cfg.risk.runtime_sec = args.runtime
    if args.no_ai:
        cfg.llm.enabled = False
    if args.long_only:
        cfg.risk.allow_short = False
    if args.leverage is not None:
        cfg.exchange.leverage = args.leverage
    if args.demo:
        cfg.demo_mode = True
    cfg.exchange.testnet = (args.mode == "testnet")

    asyncio.run(run_bot(cfg))


if __name__ == "__main__":
    main()
