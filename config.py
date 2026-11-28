"""
Konfiguracja bota tradingowego.
Wszystkie parametry tutaj - zmiana bez edycji logiki.
Zmienne wrażliwe (klucze API) czytane z .env.
"""
import os
from dataclasses import dataclass, field
from typing import List

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.005          # 0.5% kapitału na trade (tryb risk)
    daily_loss_limit: float = 0.03        # 3% dziennie
    max_open_positions: int = 5
    max_drawdown: float = 0.10
    cooldown_after_loss_sec: int = 60
    max_trades_per_day: int = 500
    min_rr: float = 1.2
    # pozycjonowanie: "risk" (0.5% ryzyka) | "pct" (X% kapitału) | "full" (całość na najlepszy sygnał)
    position_sizing: str = "risk"
    position_size_pct: float = 0.25       # używane w trybie pct (25% kapitału na trade)
    auto_select: bool = True              # bot wybiera najlepszy sygnał z puli
    min_confidence: float = 0.3          # min. pewność sygnału (niższa = więcej trade'ów)
    warmup_sec: int = 60                 # faza analizy przed handlem (sekundy)
    runtime_sec: int = 0                  # 0 = bez limitu czasu; >0 = stop po N sekundach


@dataclass
class StrategyConfig:
    symbol: str = "BTC/USDT:USDT"
    timeframe: str = "1m"
    ema_fast: int = 9
    ema_slow: int = 21
    rsi_period: int = 14
    atr_period: int = 14
    volume_sma: int = 20
    entry_deviation_atr: float = 0.3
    rsi_oversold: float = 35.0
    rsi_overbought: float = 65.0
    volume_spike_mult: float = 1.2
    tp_atr_mult: float = 0.6
    sl_atr_mult: float = 0.5
    max_hold_bars: int = 10
    max_spread_bps: float = 5.0
    # breakout params
    breakout_lookback: int = 10
    breakout_tp_atr: float = 0.8
    breakout_sl_atr: float = 0.5


@dataclass
class ExchangeConfig:
    name: str = "bybit"
    market_type: str = "future"
    testnet: bool = True
    leverage: int = 2
    api_key: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_KEY", ""))
    api_secret: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_SECRET", ""))
    api_password: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_PASSWORD", ""))


@dataclass
class LLMConfig:
    enabled: bool = False
    api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", os.getenv("GEMINI_API_KEY", os.getenv("OPENAI_API_KEY", ""))))
    provider: str = "auto"          # auto | gemini | openai
    model: str = "auto"            # auto = wykryj dostępny model
    temperature: float = 0.2
    max_tokens: int = 256
    timeout_sec: int = 15


@dataclass
class BotConfig:
    mode: str = "paper"
    initial_capital: float = 500.0
    symbols: List[str] = field(default_factory=lambda: [
        "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT",
        "DOGE/USDT:USDT", "XRP/USDT:USDT", "PEPE/USDT:USDT",
        "SHIB/USDT:USDT", "WIF/USDT:USDT", "BONK/USDT:USDT",
        "ADA/USDT:USDT", "AVAX/USDT:USDT", "LINK/USDT:USDT",
        "SUI/USDT:USDT", "ARB/USDT:USDT", "OP/USDT:USDT",
    ])
    poll_interval_sec: float = 5.0
    candle_limit: int = 100
    log_level: str = "INFO"
    log_dir: str = "logs"
    report_interval_sec: int = 300
    risk: RiskConfig = field(default_factory=RiskConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    exchange: ExchangeConfig = field(default_factory=ExchangeConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)

    def validate(self):
        if self.mode == "live":
            raise RuntimeError("Tryb LIVE wymaga ręcznego odblokowania w kodzie (safety).")
        if self.exchange.leverage > 3:
            raise ValueError("Lewar > 3x zabroniony dla tego stylu.")
        if self.risk.risk_per_trade > 0.007:
            raise ValueError("risk_per_trade > 0.7% zabronione.")
        if not self.exchange.testnet and self.mode != "paper":
            raise ValueError("testnet=False wymaga trybu live (zablokowane domyślnie).")


CONFIG = BotConfig()
