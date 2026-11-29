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

## Wyjaśnienie dla użytkownika
- Strategia 15m generuje ~2-3 trade/godz. na 26 symboli. 17 min = 0 trade'ów to normalne.
- Tryb demo (5m) daje więcej trade'ów (mniej dokładne, 5m przegrywa w backteście).
- Pierwszy trade może pojawić się po 30-60 min.
- AI skan co 30s (gdy brak sygnałów reguł) może zaproponować trade'y wcześniej (wymaga klucza).

## AI (Gemini) - agresywniejszy mózg
- Prompt AI scan: zachęca do proponowania trade'ów (nie "lepiej nic niż szum").
- AI scan co 20s, force trade gdy brak trade'ów >5 min.
- Fallback modeli Gemini: jeśli lista modeli padnie, próbuje znane (gemini-2.0-flash itd.).
- Wymaga klucza w GUI ("Mózg AI"). Bez klucza bot działa na regułach (15m, ~2-3 trade/godz).
