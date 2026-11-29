# TODO - v1.1.x (do zrobienia przed kolejnym uploadem)

## Zrobione (lokalnie, nie wypchnięte)
- Dane rynkowe z Binance public (bez klucza API, wyższe limity) zamiast Bybit
  dla zapytań cen/świec. Plik: core/market_data.py, main.py, config.py (data_source).
- Test: 3/3 symbole, "Dane gotowe" OK, brak błędów limitów.

## Do sprawdzenia / ewentualne poprawki
- [ ] Test na 20 symbolach przez 30+ min - czy Binance nie zwraca 429/451.
- [ ] Sprawdzić symbole spoza Binance (jeśli import 827) - fallback na Bybit działa?
- [ ] Test AI z prawdziwym kluczem Gemini (wykrywanie modelu, review_signal, skan).
- [ ] Zweryfikować trailing stop w live (czy SL ratchetuje poprawnie).
- [ ] Sprawdzić czy GUI "Wszystkie (827)" z nowym źródłem danych nie spamuje.
- [ ] Ewentualnie dodać WebSocket zamiast pollingu (jeszcze mniej limitów).
- [ ] Przebudować AppImage + tar.gz i wypchnąć v1.1.1 (lub v1.2.0) z Binance.

## Uwaga
Nie uploadować nowej wersji do momentu zatwierdzenia przez użytkownika.

## Dodane teraz (rezerwa cenowa)
- Fallback do publicznego endpointu Coinbase (bez klucza) gdy Binance/Bybit padną.
  Plik: core/market_data.py (scrape_price), main.py (fallback w pętli tickerów).
- Test: BTC=58658.98, 1000PEPE=0.003325, 1000BONK=0.002005 - OK.
