"""
Wrapper wokół ccxt (async) dla Binance/Bybit/OKX.
Obsługuje testnet i paper mode. Wszystkie kwoty w USDT.
"""
import asyncio
import ccxt.async_support as ccxt
from typing import Optional, Dict, List
import logging

log = logging.getLogger("exchange")


class ExchangeClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.exchange = None

    async def connect(self):
        name = self.cfg.name.lower()
        cls = getattr(ccxt, name)
        params = {
            "apiKey": self.cfg.api_key,
            "secret": self.cfg.api_secret,
            "enableRateLimit": True,
            "options": {"defaultType": self.cfg.market_type},
        }
        if self.cfg.api_password:
            params["password"] = self.cfg.api_password
        self.exchange = cls(params)
        if self.cfg.testnet:
            try:
                self.exchange.set_sandbox_mode(True)
            except Exception as e:
                log.warning("set_sandbox_mode failed: %s", e)
        await self.exchange.load_markets()
        log.info("Połączono z %s (testnet=%s)", name, self.cfg.testnet)

    async def close(self):
        if self.exchange:
            await self.exchange.close()

    async def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = 100):
        return await self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)

    async def fetch_ticker(self, symbol: str):
        return await self.exchange.fetch_ticker(symbol)

    async def fetch_tickers(self, symbols=None):
        """Jedno zapytanie o wiele tickerów (Bybit wspiera zbiorczo)."""
        try:
            return await self.exchange.fetch_tickers(symbols)
        except Exception as e:
            log.debug("fetch_tickers zbiorczo failed: %s", e)
            out = {}
            for s in (symbols or []):
                try:
                    out[s] = await self.exchange.fetch_ticker(s)
                except Exception:
                    pass
            return out

    async def set_leverage(self, leverage: int, symbol: str):
        try:
            await self.exchange.set_leverage(leverage, symbol)
        except Exception as e:
            log.debug("set_leverage %s: %s", symbol, e)

    async def fetch_orderbook(self, symbol: str, limit: int = 20):
        return await self.exchange.fetch_order_book(symbol, limit=limit)

    async def fetch_balance(self):
        return await self.exchange.fetch_balance()

    async def create_order(self, symbol, side, order_type, amount, price=None, params=None):
        params = params or {}
        return await self.exchange.create_order(symbol, order_type, side, amount, price, params)

    async def cancel_order(self, order_id, symbol):
        return await self.exchange.cancel_order(order_id, symbol)

    async def fetch_positions(self, symbols=None):
        try:
            return await self.exchange.fetch_positions(symbols)
        except Exception as e:
            log.warning("fetch_positions: %s", e)
            return []

    async def fetch_open_orders(self, symbol=None):
        return await self.exchange.fetch_open_orders(symbol)

    async def fetch_my_trades(self, symbol, since=None, limit=50):
        return await self.exchange.fetch_my_trades(symbol, since=since, limit=limit)

    async def list_usdt_perpetuals(self, limit=200):
        """Zwraca listę aktywnych USDT perpetuali (unified symbols)."""
        try:
            await self.exchange.load_markets()
        except Exception:
            pass
        out = []
        for sym, m in (self.exchange.markets or {}).items():
            if not m.get("active", True):
                continue
            if m.get("quote") != "USDT":
                continue
            if m.get("type") not in ("swap", "future"):
                continue
            if not m.get("linear", True):
                continue
            out.append(sym)
        out = sorted(set(out))
        return out[:limit]
