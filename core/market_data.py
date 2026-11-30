"""
Dane rynkowe: świece sygnałowe, świece trendu (HTF), ticker, spread.
Ceny live pochodzą z jednego zbiorczego zapytania o tickery (oszczędza limity API).
"""
import asyncio
import json
import logging
import time
import urllib.request
from typing import List, Dict, Optional

from core.exchange import ExchangeClient

log = logging.getLogger("market_data")


def normalize_candle(raw) -> Dict:
    return {
        "timestamp": raw[0],
        "open": float(raw[1]),
        "high": float(raw[2]),
        "low": float(raw[3]),
        "close": float(raw[4]),
        "volume": float(raw[5]),
    }


def closed_candles(candles) -> list:
    """Zwraca tylko zamknięte świece (bez bieżącej, wciąż tworzonej)."""
    return list(candles[:-1]) if candles and len(candles) > 1 else []


class MarketData:
    def __init__(self, exchange: ExchangeClient, symbol: str, timeframe: str, limit: int = 100,
                 data_exchange: Optional[ExchangeClient] = None):
        self.exchange = exchange
        self.data_exchange = data_exchange or exchange
        self.symbol = symbol
        self.data_symbol = symbol
        self.timeframe = timeframe
        self.limit = limit
        self.candles: List[Dict] = []
        self.htf_candles: List[Dict] = []
        self.ticker: Optional[Dict] = None
        self.orderbook: Optional[Dict] = None
        self.last_candle_refresh = 0.0
        self.last_htf_refresh = 0.0
        self.last_error = ""
        self._lock = asyncio.Lock()

    async def refresh_candles(self):
        async with self._lock:
            for ex, sym in ((self.data_exchange, self.data_symbol),
                            (self.exchange, self.symbol)):
                if ex is None:
                    continue
                try:
                    raw = await ex.fetch_ohlcv(sym, self.timeframe, self.limit)
                    self.candles = [normalize_candle(r) for r in raw]
                    self.last_candle_refresh = time.time()
                    return
                except Exception as e:
                    log.debug("candles %s via %s failed: %s", self.symbol, sym, e)
            self.last_error = "no candles"

    async def refresh_htf(self, htf_timeframe: str, limit: int = 400):
        async with self._lock:
            for ex, sym in ((self.data_exchange, self.data_symbol),
                            (self.exchange, self.symbol)):
                if ex is None:
                    continue
                try:
                    raw = await ex.fetch_ohlcv(sym, htf_timeframe, limit)
                    self.htf_candles = [normalize_candle(r) for r in raw]
                    self.last_htf_refresh = time.time()
                    return
                except Exception as e:
                    log.debug("htf %s via %s failed: %s", self.symbol, sym, e)
            self.last_error = "no htf"

    async def refresh(self):
        """Pełne odświeżenie (kompatybilność / backtest)."""
        await self.refresh_candles()
        try:
            self.ticker = await self.exchange.fetch_ticker(self.symbol)
        except Exception as e:
            log.debug("ticker err: %s", e)
        try:
            self.orderbook = await self.exchange.fetch_orderbook(self.symbol, 20)
        except Exception as e:
            log.debug("orderbook err: %s", e)

    def set_ticker(self, t: Optional[Dict]):
        if t:
            self.ticker = t

    # rezerwa: publiczny endpoint Coinbase (bez klucza) gdy API padnie
    COINBASE_MAP = {
        "BTC": "BTC", "ETH": "ETH", "SOL": "SOL", "XRP": "XRP", "DOGE": "DOGE",
        "LINK": "LINK", "AVAX": "AVAX", "SUI": "SUI", "ADA": "ADA", "OP": "OP",
        "ARB": "ARB", "WIF": "WIF", "PEPE": "PEPE", "BONK": "BONK", "BCH": "BCH",
        "DOT": "DOT", "NEAR": "NEAR", "INJ": "INJ", "SEI": "SEI", "LTC": "LTC",
    }

    def scrape_price(self):
        base = self.symbol.split("/")[0].upper()
        multiplier = 1000.0 if base.startswith("1000") else 1.0
        code_base = base.replace("1000", "")
        code = self.COINBASE_MAP.get(code_base)
        if not code:
            return
        url = f"https://api.coinbase.com/v2/prices/{code}-USD/spot"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read())
            price = float(data["data"]["amount"]) * multiplier
            if price > 0:
                self.set_ticker({"last": price})
        except Exception as e:
            log.debug("public price %s failed: %s", self.symbol, e)

    def last_candle(self) -> Optional[Dict]:
        return self.candles[-1] if self.candles else None

    def spread_bps(self) -> float:
        # 1) orderbook
        if self.orderbook:
            bids = self.orderbook.get("bids") or []
            asks = self.orderbook.get("asks") or []
            if bids and asks:
                bid, ask = bids[0][0], asks[0][0]
                mid = (bid + ask) / 2
                if mid > 0:
                    return (ask - bid) / mid * 10000
        # 2) ticker bid/ask
        if self.ticker:
            bid = self.ticker.get("bid")
            ask = self.ticker.get("ask")
            if bid and ask:
                mid = (bid + ask) / 2
                if mid > 0:
                    return (ask - bid) / mid * 10000
        return 0.0  # brak danych -> nie blokuj sygnału

    def mid_price(self) -> Optional[float]:
        if self.ticker:
            bid = self.ticker.get("bid")
            ask = self.ticker.get("ask")
            if bid and ask:
                return (float(bid) + float(ask)) / 2
            last = self.ticker.get("last")
            if last:
                return float(last)
        if self.candles:
            return self.candles[-1]["close"]
        return None

    def change_pct(self, lookback: int = 4) -> float:
        if len(self.candles) <= lookback:
            return 0.0
        a = self.candles[-1 - lookback]["close"]
        b = self.candles[-1]["close"]
        return (b - a) / a * 100 if a else 0.0

    def htf_change_pct(self) -> float:
        if len(self.htf_candles) < 2:
            return self.change_pct(4)
        a = self.htf_candles[-2]["close"]
        b = self.htf_candles[-1]["close"]
        return (b - a) / a * 100 if a else 0.0
