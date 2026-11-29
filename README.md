# Krypto Bot v1.2.0 — AI Trading (Linux)

Bot do krótkoterminowego tradingu na kryptowalutach przez API Bybit.
Domyślnie **paper trading** (wirtualny kapitał) — zero ryzyka prawdziwych środków.
Testnet jest opcjonalny, a tryb LIVE jest zablokowany w kodzie.

## Co nowego w v1.2.0
- **Nowa strategia TrendPullback 15m + filtr trendu 1h** — cofnięcie w kierunku
  trendu, TP 4×ATR, SL 1×ATR, trailing stop po 1.5×ATR, time-exit 64 świece.
- **Mózg AI**: bot sam skanuje rynek i proponuje transakcje, a przy każdym sygnale
  reguł wysyła wyspecjalizowany prompt do Gemini/OpenAI. Model wykrywany automatycznie.
  Brak klucza = bot działa dalej na regułach (twardy fallback).
- **20 płynnych symboli** domyślnie (BTC, ETH, SOL, XRP, DOGE, LINK, AVAX, SUI,
  ADA, OP, ARB, WIF, 1000PEPE, 1000BONK, BCH, DOT, NEAR, INJ, SEI, LTC).
- **Responsywny GUI**: ceny live, tabela pozycji, winrate, status AI, kolorowe logi,
  test API i import symboli w tle (GUI się nie zacina), auto-ustawienia.
- **Mniej spamu błędów**: błędy per symbol logowane maks. raz na 60 s.
- **Poprawione rozliczanie**: model marży futures (leverage), prowizje w PnL,
  trailing stop, brak podwójnego zamykania pozycji.

## Wynik backtestu (15m/1h, 3000 świec ≈ 31 dni, 6 symboli)
```
trades=361  winrate=67.9%  profit_factor=1.91  avg na symbol ≈ +10.6% kapitału
BTC pf=1.37 | ETH pf=2.52 | SOL pf=3.57 | XRP pf=1.60 | DOGE pf=1.34 | LINK pf=1.67
```
To wynik historyczny, nie gwarancja przyszłych zysków.

## Konfiguracja domyślna
- Giełda: Bybit USDT Perpetual (Futures), leverage 2x
- Kapitał: 500 USDT
- Ryzyko: 0.5% / trade, limit dzienny 3%, max 10 pozycji, max drawdown 12%
- Interwał: 15m (sygnał) + 1h (trend)
- Warmup: 30 s, czas: bez limitu

## Pobierz (v1.2.0, Linux)
- [KryptoBot-x86_64.AppImage](https://github.com/weff222/crypto-bot/releases/download/v1.2.0/KryptoBot-x86_64.AppImage)
  – uruchom bezpośrednio (wymaga FUSE; bez FUSE użyj `APPIMAGE_EXTRACT_AND_RUN=1`)
- [KryptoBot-linux.tar.gz](https://github.com/weff222/crypto-bot/releases/download/v1.2.0/KryptoBot-linux.tar.gz)
  – rozpakuj i uruchom `./KryptoBot` (szybki start, bez FUSE)

## Uruchomienie aplikacji (Linux)
```bash
cd trading_bot
./run.sh
# lub z menu aplikacji: "Krypto Bot"
```
W GUI: wybierz tryb (paper/testnet), kapitał, symbole → **START**.
Klucz Gemini/OpenAI wklej w pole „Klucz API” i zaznacz „Mózg AI”.
Przycisk **Test API** sprawdza klucz i połączenie z Bybit.

## Uruchomienie z CLI
```bash
pip install -r requirements.txt
python main.py --mode paper --capital 500
python main.py --mode paper --symbols BTC/USDT:USDT,ETH/USDT:USDT --runtime 600
python main.py --mode paper --no-ai
```

## Backtest
```bash
python backtest.py --symbols BTC/USDT:USDT,ETH/USDT:USDT --limit 3000
python backtest.py --timeframe 15m --htf 1h --limit 3000
```

## Testy
```bash
python tests/test_risk.py
```

## Struktura
```
trading_bot/
├── app.py                  # GUI (Tkinter)
├── main.py                 # pętla bota (CLI + GUI)
├── backtest.py             # backtest historyczny
├── config.py               # wszystkie parametry
├── indicators.py           # EMA/RSI/ATR/VWAP/trend HTF
├── reporting.py            # metryki i raporty
├── core/
│   ├── exchange.py         # ccxt wrapper (Bybit)
│   ├── market_data.py      # świece, tickery, spread
│   ├── portfolio.py        # pozycje, marża, PnL
│   ├── risk.py             # limity, sizing, kill switch
│   ├── execution.py        # wejścia/wyjścia, trailing
│   ├── ai_overlay.py       # LLM: ocena sygnałów
│   └── ai_trader.py        # LLM: samodzielny skan rynku
├── strategies/
│   └── trend_pullback.py   # strategia główna
├── symbols_bybit.txt       # 827 USDT perpetuali
├── symbols_all.txt         # krypto + akcje
└── tests/
```

## Ostrzeżenie
Trading z lewarem niesie ryzyko utraty całego kapitału. Zawsze testuj na
paper/testnet przed realnymi środkami. Tryb LIVE jest zablokowany w kodzie.
