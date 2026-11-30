"""
Backtest strategii TrendPullback na danych Bybit.
Użycie:
  python backtest.py --symbols BTC/USDT:USDT,ETH/USDT:USDT --limit 3000
  python backtest.py --timeframe 15m --htf 1h --limit 3000
"""
import argparse
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONFIG
from core.portfolio import Portfolio
from core.risk import RiskManager
from core.execution import Executor
from strategies.trend_pullback import TrendPullback
from indicators import compute_all
from reporting import compute_metrics, format_report


class _Market:
    def __init__(self, spread=2.0):
        self._spread = spread

    def spread_bps(self):
        return self._spread


async def backtest_symbol(cfg, symbol, candles, htf):
    portfolio = Portfolio(cfg.initial_capital, fee_rate=cfg.taker_fee,
                          leverage=cfg.exchange.leverage)
    risk = RiskManager(cfg, portfolio)
    executor = Executor(cfg, None, portfolio, risk=risk, paper=True)
    strategy = TrendPullback(cfg.strategy)
    market = _Market()
    cfg.strategy.symbol = symbol

    need = max(cfg.strategy.ema_slow, cfg.strategy.rsi_period,
               cfg.strategy.atr_period, cfg.strategy.volume_sma, cfg.strategy.htf_ema) + 3
    htf_idx = 0
    for i in range(need, len(candles)):
        c = candles[i]
        hist = candles[max(0, i - cfg.candle_limit + 1):i + 1]
        # alignment HTF: ostatnia świeca 1h zamknięta <= timestamp bieżącej
        while htf_idx + 1 < len(htf) and htf[htf_idx + 1]["timestamp"] <= c["timestamp"]:
            htf_idx += 1
        htf_hist = htf[:htf_idx + 1]
        ind = compute_all(hist, cfg.strategy)
        price = c["close"]
        portfolio.update_price(symbol, price)
        atr = ind["atr"][-1] if ind["atr"] else 0
        await executor.manage_positions(price, i, atr=atr, high=c["high"], low=c["low"],
                                        ind=ind, candles=hist)
        sig = strategy.on_candle(hist, ind, market, htf_hist)
        if sig:
            ok, why, size = risk.validate_signal(sig, price, symbol)
            if ok:
                await executor.open_position(sig, size, symbol, atr=atr, strategy="TrendPullback")
    # domknij otwarte na końcu
    if portfolio.positions:
        last = candles[-1]["close"]
        for p in list(portfolio.positions):
            portfolio.close_position(p, last, "backtest_end")
    return [t.to_dict() for t in portfolio.closed_trades]


def fetch_all(ex, symbol, tf, total):
    tf_ms = ex.parse_timeframe(tf) * 1000
    now = ex.milliseconds()
    since = now - total * tf_ms
    out = []
    while len(out) < total:
        batch = ex.fetch_ohlcv(symbol, tf, limit=1000, since=since)
        if not batch:
            break
        out += batch
        since = batch[-1][0] + tf_ms
        if batch[-1][0] >= now - tf_ms:
            break
        time.sleep(0.15)
    seen = set()
    ded = []
    for b in out:
        if b[0] not in seen:
            seen.add(b[0])
            ded.append(b)
    return [{"timestamp": r[0], "open": r[1], "high": r[2], "low": r[3],
             "close": r[4], "volume": r[5]} for r in ded[-total:]]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTC/USDT:USDT,ETH/USDT:USDT,SOL/USDT:USDT,"
                                       "XRP/USDT:USDT,DOGE/USDT:USDT,LINK/USDT:USDT,"
                                       "AVAX/USDT:USDT,SUI/USDT:USDT")
    p.add_argument("--timeframe", default="15m")
    p.add_argument("--htf", default="1h")
    p.add_argument("--limit", type=int, default=3000)
    p.add_argument("--capital", type=float, default=500.0)
    args = p.parse_args()

    cfg = CONFIG
    cfg.mode = "paper"
    cfg.initial_capital = args.capital
    cfg.strategy.timeframe = args.timeframe
    cfg.strategy.htf_timeframe = args.htf
    cfg.risk.warmup_sec = 0
    # w backteście czas płynie świecami, nie sekundami - wyłącz limity czasowe
    cfg.risk.cooldown_after_loss_sec = 0
    cfg.risk.symbol_cooldown_sec = 0
    cfg.risk.symbol_cooldown_2loss_sec = 0
    cfg.risk.daily_loss_limit = 1.0
    cfg.risk.max_drawdown = 1.0
    cfg.risk.max_trades_per_day = 100000
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]

    import ccxt
    ex = ccxt.bybit({"enableRateLimit": True})
    all_trades = []
    print(f"Backtest {args.timeframe}/{args.htf}, {args.limit} świec, {len(symbols)} symboli\n")
    print(f"{'symbol':22s} {'trades':>6} {'win%':>6} {'pnl':>10} {'pf':>6}")
    print("-" * 58)
    for s in symbols:
        try:
            candles = fetch_all(ex, s, args.timeframe, args.limit)
            htf = fetch_all(ex, s, args.htf, max(400, args.limit // 4))
            trades = asyncio.run(backtest_symbol(cfg, s, candles, htf))
        except Exception as e:
            print(f"{s:22s} BŁĄD: {e}")
            continue
        m = compute_metrics(trades)
        pnl = m.get("total_pnl", 0)
        pf = m.get("profit_factor", 0)
        print(f"{s:22s} {m.get('trades',0):6d} {m.get('winrate',0):6.1f} {pnl:10.2f} {str(pf):>6}")
        all_trades += trades

    m = compute_metrics(all_trades)
    print("\n" + "=" * 58)
    print(f"RAZEM: trades={m.get('trades',0)} winrate={m.get('winrate',0)}% "
          f"pnl={m.get('total_pnl',0):.2f} USDT (suma na pełnym kapitale/symbol) "
          f"pf={m.get('profit_factor',0)}")
    if symbols:
        print(f"Średnio na symbol: {m.get('total_pnl',0)/max(len(symbols),1):.2f} USDT "
              f"(~{m.get('total_pnl',0)/max(len(symbols),1)/args.capital*100:.1f}% kapitału)")
    print(format_report(m, args.capital + m.get("total_pnl", 0) / max(len(symbols), 1), 0))


if __name__ == "__main__":
    main()
