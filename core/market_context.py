"""
Kontekst rynkowy dla mózgu AI.

Bot dzięki temu nie patrzy tylko na świecę sprzed 15 minut:
- Fear & Greed Index (sentymant),
- CoinGecko (kapitalizacja, dominacja BTC, zmiany 1h/24h/7d monet),
- publiczne dane Yahoo Finance dla wybranych akcji (tylko kontekst, nie handel),
- nagłówki CoinDesk / Yahoo Finance (co mogło wpłynąć na spadki).

Wszystko ma krótkie timeouty i działa w tle — awaria jednego źródła
nie zatrzymuje bota.
"""
import concurrent.futures
import json
import logging
import time
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

log = logging.getLogger("market_context")

UA = {"User-Agent": "Mozilla/5.0 (compatible; KryptoBot/1.3)"}

COINGECKO_IDS = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple",
    "BNB": "binancecoin", "ADA": "cardano", "AVAX": "avalanche-2",
    "LINK": "chainlink", "SUI": "sui", "LTC": "litecoin", "DOT": "polkadot",
    "NEAR": "near", "ATOM": "cosmos", "APT": "aptos", "TIA": "celestia",
    "DOGE": "dogecoin", "SHIB": "shiba-inu", "PEPE": "pepe", "BONK": "bonk",
    "WIF": "dogwifcoin",
}

FNG_LABELS = {
    "Extreme fear": "ekstremalny strach",
    "Fear": "strach",
    "Neutral": "neutralność",
    "Greed": "chciwość",
    "Extreme greed": "ekstremalna chciwość",
}


def _request(url: str, timeout: float = 6.0) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _json(url: str, timeout: float = 6.0):
    return json.loads(_request(url, timeout).decode("utf-8", "replace"))


def base_asset(symbol: str) -> str:
    """BTC/USDT:USDT -> BTC; 1000PEPE/USDT:USDT -> PEPE."""
    base = (symbol or "").split("/")[0].upper()
    if base.startswith("1000") and len(base) > 4:
        base = base[4:]
    return base


def _fetch_fear_greed() -> Optional[str]:
    try:
        d = _json("https://api.alternative.me/fng/?limit=1", 5)
        row = (d.get("data") or [{}])[0]
        val = int(row.get("value", 0))
        raw_label = str(row.get("value_classification") or "")
        label = FNG_LABELS.get(raw_label.lower(), raw_label)
        return f"{val}/100 ({label})" if val else None
    except Exception as e:
        log.debug("Fear&Greed: %s", e)
        return None


def _fetch_global() -> Dict:
    try:
        d = (_json("https://api.coingecko.com/api/v3/global", 6).get("data") or {})
        mcap = d.get("total_market_cap", {}).get("usd") or 0
        change = d.get("market_cap_change_percentage_24h_usd") or 0
        btc_dom = d.get("market_cap_percentage", {}).get("btc") or 0
        return {
            "mcap_usd": float(mcap),
            "mcap_change_24h": float(change),
            "btc_dominance": float(btc_dom),
        }
    except Exception as e:
        log.debug("CoinGecko global: %s", e)
        return {}


def _fetch_coins(symbols: List[str]) -> Dict[str, Dict]:
    ids = [COINGECKO_IDS.get(base_asset(s)) for s in (symbols or [])]
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    try:
        url = ("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd"
               "&ids=" + ",".join(ids) +
               "&price_change_percentage=1h,24h,7d")
        rows = _json(url, 8)
        out = {}
        for row in rows or []:
            base = (row.get("symbol") or "").upper()
            out[base] = {
                "rank": row.get("market_cap_rank"),
                "chg1h": row.get("price_change_percentage_1h_in_currency")
                         or row.get("price_change_percentage_1h") or 0.0,
                "chg24h": row.get("price_change_percentage_24h_in_currency")
                          or row.get("price_change_percentage_24h") or 0.0,
                "chg7d": row.get("price_change_percentage_7d_in_currency")
                         or row.get("price_change_percentage_7d") or 0.0,
                "ath_drop": row.get("ath_change_percentage") or 0.0,
            }
        return out
    except Exception as e:
        log.debug("CoinGecko markets: %s", e)
        return {}


