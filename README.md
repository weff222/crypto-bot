# Krypto Bot - Trading (Linux app + bot)

Bot do krótkoterminowego tradingu (scalping) na kryptowalutach przez oficjalne API.
Domyślnie **paper trading** (wirtualny kapitał) — brak ryzyka utraty prawdziwych środków.

## Konfiguracja (domyślna)
- Giełda: Bybit USDT Perpetual (Futures)
- Pary: BTC, ETH, SOL, DOGE, XRP
- Kapitał: 500 USDT
- Ryzyko: 0.5% / trade, limit dzienny 3%
- Strategie: Mean Reversion (główna) + Breakout (druga)

## Struktura
```
trading_bot/
├── app.py             # aplikacja desktopowa (Linux, Tkinter)
├── run.sh             # launcher
├── krypto-bot.desktop # wpis do menu aplikacji
├── main.py            # pętla bota (CLI)
├── backtest.py        # backtest historyczny
├── config.py
├── indicators.py
├── reporting.py
├── core/              # exchange, market_data, portfolio, risk, execution
├── strategies/        # mean_reversion, breakout
└── tests/
```

## Pobierz (v1.0.0, tylko Linux)
- [KryptoBot-x86_64.AppImage](https://github.com/weff222/crypto-bot/releases/download/v1.0.0/KryptoBot-x86_64.AppImage) – uruchom bezpośrednio (wymaga FUSE)
- [KryptoBot-linux.tar.gz](https://github.com/weff222/crypto-bot/releases/download/v1.0.0/KryptoBot-linux.tar.gz) – rozpakuj i uruchom `./KryptoBot` (bez FUSE)

## Uruchomienie aplikacji (Linux)
```bash
cd trading_bot
./run.sh
# lub z menu aplikacji: "Krypto Bot"
```
W GUI: wybierz tryb (paper/testnet), kapitał, symbole → Start. Logi na żywo.

## Uruchomienie z CLI
```bash
pip install -r requirements.txt
python main.py --mode paper --capital 500
python backtest.py --symbol BTC/USDT:USDT --limit 500
```

## Testy
```bash
python tests/test_risk.py
```

## Ostrzeżenie
Trading z lewarem niesie ryzyko utraty całego kapitału. Zawsze testuj na paper/testnet przed realnymi środkami.
Tryb LIVE jest zablokowany w kodzie (wymaga ręcznego odblokowania).
