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

## Szkic rozwiązania (po pomiarach)

- HA: Triki jako opcjonalny drugi adres w integracji `shell_rc`. Sesja kota łączy się z autem
  i z Triki, wysyła START, na końcu STOP i rozłącza oba.
- Autopilot (`core/` i `protocol.py`): zdarzenie „zderzenie” (skok |a| przy wysterowanym
  silniku albo nagłe wyhamowanie) → cofnij i skręć; „utknięcie” → to samo; „podniesione”
  (swobodny spadek / zmiana grawitacji) → stop.
- Przycisk: jeśli budzi ogłoszenie → encja zdarzenia w HA do automatyzacji (np. start kota).
  Jeśli nie → przycisk działa tylko w trakcie sesji (stop / zmiana trybu).
- Switch: nie wiadomo, czy libnx utrzyma dwa połączenia GATT naraz – osobny test później.
