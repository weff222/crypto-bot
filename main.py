"""
Główna pętla bota. Multi-symbol, multi-strategy.
Tryby: paper (domyślnie) / testnet / live (live zablokowany).
Fazy: warmup (analiza) -> trading. Timer czasu trwania opcjonalny.
"""
import asyncio
import logging
import time
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONFIG, BotConfig
from core.exchange import ExchangeClient
from core.market_data import MarketData
from core.portfolio import Portfolio
from core.risk import RiskManager
from core.execution import Executor
from core.ai_overlay import AIOverlay
from strategies.mean_reversion_scalper import MeanReversionScalper
from strategies.breakout import BreakoutScalper
from indicators import compute_all
from reporting import compute_metrics, format_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("main")


async def run_bot(cfg: BotConfig, log_callback=None, state=None):
    def L(msg):
        log.info(msg)
        if log_callback:
            log_callback(msg)

    cfg.validate()
    L(f"Start bota w trybie {cfg.mode}, kapitał={cfg.initial_capital}, symbols={cfg.symbols}")
    L(f"Warmup={cfg.risk.warmup_sec}s, runtime={cfg.risk.runtime_sec}s (0=bez limitu), sizing={cfg.risk.position_sizing}")

    portfolio = Portfolio(cfg.initial_capital)
    risk = RiskManager(cfg, portfolio)
    if state is None:
        state = {}
    state["running"] = True
    state["mode"] = cfg.mode
    state["equity"] = cfg.initial_capital
    state["cash"] = cfg.initial_capital
    state["open_positions"] = []
    state["trades"] = 0
    state["total_pnl"] = 0.0
    state["prices"] = {}
    state["last_signal"] = ""
    state["start_ts"] = time.time()
    state["runtime_sec"] = cfg.risk.runtime_sec
    ai = AIOverlay(cfg)
    exchange = ExchangeClient(cfg.exchange)
    await exchange.connect()

    markets = {}
    for sym in cfg.symbols:
        markets[sym] = MarketData(exchange, sym, cfg.strategy.timeframe, cfg.candle_limit)

    strategies = {}
    for sym in cfg.symbols:
        strategies[sym] = [MeanReversionScalper(cfg.strategy), BreakoutScalper(cfg.strategy)]

    executor = Executor(cfg, exchange, portfolio, risk=risk, paper=(cfg.mode == "paper"))

    start_ts = time.time()
    warmup_end = start_ts + cfg.risk.warmup_sec
    in_warmup = cfg.risk.warmup_sec > 0
    if in_warmup:
        L(f"FAZA ANALIZY (warmup) przez {cfg.risk.warmup_sec}s - brak handlu, zbieranie danych")

    last_report = time.time()
    last_candle_ts = {s: None for s in cfg.symbols}
    bar_counter = {s: 0 for s in cfg.symbols}

    try:
        while True:
            # timer czasu trwania
            if cfg.risk.runtime_sec and (time.time() - start_ts) >= cfg.risk.runtime_sec:
                L(f"Upłynął ustawiony czas ({cfg.risk.runtime_sec}s). Zatrzymuję.")
                break

            risk.reset_day_if_needed()

            # refresh all markets
            for sym in cfg.symbols:
                try:
                    await markets[sym].refresh()
                except Exception as e:
                    L(f"refresh {sym} err: {e}")
                await asyncio.sleep(0.4)

            # warmup check
            if in_warmup and time.time() >= warmup_end:
                in_warmup = False
                L("KONIEC FAZY ANALIZY -> rozpoczynam handel")

            # per-symbol indicators
            cycle_signals = []  # (signal, sym, strategy_name)
            for sym in cfg.symbols:
                market = markets[sym]
                candles = market.candles
                if not candles:
                    continue
                price = market.mid_price() or candles[-1]["close"]
                portfolio.update_price(sym, price)
                indicators = compute_all(candles, cfg.strategy)

                killed, reason = risk.check_kill_switch()
                if killed:
                    L(f"KILL SWITCH: {reason}")
                    raise SystemExit

                await executor.manage_positions(price, bar_counter[sym])

                cur_ts = candles[-1]["timestamp"]
                if cur_ts != last_candle_ts[sym]:
                    last_candle_ts[sym] = cur_ts
                    bar_counter[sym] += 1
                    for strat in strategies[sym]:
                        signal = strat.on_candle(candles, indicators, market)
                        if signal and signal.confidence >= cfg.risk.min_confidence:
                            cycle_signals.append((signal, sym, strat.__class__.__name__))

            # trading phase
            if not in_warmup:
                if cfg.risk.auto_select and cycle_signals:
                    # wybierz najlepszy sygnał (najwyższa confidence, potem R:R)
                    best = max(cycle_signals, key=lambda x: (x[0].confidence, abs(x[0].take_profit - x[0].entry) / max(abs(x[0].entry - x[0].stop_loss), 1e-9)))
                    sig, sym, sname = best
                    market = markets[sym]
                    price = market.mid_price() or market.candles[-1]["close"]
                    ok, why, size = risk.validate_signal(sig, price, sym)
                    if ok:
                        # AI overlay: przegląd sygnału
                        ctx = f"otwarte={portfolio.open_count()}, equity={portfolio.equity():.2f}, trades_today={risk.trades_today}"
                        decision = ai.review_signal(sig, sym, price, ctx)
                        if decision["action"] == "skip":
                            L(f"AI SKIP {sym}: {decision['reason']}")
                        else:
                            if decision["action"] == "adjust":
                                size = size * decision["size_mult"]
                                L(f"AI ADJUST {sym}: x{decision['size_mult']:.2f} - {decision['reason']}")
                            else:
                                L(f"AI TAKE {sym}: {decision['reason']}")
                            pos = await executor.open_position(sig, size, sym)
                            if pos:
                                L(f"SIGNAL {sig.side} {sym} @ {sig.entry:.4f} [{sname}] {sig.reason}")
                    else:
                        log.debug("odrzucono %s: %s", sym, why)
                elif not cfg.risk.auto_select:
                    for sig, sym, sname in cycle_signals:
                        market = markets[sym]
                        price = market.mid_price() or market.candles[-1]["close"]
                        ok, why, size = risk.validate_signal(sig, price, sym)
                        if ok:
                            ctx = f"otwarte={portfolio.open_count()}, equity={portfolio.equity():.2f}"
                            decision = ai.review_signal(sig, sym, price, ctx)
                            if decision["action"] == "skip":
                                L(f"AI SKIP {sym}: {decision['reason']}")
                            else:
                                if decision["action"] == "adjust":
                                    size = size * decision["size_mult"]
                                pos = await executor.open_position(sig, size, sym)
                                if pos:
                                    L(f"SIGNAL {sig.side} {sym} @ {sig.entry:.4f} [{sname}] {sig.reason}")

            # aktualizuj stan dla GUI
            if state is not None:
                state["prices"] = {s: (markets[s].mid_price() or (markets[s].candles[-1]["close"] if markets[s].candles else 0)) for s in cfg.symbols if markets[s].candles}
                state["equity"] = portfolio.equity()
                state["cash"] = portfolio.cash
                state["open_positions"] = [
                    {"symbol": p.symbol, "side": p.side, "entry": p.entry, "size": p.size, "sl": p.stop_loss, "tp": p.take_profit, "pnl": p.unrealized_pnl(state["prices"].get(p.symbol, p.entry))}
                    for p in portfolio.positions
                ]
                state["trades"] = len(portfolio.closed_trades)
                state["total_pnl"] = sum(t.pnl for t in portfolio.closed_trades)
                state["warmup"] = in_warmup
                state["elapsed"] = time.time() - state["start_ts"]

            if in_warmup:
                L(f"WARMUP: zebrano dane, otwartych={portfolio.open_count()}, pozycji w cyklu={len(cycle_signals)}")

            if time.time() - last_report >= cfg.report_interval_sec:
                last_report = time.time()
                trades = [t.to_dict() for t in portfolio.closed_trades]
                m = compute_metrics(trades)
                rep = format_report(m, portfolio.equity(), portfolio.open_count())
                L(rep)

            await asyncio.sleep(cfg.poll_interval_sec)

    except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
        L("Zatrzymano.")
    finally:
        if state is not None:
            state["running"] = False
        await exchange.close()
        trades = [t.to_dict() for t in portfolio.closed_trades]
        m = compute_metrics(trades)
        L("=== FINAL ===")
        L(format_report(m, portfolio.equity(), portfolio.open_count()))


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["paper", "testnet"], default="paper")
    p.add_argument("--capital", type=float, default=None)
    p.add_argument("--symbols", type=str, default=None)
    p.add_argument("--warmup", type=int, default=None)
    p.add_argument("--runtime", type=int, default=None)
    args = p.parse_args()

    cfg = CONFIG
    cfg.mode = args.mode
    if args.capital:
        cfg.initial_capital = args.capital
    if args.symbols:
        cfg.symbols = [s.strip() for s in args.symbols.split(",")]
    if args.warmup is not None:
        cfg.risk.warmup_sec = args.warmup
    if args.runtime is not None:
        cfg.risk.runtime_sec = args.runtime
    if args.mode == "testnet":
        cfg.exchange.testnet = True
    if args.mode == "paper":
        cfg.exchange.testnet = False

    asyncio.run(run_bot(cfg))


if __name__ == "__main__":
    main()
