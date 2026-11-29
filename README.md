# Krypto Bot v1.4.0 — AI Trading z pamięcią rund (Linux)

Bot do krótkoterminowego tradingu na kryptowalutach przez API Bybit.
Domyślnie **paper trading** (wirtualny kapitał) — zero ryzyka prawdziwych środków.
Testnet jest opcjonalny, a tryb LIVE jest zablokowany w kodzie.

## Co nowego lokalnie (v1.4.0, nieopublikowane)
- **Zakładki zamiast instrukcji „3 kroki"**: „Sterowanie", „Ustawienia zaawansowane",
  „Pamięć AI". Wszystkie opcje z v1.2.2 i nowsze parametry są w jednym, działającym
  panelu (czas, warmup, strategia, ryzyko, rytm AI, źródło danych, monety).
- **Pamięć AI**: po każdej rundzie Gemini wystawia werdykt, czy przy tej kwocie i w tym
  czasie opłacało się inwestować. Wnioski zapisują się lokalnie i bot czyta je na początku
  kolejnej rundy. Przy 6. wpisie poprzednie 5 są kompaktowane do jednej szczegółowej notatki.
  W zakładce „Pamięć AI" można przejrzeć wnioski, skopiować cały kontekst do czatu AI
  i wkleić jego odpowiedź z powrotem.
- Wyłącznik pamięci i AI w ustawieniach zaawansowanych; tryb LIVE dalej zablokowany.

## Co było w v1.3.0 (opublikowane)
- **Przemyślany prompt Gemini/OpenAI**: AI musi przeanalizować historię monety
  (także dane z fazy warmup), sytuację na świecie, prawdopodobną przyczynę spadków
  i to, czy cel zysku jest realny w dostępnym czasie. Trade bez uzasadnienia jest odrzucany.
- **Kontekst świata**: Fear & Greed, CoinGecko (kapitalizacja, dominacja BTC,
  zmiany 1h/24h/7d), akcje AAPL/TSLA/NVDA/MSFT/AMD i nagłówki CoinDesk/Yahoo.
  Akcje są **tylko podglądem dla AI** — nie handlujemy nimi (do tego potrzebny broker).
- **20 wyselekcjonowanych monet**: 15 głównych + 5 memecoinów
  (DOGE, SHIB, PEPE, BONK, WIF). Usunięto import 827 symboli i pliki `symbols_*.txt`.
- **Kilka pozycji naraz**: reguły, AI i plan czasu mogą otworzyć do 3 nowych pozycji
  w jednym cyklu (limity marginesu i ryzyka nadal obowiązują).
- **Long/Short i dźwignia**: wybierzesz `Long + Short` albo `Tylko Long` oraz
  `1x (bez dźwigni)`, `2x` lub `3x`. Tryb LIVE pozostaje zablokowany.
- **Prosty interfejs**: główne ustawienia w jednym miejscu, czytelna tabela pozycji
  i log kupna/sprzedaży (w v1.4.0 zastąpiony zakładkami).

## Wynik backtestu (15m/1h, 3000 świec ≈ 31 dni, 6 symboli)
```
trades=361  winrate=67.9%  profit_factor=1.91  avg na symbol ≈ +10.6% kapitału
BTC pf=1.37 | ETH pf=2.52 | SOL pf=3.57 | XRP pf=1.60 | DOGE pf=1.34 | LINK pf=1.67
```
To wynik historyczny, nie gwarancja przyszłych zysków.

## Konfiguracja domyślna
- Giełda: Bybit USDT Perpetual (Futures), leverage **1x (bez dźwigni)**
- Kapitał: 500 USDT
- Ryzyko: 0.5% / trade, limit dzienny 3%, max **8** pozycji, max drawdown 12%
- Kierunek: **Long + Short** (w GUI można ustawić Tylko Long)
- Interwał: 15m (sygnał) + 1h (trend)
- Warmup: 30 s, czas: bez limitu, plan: 4 trade'y/h

## Pobierz (Linux)
Ostatnia opublikowana wersja: [v1.3.0](https://github.com/weff222/crypto-bot/releases/tag/v1.3.0)
([AppImage](https://github.com/weff222/crypto-bot/releases/download/v1.3.0/KryptoBot-x86_64.AppImage),
[tar.gz](https://github.com/weff222/crypto-bot/releases/download/v1.3.0/KryptoBot-linux.tar.gz)).
Zmiany v1.4.0 opisane powyżej są przygotowane lokalnie i **nie zostały jeszcze wypchnięte**.

## Uruchomienie aplikacji (Linux)
```bash
cd trading_bot
./run.sh
# lub z menu aplikacji: "Krypto Bot"
```
W GUI: zakładka „Ustawienia zaawansowane" → kapitał, kierunek i dźwignia → powrót
do „Sterowania" → **START**. Klucz Gemini/OpenAI wklej w pole klucza i zaznacz „Mózg AI".
Przycisk **Test AI** sprawdza klucz, **Wybierz monety** pokazuje tylko 20 dostępnych monet.
Po zatrzymaniu rundy (STOP albo koniec czasu) werdykt AI trafia do zakładki „Pamięć AI".

## Uruchomienie z CLI
```bash
pip install -r requirements.txt
python main.py --mode paper --capital 500
python main.py --mode paper --symbols BTC/USDT:USDT,ETH/USDT:USDT --runtime 600
python main.py --mode paper --no-ai
python main.py --mode paper --long-only --leverage 1   # bez shortów, bez dźwigni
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
│   ├── ai_overlay.py       # LLM: wykrywanie modelu i JSON
│   ├── ai_trader.py        # LLM: przemyślany skan rynku
│   └── market_context.py   # świat: Fear&Greed, CoinGecko, akcje, newsy
├── strategies/
│   └── trend_pullback.py   # strategia główna
└── tests/
```

## Ostrzeżenie
Trading z lewarem niesie ryzyko utraty całego kapitału. Zawsze testuj na
paper/testnet przed realnymi środkami. Tryb LIVE jest zablokowany w kodzie.
