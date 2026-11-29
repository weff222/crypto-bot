# TODO - Krypto Bot v1.3.0

## Lokalne zmiany po v1.3.0 (nieopublikowane)
- W oknie głównym są teraz widoczne: czas działania, warmup i **maks. czas pozycji**
  (`0` = AI decyduje w ramach czasu bota). AI nie może przekroczyć ustawionego limitu.
- W „Ustawieniach dodatkowych" dodano: cel trade'ów na godzinę, częstotliwość skanu AI,
  maks. liczbę nowych pozycji na cykl i maks. liczbę otwartych pozycji.
- Wszystkie nowe pola są zapisywane w `~/.config/kryptobot/settings.json`.
- Naprawiono błąd układu okna „Ustawienia dodatkowe" (widgety użytkowały złego rodzica).

## Zmiany w v1.3.0 (zweryfikowane i opublikowane)
- `core/ai_trader.py`: nowy prompt wymaga od Gemini/OpenAI analizy **historii monety
  (również danych z warmup)**, **sytuacji na świecie**, **prawdopodobnej przyczyny
  spadków** i **realności zysku w dostępnym czasie**. Trade bez uzasadnienia jest odrzucany.
- `core/market_context.py` (nowy plik): Fear & Greed, CoinGecko (kapitalizacja,
  dominacja, zmiany 1h/24h/7d), akcje AAPL/TSLA/NVDA/MSFT/AMD (tylko kontekst)
  oraz nagłówki CoinDesk/Yahoo. Kontekst jest cache'owany na 5 minut.
- `config.py` + `app.py`: usunięto import 827 symboli i pliki `symbols_bybit.txt` /
  `symbols_all.txt`. Zostało **20 wyselekcjonowanych monet**: 15 głównych + 5 memecoinów
  (DOGE, SHIB, PEPE, BONK, WIF). Wybór tylko z tej listy.
- `app.py`: prosty interfejs — 3 kroki na górze, kierunek (Long+Short / Tylko Long),
  dźwignia (1x bez / 2x / 3x), akcje jako podgląd, dodatkowe ustawienia w osobnym oknie.
  Usunięto przyciski „Importuj symbole” i „Wszystkie (827)”.
- `main.py`: kilka pozycji naraz (reguły + AI + plan uzupełniają do 3 nowych w cyklu),
  blokada shortów przy „Tylko Long”, ustawianie dźwigni na testnet, kontekst świata
  w promptach i historia świec w snapshotach AI.
- `core/ai_overlay.py`: wybór sprawdzonych modeli (pierwszy `gemini-3.1-flash-lite`),
  pomijanie niestabilnych modeli `gemini-4-*`, `thinkingBudget=0` przy wywołaniach —
  dzięki temu AI zdąża odpowiedzieć w krótkim runtime.

## Testy wykonane
- `python3 -m compileall -q .` — OK.
- `python3 tests/test_risk.py` — ALL TESTS PASSED.
- `core.market_context.fetch_world_context()` — pobrał 20 monet, 5 akcji, 6 nagłówków.
- GUI (Tk, DISPLAY=:0) — konstruuje się, domyślnie 20 monet, long+short, 1x.
- Bot 100s, 5 monet, AI: PLAN + AI (SOL long) — 2 otwarte pozycje, log `AI ANALIZA`
  z historią/światem/realnością zysku, bez tracebacka.
- Bot 60s, 3 monety, long-only, 2x — tylko pozycja LONG, bez błędów.
- Bezpośredni test `AITrader.decide()` — Gemini zwrócił 2 tradesy z polami
  `history_check`, `world_check`, `drop_cause`, `profitability`.

## Do sprawdzenia
- [ ] Dłuższy run (3600s) na pełnych 20 monetach — stabilność i realny PnL.
- [ ] Czy nowe modele Gemini (3.5/3.8) są teraz stabilne — detekcja wraca do nich,
      gdy sprawdzone modele zawiodą.
- [ ] Zachowanie przy 5000 USDT i 8 pozycjach (większe rozmiary, margines).

## Status uploadu
- **Opublikowano v1.3.0**: https://github.com/weff222/crypto-bot/releases/tag/v1.3.0
- Zmiany z sekcji „Lokalne zmiany po v1.3.0" **nie są jeszcze opublikowane**.
- Poprzednie wydanie: v1.2.2 (`aeff0cd`).
