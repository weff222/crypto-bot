"""
Konfiguracja bota tradingowego.
Wszystkie parametry w jednym miejscu - zmiana bez edycji logiki.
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


# Stała, wyselekcjonowana lista 20 instrumentów (15 monety + 5 memecoinów).
# Nie importujemy już setek symboli — bot działa tylko na tej liście.
CURATED_CRYPTO = [
    "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT",
    "BNB/USDT:USDT", "ADA/USDT:USDT", "AVAX/USDT:USDT", "LINK/USDT:USDT",
    "SUI/USDT:USDT", "LTC/USDT:USDT", "DOT/USDT:USDT", "NEAR/USDT:USDT",
    "ATOM/USDT:USDT", "APT/USDT:USDT", "TIA/USDT:USDT",
]

CURATED_MEMES = [
    "DOGE/USDT:USDT", "1000SHIB/USDT:USDT", "1000PEPE/USDT:USDT",
    "1000BONK/USDT:USDT", "WIF/USDT:USDT",
]

CURATED_SYMBOLS = CURATED_CRYPTO + CURATED_MEMES

# Akcje są tylko kontekstem dla AI (Yahoo Finance publiczne dane).
# Nie handlujemy nimi — do handlu akcjami potrzebny byłby broker (np. Alpaca).
CONTEXT_STOCKS = ["AAPL", "TSLA", "NVDA", "MSFT", "AMD"]


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.005          # 0.5% kapitału ryzyka na trade
    daily_loss_limit: float = 0.03         # 3% dziennie -> kill switch
    max_open_positions: int = 10           # wiele pozycji jednocześnie, ale z kontrolą marginesu/korelacji
    allow_short: bool = True              # long + short; False = tylko long
    max_directional_exposure_pct: float = 0.65  # max 65% portfela netto w jednym kierunku ( LONG/SHORT )
    max_same_direction_positions: int = 5  # max pozycji w jednym kierunku (kontrola korelacji)
    max_drawdown: float = 0.12             # 12% od szczytu -> kill switch
    cooldown_after_loss_sec: int = 60      # pauza po stracie (globalna)
    max_trades_per_day: int = 500
    min_rr: float = 1.5                    # minimalne reward/risk brutto
    min_net_rr: float = 1.5                # minimalne R:R po opłatach i poślizgu
    min_edge_cost_mult: float = 3.0        # TP musi pokryć min. 3x koszt round-trip
    symbol_cooldown_sec: int = 900         # pauza na monetę po 1. stracie
    symbol_cooldown_2loss_sec: int = 3600  # pauza na monetę po 2 stratach z rzędu
    breakeven_r: float = 1.0               # po tylu R przesuń SL na koszty
    partial_tp_r: float = 1.2              # po tylu R zamknij część pozycji
    partial_pct: float = 0.5               # jaka część pozycji przy partial TP
    trail_start_r: float = 1.2             # od tylu R prowadź trailing
    giveback_of_mfe: float = 0.5           # oddanie tylu % MFE -> zamknij
    # "risk" (0.5% ryzyka) | "pct" (X% kapitału) | "full" (95% equity)
    position_sizing: str = "risk"
    position_size_pct: float = 0.20
    auto_select: bool = True               # wybierz najlepszy sygnał z puli
    min_confidence: float = 0.0
    warmup_sec: int = 30                   # faza analizy przed handlem
    runtime_sec: int = 0                   # 0 = bez limitu
    max_hold_min: int = 0                  # twardy limit czasu pozycji; 0 = AI decyduje


@dataclass
class StrategyConfig:
    symbol: str = "BTC/USDT:USDT"
    timeframe: str = "15m"                 # interwał sygnału
    htf_timeframe: str = "1h"              # interwał trendu nadrzędnego
    htf_ema: int = 20
    ema_fast: int = 9
    ema_slow: int = 21
    rsi_period: int = 14
    atr_period: int = 14
    volume_sma: int = 20
    # wejście: pullback do EMA w kierunku trendu 1h
    rsi_pullback_long: float = 45.0
    rsi_pullback_short: float = 55.0
    near_ema_atr: float = 0.5
    volume_spike_mult: float = 0.8
    min_atr_pct: float = 0.0008            # ATR/price min. 0.08% (opłaca się po fees)
    max_spread_bps: float = 10.0
    # wyjście
    tp_atr_mult: float = 4.0
    sl_atr_mult: float = 1.0
    trail_activate_atr: float = 1.5
    trail_dist_atr: float = 1.0
    max_hold_bars: int = 10                 # 10 świec 15m = 2.5h; strata nie jest przedłużana
    entry_slippage_atr: float = 0.5         # max odjazd ceny od sygnału, w ATR


@dataclass
class ExchangeConfig:
    name: str = "bybit"
    market_type: str = "future"
    testnet: bool = True
    leverage: int = 1                      # 1x = zwykły handel bez dźwigni (2/3x opcjonalnie)
    api_key: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_KEY", ""))
    api_secret: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_SECRET", ""))
    api_password: str = field(default_factory=lambda: os.getenv("EXCHANGE_API_PASSWORD", ""))


@dataclass
class LLMConfig:
    enabled: bool = False
    api_key: str = field(default_factory=lambda: os.getenv(
        "LLM_API_KEY", os.getenv("GEMINI_API_KEY", os.getenv("OPENAI_API_KEY", ""))))
    provider: str = "auto"          # auto | gemini | openai
    model: str = "auto"             # auto = wykryj najlepszy dostępny
    temperature: float = 0.2
    max_tokens: int = 700
    timeout_sec: int = 25


@dataclass
class BotConfig:
    mode: str = "paper"
    initial_capital: float = 500.0
    symbols: List[str] = field(default_factory=lambda: list(CURATED_SYMBOLS))
    context_stocks: List[str] = field(default_factory=lambda: list(CONTEXT_STOCKS))
    use_world_context: bool = True         # Fear&Greed, CoinGecko, akcje, nagłówki news
    poll_interval_sec: float = 3.0          # jak często odświeżać ceny/stan
    candle_refresh_sec: float = 30.0        # jak często dociągać świece (15m -> 30s wystarczy)
    data_source: str = "binance"             # darmowe publiczne dane: "binance" (bez klucza) | "bybit"
    htf_refresh_sec: float = 300.0          # jak często odświeżać trend 1h
    candle_limit: int = 300
    htf_limit: int = 400
    log_level: str = "INFO"
    log_dir: str = "logs"
    report_interval_sec: int = 180
    ai_scan_interval_sec: int = 15         # AI sam skanuje rynek częściej, szuka wielu okazji
    plan_trades_per_hour: int = 6          # SUFIT: maks. trade'ów na godzinę (nie cel)
    ai_review_signals: bool = True          # AI ocenia sygnały z reguł
    use_ai_memory: bool = True              # werdykt po rundzie + nauka na kolejną
    demo_mode: bool = False                # tryb demo: 5m, luźniejsze progi, więcej trade'ów (mniej dokładne)
    max_new_positions_per_cycle: int = 5    # pozwól otworzyć kilka pozycji w jednym cyklu
    taker_fee: float = 0.00055              # opłata taker na stronę (0.055%)
    slippage_bps: float = 2.0               # zakładany poślizg na stronę (0.02%)
    ai_position_review_sec: int = 60        # co ile AI może ocenić otwarte pozycje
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
        if self.strategy.tp_atr_mult <= 0 or self.strategy.sl_atr_mult <= 0:
            raise ValueError("TP/SL ATR muszą być > 0.")


CONFIG = BotConfig()
