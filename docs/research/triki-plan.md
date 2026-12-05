# Triki na aucie: plan i przekazanie pracy

Stan na 2026-12-05. Dokument dla kolejnej sesji (lokalnej, na Windowsie z Bluetooth),
która ma zmierzyć zachowanie kapsla na prawdziwym sprzęcie.

## Cel

Kapsel **Żabka Triki** (nRF52810 + IMU LSM6DSL) przyklejony do auta jako czujnik:

- **tryb kot:** wykrywanie zderzenia ze ścianą (auto cofa i skręca zamiast pchać w ścianę),
  utknięcia, przewrócenia, podniesienia przez kota;
- **telemetria:** przyspieszenie i prędkość kątowa skrętu (dokładnie, wprost z IMU),
  prędkość maksymalna i promień skrętu (przybliżone: całkowanie przyspieszenia dryfuje,
  trzeba zerować na postojach albo kalibrować przejazdem po znanym odcinku);
- **fizyczny przycisk** na kapslu: start trybu kot albo inne akcje.

Warunek: Triki nie może trzymać połączenia poza zabawą (bateria). Połączenie tylko na czas
sesji, jak dziś dla auta (`custom_components/shell_rc/car.py`).

## Co już wiadomo

Źródła: [zabka-triki-hardware](https://github.com/Piwencjusz/zabka-triki-hardware),
[TrikiScope](https://github.com/Maku-hub/TrikiScope) (README i `trikiscope/ble.py`).

| | |
|---|---|
| Usługa | Nordic UART: RX `6e400002-…` (zapis), TX `6e400003-…` (notify), `6e400004-…` (read/write, bit 0 = LED) |
| Start strumienia | `20 10 00 D0 07 68 00 03` = ±16 g, ±2000 °/s, 104 Hz (Żappka wysyła `34 00` = 52 Hz) |
| Stop strumienia | `20 00 00 00 00 00 00` |
| Ramka | 14 B: `22 0b` + gyroX, gyroY, gyroZ, accX, accY, accZ (int16 LE); `b` = przycisk (0/1) |
| Skale | gyro 14,29 LSB/(°/s), acc 2048 LSB/g; ~109 Hz faktycznie, paczkami; pierwsze ~20 próbek to szum |
| Bateria | TrikiScope czyta standardowe `2a19` (do potwierdzenia, czy Triki je ma) |
| Uśpienie | „jeśli śpi — naciśnij przycisk” (TrikiScope), szczegóły nieznane |
| Firmware | zablokowany (APPROTECT) i szyfrowany; zachowania nie zmienimy |

**Przycisk widać w ramkach strumienia**, czyli tylko w czasie połączenia. Żeby przycisk
odpalał tryb kot bez stałego połączenia, Triki musiałby po naciśnięciu zacząć się ogłaszać
(albo zmienić ogłoszenie). Wtedy HA złapie to pasywnie. To najważniejsze pytanie.

## Pytania do zmierzenia

1. Czy Triki przestaje się ogłaszać, gdy leży nieruchomo? Po jakim czasie?
2. Czy naciśnięcie przycisku go budzi (pojawia się ogłoszenie)? Czy zmienia treść ogłoszenia?
3. Czy budzi go sam ruch (potrząśnięcie bez przycisku)? Ważne: jadące auto nie może go usypiać.
4. Bateria (`2a19`) i wersja firmware: są czy nie?
5. Czy komenda stop zatrzymuje strumień? Jak szybko po rozłączeniu Triki znów się ogłasza i kiedy zasypia?
6. Połączony bez strumienia: czy sam zrywa połączenie (limit bezczynności)?
7. Siła uderzenia o stół (szczyt w g) – do progu wykrywania zderzeń.

## Procedura

Skrypt: [`research/triki_probe.py`](../../research/triki_probe.py) (`pip install bleak`).
Pisze do Triki tylko START i STOP; wszystko loguje do `triki_probe_<tryb>_<czas>.jsonl`.
Auto Shell i telefon z Żappką wyłączone. Triki **nie parować** w ustawieniach Windowsa.

1. `python triki_probe.py adv` (240 s, pasywnie): 0–150 s nie dotykać; 150 s nacisnąć raz
   przycisk; 200 s potrząsnąć bez przycisku. Pytania 1–3.
2. `python triki_probe.py session` (jeśli śpi, nacisnąć przycisk tuż przed startem): po
   `START sent` przez 30 s kilka naciśnięć przycisku, potem kilka mocnych stuknięć o stół;
   potem minuta spokoju. Pytania 4, 5, 7.
3. `python triki_probe.py idle` (do 5 min + 1 min): nie dotykać. Pytanie 6.

Jeśli wynik czegoś nie rozstrzyga, powtórzyć z innym czasem (`--seconds`, `--silence`,
`--after`) zamiast zgadywać.

## Bezpieczeństwo

- Do RX wolno pisać **tylko** START i STOP. Pojedynczy bajt `0x42` przełącza Triki w tryb
  DFU (aktualizacji).
- Żadnego SWD / `nrf52_recover` – kasuje firmware bezpowrotnie.

## Co oddać

- Wyniki dopisać do `docs/research/triki-wyniki.md` (po polsku, jak `faza1-wyniki.md`):
  odpowiedź na każde pytanie 1–7 z liczbami z logów.
- Logi `.jsonl` nie trafiają do repo (zawierają tylko adres Triki, ale są duże); wystarczą wnioski.
- W repo nie może być danych prywatnych: adresów IP (także lokalnych), kluczy, danych HA.
- Commity jako `tomeoeo <262319540+tomeoeo@users.noreply.github.com>`, na gałąź
  `claude/new-session-4d30g4` (nie na `main`).

## Plan trybu kot z Triki (po pomiarach)

Pomiary: [triki-wyniki.md](triki-wyniki.md). Najważniejsze dla planu: Triki czuwa ~180 s po
przycisku albo rozłączeniu, ruch go nie budzi ani nie podtrzymuje, strumień trzyma
połączenie, przy 208 Hz zderzenie to 7,5–17,8 g w poziomie, a ostra jazda ≤2,9 g.

**Przed implementacją:** wjazdy w ścianę przy mocy trybu kot (40–60%), 208 Hz, ~5 min
w ruchu, z liczeniem wjazdów i kierunku (przodem, bokiem, tyłem). Jeśli auto dostanie
piankowy zderzak, mierzyć już z nim. Od wyniku zależy próg (dziś 4–5 g w poziomie).

### Start i budzenie

- HA nie obudzi Triki (śpiący się nie ogłasza, ruch go nie budzi). **Budzi tylko przycisk.**
- Przycisk jako wyzwalacz: pojawienie się ogłoszeń Triki po ciszy → encja zdarzenia w HA
  → automatyzacja włącza tryb kot. Okno na start sesji: ~3 min od kliknięcia.
- W ciągu ~3 min po poprzednim kliknięciu albo po sesji Triki jeszcze się ogłasza, więc
  kolejnego kliknięcia wtedy nie widać.

### Z Triki i bez Triki

- Triki jako opcjonalny drugi adres w integracji `shell_rc`.
- **Na starcie sesji HA sprawdza, czy Triki ogłosił się w ostatnich kilku sekundach.**
  Jeśli tak: łączy się z autem i z Triki, START 208 Hz, na końcu STOP i rozłącza oba.
- **Bez Triki** (nie ogłasza się albo połączenie zerwie się w trakcie) kot jeździ jak dziś
  (`core/autopilot.c`: losowe odcinki 20–60%, przerwy, zrywy). Nic się nie psuje, tylko nie
  ma wykrywania zderzeń.
- **Z Triki** losowe odcinki zostają, ale dochodzi reakcja:
  - uderzenie powyżej progu **w poziomie** (√(ax² + ay²), nigdy moduł z 3 osi: podskoki
    i progi dają do 6,5 g w pionie) → cofnięcie i skręt od ściany;
  - kierunek siły (znak i proporcja ax/ay) mówi, w którą stronę uciekać;
  - **kolejne uderzenie w podobnym kierunku z podobną siłą = poprzedni skręt był za słaby**
    → następny mocniejszy (dłuższy skręt, większa zmiana kierunku), po udanym odjeździe
    powrót do zwykłego. Przy 40–60% mocy auto skręca słabiej, więc eskalacja będzie częsta.
- Przycisk w trakcie sesji (bajt 1 ramki = `01`): stop albo zmiana trybu.

### Zapisywanie wzorców dla trybu bez Triki

Każda sesja z Triki zapisuje odcinki: kierunek, moc, czas od startu odcinka, czy skończył się
uderzeniem (siła, kierunek), czy auto utknęło. Po kilku sesjach wiadomo dla danego mieszkania:

- po ilu sekundach jazdy prosto przy danej mocy auto zwykle trafia w ścianę → tryb bez
  Triki skraca proste odcinki poniżej tego czasu;
- jak często auto się blokuje (silnik pracuje, przyspieszenia i obrotu brak) → tryb bez
  Triki co jakiś czas cofa „na wszelki wypadek”;
- jak mocny musi być skręt przy 40–60% mocy, żeby po uderzeniu naprawdę zmienić kierunek.

To statystyka, nie mapa. Tryb bez Triki dalej nie wie, kiedy uderzył, ale jest lepiej
dobrany do mieszkania.

### Staty i dodatki

Pewne (wprost z IMU):
- **staty sesji:** liczba zderzeń, najmocniejsze (g), najszybszy obrót (°/s), czas jazdy
  i postoju, liczba „ataków” kota;
- **kot zaatakował:** uderzenie, gdy auto stoi (silnik wyłączony), to łapa, nie ściana →
  auto ucieka w przeciwną stronę od uderzenia;
- **podniesione albo przewrócone:** grawitacja przestaje wskazywać w dół albo |a| ≈ 0
  (swobodny spadek) → natychmiast stop silnika.

Przybliżone:
- **prędkość:** przejazd po znanym odcinku do ściany. Ruszenie i uderzenie to wyraźne skoki
  w danych, czas jest dokładny, prędkość = dystans / czas. Raz zmierzyć dla 40/50/60% mocy
  i trzymać tabelę. Całkowanie przyspieszenia tylko na krótkich odcinkach, z zerowaniem
  na postojach.
- **szkic trasy:** kierunek z żyroskopu (dobry przez kilkadziesiąt sekund) i odległość
  z mocy i czasu → trasa z kropkami w miejscach uderzeń, rozjeżdża się po ~minucie.
  Ciekawostka, nie mapa (prawdziwa mapa wymaga czujnika odległości).

### Switch

Nie wiadomo, czy libnx utrzyma dwa połączenia GATT naraz – osobny test później.

Projekt integracji (po pomiarach): [triki-integracja.md](triki-integracja.md).
