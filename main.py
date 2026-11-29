"""
Główna pętla bota. Multi-symbol, strategia TrendPullback + opcjonalny mózg AI.
Tryby: paper (domyślnie) / testnet. Live zablokowany.
"""
import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONFIG, BotConfig
from core.exchange import ExchangeClient
from core.market_data import MarketData
from core.portfolio import Portfolio
from core.risk import RiskManager
from core.execution import Executor
from core.ai_overlay import AIOverlay
from core.ai_trader import AITrader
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
        L("TRYB DEMO: 5m, luźniejsze progi (więcej trade'ów, mniejsza dokładność).")
    # limit symboli, żeby nie przekroczyć limitów API źródła danych
    if len(cfg.symbols) > 40:
        L(f"UWAGA: {len(cfg.symbols)} symboli -> ograniczam do 40 (limity API).")
        cfg.symbols = cfg.symbols[:40]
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
        "start_ts": time.time(),
    })

    L(f"Start bota | tryb={cfg.mode} | kapitał={cfg.initial_capital} USDT | "
      f"symboli={len(cfg.symbols)} | TF={cfg.strategy.timeframe} / trend {cfg.strategy.htf_timeframe}")
    L(f"Strategia: TrendPullback (TP {cfg.strategy.tp_atr_mult}xATR, SL {cfg.strategy.sl_atr_mult}xATR, "
      f"trailing po {cfg.strategy.trail_activate_atr}xATR)")
    L("UWAGA: strategia 15m generuje ~2-3 trade/godz. na 26 symboli. "
      "Pierwszy trade może pojawić się po 30-60 min. Użyj trybu demo (5m) dla szybszych trade'ów.")

    portfolio = Portfolio(cfg.initial_capital, leverage=cfg.exchange.leverage)
    risk = RiskManager(cfg, portfolio)
    ai = AIOverlay(cfg)
    ai_trader = AITrader(cfg, ai)
    exchange = ExchangeClient(cfg.exchange)
    try:
        await exchange.connect()
    except Exception as e:
        L(f"BŁĄD połączenia z giełdą: {e}")
        state["running"] = False
        return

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
    ok_markets = sum(1 for m in markets.values() if len(m.candles) >= 50 and len(m.htf_candles) >= cfg.strategy.htf_ema + 2)
    L(f"Dane gotowe: {ok_markets}/{len(cfg.symbols)} symboli ma świece + trend.")

    if ai.enabled:
        L(f"AI: {ai.status()} | skan co {cfg.ai_scan_interval_sec}s, ocena sygnałów="
          f"{'tak' if cfg.ai_review_signals else 'nie'}")
    else:
        L("AI: wyłączone (bot działa na regułach). Wklej klucz Gemini/OpenAI, aby włączyć mózg AI.")

    start_ts = time.time()
    warmup_end = start_ts + max(0, cfg.risk.warmup_sec)
    in_warmup = cfg.risk.warmup_sec > 0

    # PLAN: ile trade'ów bot ma spróbować wykonać w ustawionym czasie
    if cfg.risk.runtime_sec and cfg.risk.runtime_sec > 0:
        plan_target = max(1, int(cfg.risk.runtime_sec / 3600.0 * cfg.plan_trades_per_hour))
        plan_horizon = cfg.risk.runtime_sec
    else:
        plan_target = cfg.plan_trades_per_hour  # na godzinę, bez limitu
        plan_horizon = 3600
    L(f"PLAN: cel {plan_target} trade'ów w {'%ds' % cfg.risk.runtime_sec if cfg.risk.runtime_sec else 'godzinę'} "
      f"({cfg.plan_trades_per_hour}/h). AI skan co {cfg.ai_scan_interval_sec}s.")
    if in_warmup:
        L(f"FAZA ANALIZY przez {cfg.risk.warmup_sec}s - zbieram dane, bez handlu.")

    last_candle_ts = {s: None for s in cfg.symbols}
    last_candle_refresh = 0.0
    last_htf_refresh = 0.0
    last_report = 0.0
    last_ai_scan = 0.0
    last_warmup_log = 0.0
    last_no_signal_log = 0.0
    ind_cache = {}
    atrs = {}

    def market_info(sym, ind):
        m = markets[sym]
        rsi = ind["rsi"][-1] if ind and ind["rsi"] else 50.0
        atrp = ind["atr_pct"][-1] if ind and ind["atr_pct"] else 0.0
        last = m.candles[-1] if m.candles else {"volume": 0}
        vs = ind["vol_sma"][-1] if ind and ind["vol_sma"] else 0
        return {
            "trend": trend_from_htf(m.htf_candles, cfg.strategy.htf_ema),
            "rsi": rsi or 50.0,
            "atr_pct": atrp or 0.0,
            "vol_ratio": (last["volume"] / vs) if vs else 0.0,
            "spread_bps": m.spread_bps(),
            "chg1h": m.htf_change_pct(),
        }

    def cap_size(size, price):
        max_notional = portfolio.equity() * max(2.0, portfolio.leverage)
        max_size = max_notional / price if price > 0 else 0
        free_notional = portfolio.free_margin() * portfolio.leverage * 0.98
        return max(0.0, min(size, max_size, free_notional / price if price > 0 else 0))

    try:
        while True:
            if state.get("stop"):
                L("Zatrzymano przez użytkownika.")
                break
            now = time.time()
            if cfg.risk.runtime_sec and (now - start_ts) >= cfg.risk.runtime_sec:
                L(f"Minął ustawiony czas ({cfg.risk.runtime_sec}s). Stop.")
                break
            risk.reset_day_if_needed()

            # 1) ceny live - jeden zbiorczy request (Binance public)
            try:
                dex = data_exchange if data_exchange is not None else exchange
                tickers = await dex.fetch_tickers(cfg.symbols)
                for sym, t in (tickers or {}).items():
                    if sym in markets:
                        markets[sym].set_ticker(t)
            except Exception as e:
                log_err("tickers", f"tickery: {e}")
                # rezerwa: publiczny endpoint (bez klucza) gdy API padnie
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

            # 4) ceny, nowe świece
            prices = {}
            new_candles = set()
            for sym, m in markets.items():
                if not m.candles:
                    continue
                px = m.mid_price() or m.candles[-1]["close"]
                if px and px > 0:
                    prices[sym] = px
                    portfolio.update_price(sym, px)
                cur = m.candles[-1]["timestamp"]
                if cur != last_candle_ts[sym]:
                    last_candle_ts[sym] = cur
                    new_candles.add(sym)

            if in_warmup and now >= warmup_end:
                in_warmup = False
                L("KONIEC FAZY ANALIZY -> start handlu.")
                last_ai_scan = now  # pierwszy skan AI dopiero po interwale

            # 5) zarządzanie pozycjami (trailing/TP/SL/time)
            prev_closed = len(portfolio.closed_trades)
            await executor.manage_all(prices, new_candles, atrs)
            # śledź ostatni zamknięty trade (procent + kwota)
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

            # 6) wskaźniki + sygnały tylko na nowej świecy
            signals = []
            # adaptacyjne progi: jeśli długo bez trade'a, luźniej
            time_since_trade = now - ((state.get("last_trade") or {}).get("buy_ts") or start_ts)
            if time_since_trade > 1800:
                cfg.strategy.rsi_pullback_long = 50.0
                cfg.strategy.rsi_pullback_short = 50.0
                cfg.strategy.volume_spike_mult = 0.5
                cfg.strategy.near_ema_atr = 1.0
                cfg.strategy.min_atr_pct = 0.0003
            elif time_since_trade > 900:
                cfg.strategy.rsi_pullback_long = 48.0
                cfg.strategy.rsi_pullback_short = 52.0
                cfg.strategy.volume_spike_mult = 0.6
                cfg.strategy.near_ema_atr = 0.8
                cfg.strategy.min_atr_pct = 0.0005
            else:
                cfg.strategy.rsi_pullback_long = 45.0
                cfg.strategy.rsi_pullback_short = 55.0
                cfg.strategy.volume_spike_mult = 0.8
                cfg.strategy.near_ema_atr = 0.5
                cfg.strategy.min_atr_pct = 0.0008
            for sym in cfg.symbols:
                m = markets[sym]
                if not m.candles:
                    continue
                ind = ind_cache.get(sym)
                if sym in new_candles or ind is None:
                    ind = compute_all(m.candles, cfg.strategy)
                    ind_cache[sym] = ind
                a = ind["atr"][-1] if ind["atr"] else 0
                atrs[sym] = a or 0
                if in_warmup or sym not in new_candles:
                    continue
                for strat in strategies[sym]:
                    try:
                        sig = strat.on_candle(m.candles, ind, m, m.htf_candles)
                    except Exception as e:
                        log_err(f"strat:{sym}", f"strategia {sym}: {e}")
                        sig = None
                    if sig and sig.confidence >= cfg.risk.min_confidence:
                        signals.append((sig, sym, strat.name))

            # log "brak sygnału" co 5 min, żeby użytkownik widział że bot żyje
            if not signals and not in_warmup and (now - last_no_signal_log) > 300:
                last_no_signal_log = now
                L(f"Skanuję {len(cfg.symbols)} symboli — brak sygnału (trend 1h + RSI pullback + volume). "
                  f"Ostatni trade: {state.get('trades',0)} łącznie. Czekam...")
            executed = 0
            if not in_warmup and signals:
                signals.sort(key=lambda x: x[0].confidence, reverse=True)
                for sig, sym, sname in signals:
                    if executed >= cfg.max_new_positions_per_cycle:
                        break
                    price = prices.get(sym)
                    if not price:
                        continue
                    # dopasuj poziomy do aktualnej ceny
                    delta = price - sig.entry
                    sig.entry = price
                    sig.stop_loss += delta
                    sig.take_profit += delta
                    ok, why, size = risk.validate_signal(sig, price, sym)
                    if not ok:
                        continue
                    ind = ind_cache.get(sym)
                    mi = market_info(sym, ind) if ind else {}
                    ai_reason = ""
                    if ai.enabled and cfg.ai_review_signals:
                        ctx = (f"equity={portfolio.equity():.2f} cash={portfolio.cash:.2f} "
                               f"open={portfolio.open_count()}/{cfg.risk.max_open_positions} "
                               f"day_pnl={portfolio.equity()-risk.day_start_equity:+.2f} "
                               f"trades_dzis={risk.trades_today}")
                        dec = await asyncio.to_thread(ai.review_signal, sig, sym, price, ctx, mi)
                        if dec["action"] == "skip":
                            L(f"AI SKIP {sym}: {dec['reason']}")
                            continue
                        if dec["action"] == "adjust":
                            size = cap_size(size * dec["size_mult"], price)
                            L(f"AI ADJUST {sym} x{dec['size_mult']:.2f}: {dec['reason']}")
                        else:
                            L(f"AI TAKE {sym}: {dec['reason']}")
                        ai_reason = dec["reason"]
                    size = cap_size(size, price)
                    if size <= 0:
                        continue
                    pos = await executor.open_position(
                        sig, size, sym, atr=atrs.get(sym), strategy=sname, ai_reason=ai_reason)
                    if pos:
                        executed += 1
                        state["last_signal"] = f"{sig.side.upper()} {sym} @ {price:.6g}"
                        state["last_trade"] = {
                            "symbol": sym, "side": sig.side, "entry": price,
                            "buy_ts": time.time(), "sl": sig.stop_loss,
                            "tp": sig.take_profit, "status": "open",
                            "pct": None, "usd": None,
                        }
                        L(f"WEJŚCIE {sig.side.upper()} {sym} @ {price:.6g} size={size:.6f} "
                          f"[{sname}] {sig.reason}")

            # 8) mózg AI: sam szuka okazji, gdy reguły nic nie dały
            if (not in_warmup and executed == 0 and ai_trader.available()
                    and now - last_ai_scan >= cfg.ai_scan_interval_sec
                    and portfolio.open_count() < cfg.risk.max_open_positions):
                last_ai_scan = now
                # plan: ile zostało czasu i trade'ów
                elapsed = now - start_ts
                remaining_sec = (cfg.risk.runtime_sec - elapsed) if cfg.risk.runtime_sec else (plan_horizon - (elapsed % plan_horizon))
                remaining_sec = max(1, remaining_sec)
                done = state.get("trades", 0)
                behind = done < (plan_target * elapsed / max(plan_horizon, 1)) if cfg.risk.runtime_sec else (done < plan_target)
                force = behind or (portfolio.open_count() == 0 and done == 0)
                # dynamiczny interwał: jeśli w tyle, skanuj częściej
                if behind:
                    last_ai_scan = now - cfg.ai_scan_interval_sec // 2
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
                    })
                risk_info = {
                    "equity": portfolio.equity(), "cash": portfolio.cash,
                    "open_count": portfolio.open_count(),
                    "max_open": cfg.risk.max_open_positions,
                    "day_pnl": portfolio.equity() - risk.day_start_equity,
                    "trades_today": risk.trades_today,
                    "plan_target": plan_target,
                    "plan_done": done,
                    "remaining_min": remaining_sec / 60.0,
                    "behind": behind,
                }
                positions_info = [{
                    "symbol": p.symbol, "side": p.side, "entry": p.entry,
                    "pnl": p.unrealized_pnl(prices.get(p.symbol, p.entry)),
                } for p in portfolio.positions]
                decision = await asyncio.to_thread(
                    ai_trader.decide, snaps, positions_info, risk_info, force)
                if decision is not None:
                    state["ai_comment"] = decision.get("comment", "")
                    if decision.get("comment"):
                        L(f"AI SKAN: {decision['comment']}")
                    for t in decision.get("trades", []):
                        if executed >= cfg.max_new_positions_per_cycle:
                            break
                        sym = t["symbol"]
                        price = prices.get(sym)
                        atr = atrs.get(sym) or 0
                        if not price or atr <= 0:
                            continue
                        side = t["side"]
                        if side == "long":
                            sl = price - cfg.strategy.sl_atr_mult * atr
                            tp = price + cfg.strategy.tp_atr_mult * atr
                        else:
                            sl = price + cfg.strategy.sl_atr_mult * atr
                            tp = price - cfg.strategy.tp_atr_mult * atr
                        from strategies.base import Signal
                        sig = Signal(side=side, entry=price, stop_loss=sl, take_profit=tp,
                                     reason=f"AI: {t['reason']}", confidence=t["confidence"])
                        ok, why, size = risk.validate_signal(sig, price, sym)
                        if not ok:
                            continue
                        size = cap_size(size * max(0.4, min(2.0, t["size_pct"] / 5.0)), price)
                        if size <= 0:
                            continue
                        hold_bars = max(1, int(t["hold_min"] / max(tf_min, 1)))
                        pos = await executor.open_position(
                            sig, size, sym, atr=atr, max_hold_bars=hold_bars,
                            strategy="AI", ai_reason=t["reason"])
                        if pos:
                            executed += 1
                            state["last_signal"] = f"AI {side.upper()} {sym} @ {price:.6g}"
                            state["last_trade"] = {
                                "symbol": sym, "side": side, "entry": price,
                                "buy_ts": time.time(), "sl": sl, "tp": tp,
                                "status": "open", "pct": None, "usd": None,
                            }
                            L(f"AI WEJŚCIE {side.upper()} {sym} @ {price:.6g} size={size:.6f} "
                              f"hold~{t['hold_min']:.0f}min | {t['reason']}")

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
            remaining_sec = (cfg.risk.runtime_sec - elapsed) if cfg.risk.runtime_sec else (plan_horizon - (elapsed % plan_horizon))
            remaining_sec = max(1, remaining_sec)
            state.update({
                "equity": equity,
                "cash": portfolio.cash,
                "total_pnl": sum(t.pnl for t in closed),
                "trades": len(closed),
                "wins": wins,
                "winrate": (wins / len(closed) * 100) if closed else 0.0,
                "growth_pct": (equity - cfg.initial_capital) / cfg.initial_capital * 100,
                "plan_target": plan_target,
                "plan_done": state.get("trades", 0),
                "plan_remaining_min": remaining_sec / 60.0,
                "open_positions": [{
                    "symbol": p.symbol, "side": p.side, "entry": p.entry, "size": p.size,
                    "sl": p.stop_loss, "tp": p.take_profit, "bars": p.bars_held,
                    "trail": p.trail_active, "strategy": p.strategy,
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
            })

            if in_warmup and now - last_warmup_log >= 15:
                last_warmup_log = now
                L(f"ANALIZA: {int(max(0, warmup_end - now))}s do startu, "
                  f"dane={ok_markets}/{len(cfg.symbols)}")

            if now - last_report >= cfg.report_interval_sec:
                last_report = now
                m = compute_metrics([t.to_dict() for t in closed])
                L(format_report(m, portfolio.equity(), portfolio.open_count()))

            await asyncio.sleep(max(0.5, cfg.poll_interval_sec))

    except (KeyboardInterrupt, asyncio.CancelledError):
        L("Przerwano.")
    except Exception as e:
        log.exception("Nieoczekiwany błąd pętli")
        L(f"BŁĄD KRYTYCZNY: {e}")
    finally:
        state["running"] = False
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
    if args.demo:
        cfg.demo_mode = True
    cfg.exchange.testnet = (args.mode == "testnet")

    asyncio.run(run_bot(cfg))


if __name__ == "__main__":
    main()
