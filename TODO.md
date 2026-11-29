# TODO - Krypto Bot v1.2.2

## Naprawione w tej rundzie (zweryfikowane)
- `main.py`: plan czasu otwiera trade zaraz po fazie analizy, gdy reguły i AI nic nie dały
  (wcześniej bot potrafił przejść cały `runtime` bez ani jednego wejścia).
- `core/ai_overlay.py`: wykrywanie modelu Gemini wybiera **nowsze modele i sprawdza je probe'em**.
  Stary `gemini-2.5-flash` zwraca HTTP 404 ("no longer available") — to była główna przyczyna
  niedziałającego mózgu AI. Działa `gemini-3.1-flash-lite`; 3.5/3.8 były chwilowo przeciążone (503).
- `core/ai_overlay.py`: dodany brakujący `_detect_openai` (kod był martwy po `return` w `_probe_gemini`).
- `core/ai_overlay.py`: ponowna detekcja modelu po 404 i po 60s przy braku modelu.
- `core/execution.py` + `core/portfolio.py`: time-exit zależny od czasu (hold_sec) z 3 przedłużeniami,
  zamykanie zysku >0.08% po opłatach.
- `core/risk.py`: przy kapitale 50 USDT sygnał jest podbijany do min. 5 USDT notional, jeśli margines pozwala.
- `app.py`: GUI pokazuje godzinę kupna i planowaną/actualną sprzedaż, %, kwotę USDT i powód.

## Testy wykonane
- `python3 -m py_compile` wszystkich plików — OK.
- `python3 tests/test_risk.py` — ALL TESTS PASSED.
- Bot bez AI (50 USDT, 3 symbole, 75s, demo): 1 trade PLAN, zamknięty, raport OK.
- Bot z AI (50 USDT, 3 symbole, 90s, demo): wykryty `gemini-3.1-flash-lite`,
  1 trade PLAN + 1 trade AI, raport OK, bez tracebacka.
- GUI konstruuje się poprawnie (Tk), wersja 1.2.2.

## Do sprawdzenia
- [ ] Dłuższy run (3600s) na 3-26 symbolach — stabilność i realny PnL.
- [ ] Czy nowe modele Gemini (3.5/3.8) wracają po przeciążeniu — auto detekcja to obsłuży.
- [ ] Zachowanie przy 5000 USDT i 26 symbolach (większe rozmiary pozycji).

## Status uploadu
- Zmiany zacommitowane lokalnie. Build AppImage + tar.gz zbudowany lokalnie.
- Publikacja na GitHub wymaga zatwierdzenia / dostępu do konta `weff222`.