def _fetch_stock(ticker: str) -> Optional[str]:
    try:
        d = _json(f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
                  "?range=5d&interval=1d", 6)
        meta = ((d.get("chart") or {}).get("result") or [{}])[0].get("meta") or {}
        price = float(meta.get("regularMarketPrice") or 0)
        prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
        if price > 0 and prev > 0:
            pct = (price / prev - 1.0) * 100.0
            return f"{ticker} {pct:+.2f}%"
    except Exception as e:
        log.debug("Yahoo %s: %s", ticker, e)
    return None


def _fetch_news(url: str, limit: int = 4) -> List[str]:
    try:
        root = ET.fromstring(_request(url, 6))
        out = []
        for node in root.findall(".//item/title")[:limit]:
            txt = " ".join((node.text or "").split())
            if txt:
                out.append(txt[:110])
        return out
    except Exception as e:
        log.debug("RSS %s: %s", url, e)
        return []


def _format_global(g: Dict) -> str:
    if not g:
        return ""
    mcap = g.get("mcap_usd", 0) / 1e12
    return (f"Krypto mcap {mcap:.2f}T USD ({g.get('mcap_change_24h', 0):+.2f}%/24h), "
            f"BTC dominance {g.get('btc_dominance', 0):.1f}%")


class WorldContextCache:
    """Pobiera kontekst rzadko (co kilka minut), żeby nie dławić API."""

    def __init__(self, ttl_sec: float = 300.0):
        self.ttl = ttl_sec
        self._until = 0.0
        self._data = {}

    def get(self, symbols: List[str], stocks: List[str], force: bool = False) -> Dict:
        now = time.time()
        if not force and self._data and now < self._until:
            return self._data
        data = fetch_world_context(symbols, stocks)
        self._data = data
        self._until = now + self.ttl
        return data


def fetch_world_context(symbols: Optional[List[str]] = None,
                        stocks: Optional[List[str]] = None) -> Dict:
    """Zwraca {'summary', 'coin_stats', 'stocks', 'news', 'fetched_at'}."""
    data = {
        "summary": "", "coin_stats": {}, "stocks": [], "news": [],
        "fetched_at": time.time(),
    }
    fng = _fetch_fear_greed()
    glob = _fetch_global()
    coins = _fetch_coins(list(symbols or []))
    stock_tickers = [s.strip().upper() for s in (stocks or []) if s.strip()][:8]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        stock_futures = {pool.submit(_fetch_stock, s): s for s in stock_tickers}
        news_futures = [
            pool.submit(_fetch_news, "https://www.coindesk.com/arc/outboundfeeds/rss/", 4),
            pool.submit(_fetch_news,
                        "https://feeds.finance.yahoo.com/rss/2.0/headline?"
                        "s=" + ",".join(stock_tickers[:5]) + "&region=US&lang=en-US", 3),
        ]
        stocks = []
        for fut, ticker in stock_futures.items():
            try:
                line = fut.result()
                if line:
                    stocks.append(line)
            except Exception:
                pass
        news = []
        for fut in news_futures:
            try:
                news.extend(fut.result())
            except Exception:
                pass

    data["coin_stats"] = coins
    data["stocks"] = stocks
    # usuń powtórzenia, zachowaj kolejność
    data["news"] = list(dict.fromkeys(news))[:6]

    parts = []
    if fng:
        parts.append(f"Fear&Greed: {fng}")
    gtxt = _format_global(glob)
    if gtxt:
        parts.append(gtxt)
    if stocks:
        parts.append("Akcje (kontekst): " + ", ".join(stocks))
    if data["news"]:
        parts.append("Nagłówki: " + " | ".join(data["news"][:4]))
    data["summary"] = "; ".join(parts) or "Brak danych zewnętrznych."
    return data
