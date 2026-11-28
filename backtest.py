"""
Prosty backtest: replay historycznych świec, generuje sygnały i symuluje trade'y.
Użycie: python backtest.py --symbol BTC/USDT --days 30
"""
import asyncio
import sys
import os
import argparse
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import CONFIG, BotConfig
from core.exchange import ExchangeClient
from core.market_data import MarketData
from core.portfolio import Portfolio
from core.risk import RiskManager
from core.execution import Executor
from strategies.mean_reversion_scalper import MeanReversionScalper
from indicators import compute_all
from reporting import compute_metrics, format_report


async def run_backtest(cfg, candles):
    portfolio = Portfolio(cfg.initial_capital)
    risk = RiskManager(cfg, portfolio)
    exchange = None
    market = None
    strategy = MeanReversionScalper(cfg.strategy)
    executor = Executor(cfg, exchange, portfolio, risk=risk, paper=True)

    # symulujemy świeca po świecy
    window = cfg.candle_limit
    for i in range(window, len(candles)):
        hist = candles[i - window:i + 1]
        # zbuduj market-like obiekt z spreadem
        class M:
            def spread_bps(self): return 2.0
        m = M()
        indicators = compute_all(hist, cfg.strategy)
        price = hist[-1]["close"]
        portfolio.update_price(cfg.strategy.symbol, price)
        killed, reason = risk.check_kill_switch()
        if killed:
            print("KILL:", reason)
            break
        await executor.manage_positions(price, i)
        signal = strategy.on_candle(hist, indicators, m)
        if signal:
            ok, why, size = risk.validate_signal(signal, price, cfg.strategy.symbol)
            if ok:
                await executor.open_position(signal, size, cfg.strategy.symbol)

    trades = [t.to_dict() for t in portfolio.closed_trades]
    m = compute_metrics(trades)
    portfolio.update_price(cfg.strategy.symbol, candles[-1]["close"])
    print(format_report(m, portfolio.equity(), portfolio.open_count()))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTC/USDT")
    p.add_argument("--timeframe", default="1m")
    p.add_argument("--limit", type=int, default=1000)
    args = p.parse_args()

    cfg = CONFIG
    cfg.mode = "paper"
    cfg.strategy.symbol = args.symbol
    cfg.strategy.timeframe = args.timeframe

    import ccxt
    ex = ccxt.bybit({"enableRateLimit": True})
    raw = ex.fetch_ohlcv(args.symbol, args.timeframe, limit=args.limit)
    candles = [{"timestamp": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]} for r in raw]
    print(f"Pobrano {len(candles)} świec")
    asyncio.run(run_backtest(cfg, candles))


if __name__ == "__main__":
    main()
