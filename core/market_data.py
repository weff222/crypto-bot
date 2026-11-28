"""
Moduł danych rynkowych: pobiera świece, ticker, orderbook.
Normalizuje do formatu dictów używanych przez strategię i wskaźniki.
"""
import asyncio
import logging
from typing import List, Dict, Optional
from core.exchange import ExchangeClient

log = logging.getLogger("market_data")


def normalize_candle(raw) -> Dict:
    # ccxt ohlcv: [timestamp, open, high, low, close, volume]
    return {
        "timestamp": raw[0],
        "open": float(raw[1]),
        "high": float(raw[2]),
        "low": float(raw[3]),
        "close": float(raw[4]),
        "volume": float(raw[5]),
    }


class MarketData:
    def __init__(self, exchange: ExchangeClient, symbol: str, timeframe: str, limit: int = 100):
        self.exchange = exchange
        self.symbol = symbol
        self.timeframe = timeframe
        self.limit = limit
        self.candles: List[Dict] = []
        self.ticker: Optional[Dict] = None
        self.orderbook: Optional[Dict] = None
        self._lock = asyncio.Lock()

    async def refresh(self):
        async with self._lock:
            raw = await self.exchange.fetch_ohlcv(self.symbol, self.timeframe, self.limit)
            self.candles = [normalize_candle(r) for r in raw]
            try:
                self.ticker = await self.exchange.fetch_ticker(self.symbol)
            except Exception as e:
                log.debug("ticker err: %s", e)
            try:
                self.orderbook = await self.exchange.fetch_orderbook(self.symbol, 20)
            except Exception as e:
                log.debug("orderbook err: %s", e)

    def last_candle(self) -> Optional[Dict]:
        return self.candles[-1] if self.candles else None

    def spread_bps(self) -> float:
        if not self.orderbook:
            return float("inf")
        bids = self.orderbook.get("bids") or []
        asks = self.orderbook.get("asks") or []
        if not bids or not asks:
            return float("inf")
        bid, ask = bids[0][0], asks[0][0]
        mid = (bid + ask) / 2
        return (ask - bid) / mid * 10000 if mid > 0 else float("inf")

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
