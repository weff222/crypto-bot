# TODO - Krypto Bot v1.3.3

## Zmiany po v1.3.3 — aktywny AI skalping (lokalny commit)
- **AI szuka wielu okazji**: prompt wymaga analizy każdej monety i obu kierunków,
  typu setupu, wartości oczekiwanej netto i niezależności od BTC; zwraca do 6
  propozycji zamiast 3, a skan startuje co 15 s.
- **Więcej pozycji**: `max_open_positions` 8 → 10, `max_new_positions_per_cycle`
  3 → 5, sufit trade'ów/h 4 → 6 (nadal sufit, nie cel).
- **Zarządzanie pozycjami**: AI ocenia do 3 pozycji na cykl co 60 s (wcześniej
  jedną najgorszą co 90 s), priorytet: głęboka strata, oddane MFE, blisko czasu,
  nowa świeca.
- **Kontrola korelacji/kierunku**: nowe limity `max_directional_exposure_pct=65%`
  i `max_same_direction_positions=5`; RiskManager odrzuca nadmiarową ekspozycję.
- **Szybszy start**: kontekst świata pobierany równolegle z danymi rynkowymi,
  nie blokuje rozpoczęcia analizy.
- Testy: `tests/test_improvements.py` — dodano ekspozycję kierunkową, limit
  pozycji w jednym kierunku, wielopozycyjny wynik AI i odrzucanie duplikatów.
- Backtest reguł (3 symbole × 800 świec): 68 trade'ów, winrate 42.7%, PF 1.57,
  expectancy +0.38 USDT/trade (suma na pełnym kapitale/symbol).

## Zmiany w v1.3.3 (wydanie)
- **Plan = sufit**: usunięto luzowanie progów po 15/30 min i wymuszanie wejść;
  brak okazji oznacza brak trade'a. Limit trade'ów/h nadal obowiązuje.
- **PositionManager** (`core/position_manager.py`, nowy plik): breakeven po +1.0R,
  partial 50% po +1.2R, trailing od +1.2R, cięcie po oddaniu 50% MFE i po złamaniu
  tezy (2 świece przeciw + EMA). Czas: 10 świec; tylko zysk przedłuża (maks. 1.5x).
- **Koszty**: taker 0.055%/strona + poślizg 2 bps; R:R netto ≥ 1.5, TP ≥ 3x koszt
  round-trip, cooldown per moneta po 1. i 2. stracie.
- **Sygnały tylko na zamkniętych świecach** (15m i trend 1H); ATR/RSI liczone raz
  na zamkniętą świecę, bez „przecierania” tworzącej się świecy.
- **AI ↔ TP/czas**: AI podaje `sl_pct`/`tp_pct`/`hold_min`, kod odrzuca cel
  nieosiągalny w tym czasie; AI nie zwiększa rozmiaru ponad limit z ryzyka.
- **PnL z opłatami**: raport pokazuje fees, expectancy, avg R i `mfe_giveback_pct`.
- Testy: `tests/test_improvements.py` (koszty, brak 2x przy 1x, breakeven/partial,
  time-exit, przedłużenie zysku, zamknięte świece, spójność AI, opłaty) — przechodzą.
- Backtest 19 symboli × 1500 świec 15m (50 USDT/symbol): 590 trade'ów, winrate 54.2%,
  PF 2.09, expectancy +0.068 USDT/trade, max DD 1.31 USDT (2.6% kapitału).

## Zmiany w v1.3.1 (wydanie)
- **Nowy interfejs z zakładkami** (`app.py`): „Sterowanie", „Ustawienia zaawansowane",
  „Pamięć AI". Zniknęła bezmyślna instrukcja „3 kroki". W zakładce sterowania są tylko
  START/STOP, portfel, pozycje i log; wszystkie opcje trafiły do zakładki zaawansowanej.
- W „Ustawieniach zaawansowanych" działają **wszystkie** opcje, także te z v1.2.2:
  tryb, kapitał, kierunek, dźwignia, interwał, warmup, czas działania, pozycjonowanie,
  % kapitału, odświeżanie, AI, klucz, tryb demo, monety, dane o świecie i akcje.
  Dodatkowo: ryzyko/trade, dzienny limit straty, min. R:R, TP/SL (xATR), źródło danych,
  cel trade'ów/h, skan AI, max nowych/cykl, max otwartych, maks. czas pozycji
  (`0` = AI decyduje w granicach rundy). Wszystko zapisuje się w `settings.json`.
- **Pamięć AI** (`core/ai_memory.py`, nowy plik): po każdej rundzie Gemini wystawia
  werdykt, czy przy danej kwocie i w danym czasie warto było inwestować (kwota, czas,
  liczba trade'ów, winrate, PnL, realność TP). Wpisy zapisują się lokalnie w
  `~/.config/kryptobot/ai_memory.json` — nie trzeba nic importować ręcznie.
- Bot czyta pamięć **na początku** każdej następnej rundy (`core/ai_trader.py`) i ma
  obowiązek uwzględnić wnioski przy wyborze monety, rozmiaru i czasu pozycji.
- Przy 6. wpisie Gemini skleja poprzednie 5 w **jedną, równie szczegółową
  notatkę** (`AIOverlay.compact_memories`) — pamięć nie rośnie w nieskończoność.
- Zakładka „Pamięć AI": lista wpisów, szczegóły (kwota/czas/wnioski), gotowy prompt
  do skopiowania do czatu AI i możliwość wklejenia odpowiedzi z powrotem jako wpis.
  Pamięć można też usunąć pojedynczo albo wyczyścić.
- Wyłącznik „Pamięć AI" w ustawieniach zaawansowanych; bez AI bot i tak zapisuje
  lokalny, liczbowy werdykt (źródło `auto`). Werdykt rundy ma 45 s limitu, jedną ponowną
  próbę i jest wywoływany nawet po backoffie po błędzie skanu; przy braku odpowiedzi
  Gemini jest logowany fallback.
- Testy: `compileall`, `tests/test_risk.py`, konstrukcja GUI i zapis ustawień, 7 rund
  pamięci z kompaktacją przy 6. wpisie, 8-sekundowy run z zapisem werdyktu do pliku — przeszły.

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
