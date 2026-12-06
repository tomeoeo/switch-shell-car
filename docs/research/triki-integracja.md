# Triki w integracji Home Assistant: projekt

Stan na 2026-12-05. Opiera się na pomiarach z [triki-wyniki.md](triki-wyniki.md) i planie
z [triki-plan.md](triki-plan.md). Dotyczy integracji `custom_components/shell_rc`; Switch
osobno (etap 4).

## Założenia z pomiarów

| fakt | skutek dla projektu |
|---|---|
| śpiący Triki się nie ogłasza, budzi go tylko przycisk | „ogłoszenia po ciszy” = naciśnięty przycisk |
| obudzony ogłasza się ~180 s, treść ogłoszenia stała | HA nie wywoła callbacku (patrz niżej), trzeba patrzeć na czas ostatniego ogłoszenia |
| ruch nie budzi ani nie przedłuża czuwania | sesja musi ruszyć w ciągu ~3 min od przycisku |
| strumień trzyma połączenie, bez strumienia zrywa po ~180 s | START od razu po połączeniu |
| po rozłączeniu ogłasza się znowu po ~3 s, zasypia po ~177 s | po naszej sesji ogłoszenia to nie przycisk |
| 208 Hz: zderzenie 7,5–17,8 g w poziomie, jazda ≤2,9 g, podskoki do 6,5 g w pionie | próg na składowej poziomej, domyślnie 4,5 g |
| bateria `2a19` (read + notify), firmware `2a26` | czytane przy każdej sesji |

**Dlaczego nie callback ogłoszeń:** `habluetooth` (`manager.scanner_adv_received`) zapisuje
każde ogłoszenie do historii (`service_info.time` się odświeża), ale callbacki wywołuje tylko
przy zmianie treści. Triki ma stałą treść, więc callback przyjdzie raz na zawsze. Sprawdzanie
niedostępności w HA chodzi co 5 min, za rzadko na okno 180 s. Dlatego: odpytywanie
`bluetooth.async_last_service_info(hass, adres, connectable=False).time` co 1 s (tak jak dziś
`_refresh_from_history` dla auta). Koszt pomijalny: jedno odczytanie słownika.

## Etapy

1. **Połączenie, przycisk, zderzenia, podstawowa ucieczka** (ten projekt w całości poniżej).
2. Kierunek uderzenia w układzie auta (uczenie osi), ucieczka w stronę od ściany,
   „atak kota”, „utknął”.
3. Zapis wzorców dla trybu bez Triki, kalibracja prędkości, staty i szkic trasy.
4. Switch: najpierw test, czy libnx utrzyma dwa połączenia GATT.

Każdy etap działa sam: bez Triki albo gdy zerwie się w trakcie, kot jeździ jak dziś.

## Konfiguracja

- Triki jest **opcją wpisu auta**, nie osobnym wpisem: opcje integracji → „Triki” → lista
  urządzeń z ogłoszeniem `Triki …` widzianych przez HA (albo „brak”). Zapis
  `options["triki_address"]`. Jeden Triki na jedno auto.
- Bez wykrywania przez manifest (HA nie proponuje Triki jako nowej integracji).
- Encje Triki tworzone tylko, gdy adres jest ustawiony. Osobne urządzenie w HA
  „Triki <numer>” z `via_device` = auto (własna bateria, własny stan).

## Moduły

```
custom_components/shell_rc/
  triki.py        czyste Pythona (bez HA): komendy, parser ramek, kalibracja, detektor
  triki_link.py   HA: czuwanie/przycisk, połączenie, START/STOP, bateria, strumień → detektor
  protocol.py     Autopilot dostaje reakcje (ucieczka, eskalacja, blokada przy podniesieniu)
  car.py          _run_cat: opcjonalnie łączy Triki i przekazuje zdarzenia do Autopilota
```

`triki.py` i reakcje w `protocol.py` mają testy w `tests-ha/` na danych syntetycznych
i na nagraniach (niżej). Autopilot w C (`core/autopilot.c`) nie dostaje reakcji do etapu 4;
lustrzane zachowanie Pythona i C dotyczy tylko jazdy bez Triki.

### `triki.py`

- `START_208 = 20 10 00 d0 07 d0 00 03`, `STOP = 20 00 00 00 00 00 00`. Żadnych innych
  zapisów (bajt `0x42` = tryb DFU).
- `FrameParser`: skleja bufor (powiadomienia 20/20/16 B, ramki rozcięte), nagłówek `22 00`
  albo `22 01`, po utracie synchronizacji wymaga dwóch kolejnych nagłówków co 14 B (`22 00`
  bywa w danych). Pomija pierwsze 20 ramek. Zwraca `Sample(gyro °/s ×3, acc g ×3, button)`.
- `Calibration`: przez pierwsze 0,4 s strumienia auto stoi (sesja zaczyna od ramek
  neutralnych): średnia akcelerometru = kierunek grawitacji `ĝ`, średnia żyroskopu = bias.
  Jeśli Triki się w tym czasie ruszał (wariancja za duża), kalibracja czeka na spokój do 2 s,
  potem przyjmuje `ĝ = (0, 0, 1)`. Dzięki `ĝ` krzywo przyklejony Triki działa tak samo.
- `ImpactDetector.feed(sample, motion) -> list[Event]`, `motion` = aktualna komenda auta:
  - `a_poz = a − (a·ĝ)ĝ`, `|a_poz|` (nigdy moduł z 3 osi);
  - **zderzenie**: `|a_poz| ≥ próg` (domyślnie 4,5 g) przy wysterowanym silniku albo do
    300 ms po jego zatrzymaniu (auto jeszcze się toczy). Szczyt i wektor `a_poz` z okna
    ±5 ramek. Martwy czas 400 ms (jedno uderzenie = jedno zdarzenie);
  - **podniesione / przewrócone**: kąt między uśrednioną grawitacją (filtr ~0,2 s) a `ĝ`
    ponad 50° przez 300 ms albo `|a| < 0,3 g` przez 3 ramki (spadek) → `LIFTED`;
    powrót poniżej 20° przez 1 s → `SETTLED`;
  - **przycisk**: zbocze bajtu 1 z 0 na 1 → `BUTTON`;
  - wszystkie szczyty `|a_poz| ≥ 2 g` trafiają też do bufora diagnostycznego (strojenie
    progu przy mocy kota, otwarte pytanie z pomiarów).

### `triki_link.py`

Stan: `asleep` → `awake` → `connected` → `streaming`, plus `unavailable` (brak w HA).

- **Czuwanie** (co 1 s): wiek ostatniego ogłoszenia < 3 s = ogłasza się; > 15 s ciszy =
  `asleep`. Ogłoszenia z RSSI ≤ −127 ignorowane (duchy z cache, widziane na Windowsie).
- **Przycisk z uśpienia**: przejście `asleep → awake` → zdarzenie `wake`. Nie zgłaszamy go:
  przy starcie HA (stan nieznany), w trakcie naszej sesji i przez 180 s po naszym
  rozłączeniu (Triki sam wraca do ogłaszania po 3 s). Ograniczenie z pomiarów: drugie
  naciśnięcie w ciągu ~3 min od poprzedniego (albo od końca sesji) jest niewidoczne.
- **Połączenie**: `establish_connection(BleakClientWithServiceCache, …)` jak dla auta,
  z tą samą obsługą niepełnej listy usług (wyczyść cache, rozłącz, ponów raz). Potem:
  odczyt `2a19` i `2a26`, notify na `2a19` i TX, **START w tej samej chwili**.
  Każdy błąd po połączeniu = rozłączenie (Triki też przyjmuje jedno połączenie).
- **Koniec**: STOP, 100 ms, `stop_notify`, rozłączenie. Także przy anulowaniu i błędach.
- **Zerwanie w trakcie** (strumień > 4 min nie był jeszcze sprawdzany): Triki po 3 s znowu
  się ogłasza, więc jedna próba ponownego połączenia, najwyżej 3 na sesję. Kot jeździ dalej
  bez reakcji, dopóki strumień nie wróci.

### Sesja kota (`car.py`)

1. Połącz auto (jak dziś). Auto jest najważniejsze: bez niego nie ma sesji.
2. Jeśli Triki ustawiony i ogłaszał się w ostatnich 3 s: połącz Triki **po** aucie (dwa
   połączenia naraz potrafią się gryźć na jednym adapterze). Nieudane = sesja bez Triki,
   powód w atrybucie statusu.
3. Pierwsze 0,4 s ramki neutralne (kalibracja Triki), potem Autopilot.
4. Zdarzenia z detektora idą do `Autopilot.on_event(event, now_ms)`.
5. Koniec: neutral × 3 do auta, STOP i rozłączenie Triki, rozłączenie auta.

Opóźnienie reakcji: ~10–40 ms (paczki powiadomień) + do 50 ms (ramka sterowania co 50 ms).

### Reakcje w Autopilocie (etap 1)

- **Zderzenie przy jeździe przodem**: 150 ms neutral (hamowanie), potem cofanie ze skrętem,
  potem jazda do przodu ze skrętem w przeciwną stronę. Auto ma silnik skrętu (jak samochód),
  więc cofanie ze skrętem w lewo obraca przód w prawo. W etapie 1 strona wybierana na
  przemian; w etapie 2 od kierunku uderzenia. Przy jeździe tyłem lustrzanie.
- **Eskalacja**: kolejne zderzenie w ciągu 6 s od końca ucieczki = poziom +1 (max 3):

  | poziom | cofanie | skręt do przodu | moc |
  |---|---|---|---|
  | 0 | 400 ms | 500 ms | max(górna granica kota, 50%) |
  | 1 | 700 ms | 900 ms | +10% |
  | 2 | 1000 ms | 1300 ms | +20% |
  | 3 | 1000 ms, druga strona | 1300 ms | +20% |

  Powrót do 0, gdy przez 6 s po ucieczce nie było zderzenia. Moc ucieczki ograniczona do 80%.
  Pomoc przy skręcie (`SteerAssist`) działa jak dziś.
- **Podniesione / przewrócone**: natychmiast neutral i wstrzymanie Autopilota (czas sesji
  leci). `SETTLED` wznawia. Przewrócone dłużej niż 10 s = koniec sesji (auto samo się nie
  postawi).
- **Przycisk w trakcie sesji**: koniec sesji (razem ze startem jednym przełącznikiem).

## Encje (urządzenie „Triki”)

| encja | typ | uwagi |
|---|---|---|
| Czuwa | binary_sensor | ogłasza się teraz |
| Stan | sensor (enum) | `asleep`, `awake`, `connected`, `streaming`, `unavailable` |
| Bateria | sensor % | po STOP na końcu sesji (w trakcie strumienia kapsel podaje wartość pod obciążeniem), zapamiętana po restarcie |
| Przycisk | event | `wake` (z uśpienia), `press` (w trakcie sesji) |
| Zdarzenie | event | `wall`, `lifted`, `settled` (+ `paw`, `stuck` w etapie 2); atrybuty: siła g, wektor |
| Przycisk steruje trybem kot | switch (config) | domyślnie włączony: `wake` startuje kota z bieżącymi ustawieniami, `press` w trakcie go kończy |
| Reakcja na zderzenia | switch (config) | domyślnie włączony; wyłączony = tylko liczenie |
| Próg zderzenia | number (config) | 2,0–10,0 g, domyślnie 4,5 |
| Zderzenia w sesji, najmocniejsze zderzenie | sensor | z bieżącej albo ostatniej sesji (po restarcie HA puste) |
| Szczyty > 2 g | sensor (diagnostic) | ostatnie 20 szczytów w atrybucie, do strojenia progu |

„Przycisk steruje trybem kot” jest wbudowany, a nie zostawiony automatyzacji, bo liczy się czas:
okno ~3 min, a zdarzenie `wake` zostaje i tak do własnych automatyzacji.

## Testy

- `triki.py`: parser (rozcięte ramki, `22 00` w danych, `22 01`, śmieci), kalibracja
  (krzywy montaż), detektor na syntetyce.
- **Nagrania z pomiarów** jako dane testowe: `tests-ha/fixtures/triki_*.jsonl` tylko z
  czasem i hexem powiadomień (bez adresu i nazwy z numerem). Wymaganie: 208 Hz wjazdy →
  7 zderzeń (7 wjazdów), 208 Hz sama jazda → 0, podskoki → 0.
- Autopilot: kolejność ucieczki, eskalacja i jej reset, blokada przy podniesieniu, koniec
  po 10 s przewrócenia, przycisk kończy sesję.
- Integracja (fałszywy klient jak w `test_integration.py`): `wake` startuje kota, brak
  `wake` po własnej sesji, sesja bez Triki gdy nie odpowiada, zerwanie Triki w trakcie nie
  przerywa jazdy, STOP i rozłączenie zawsze na końcu.

## Ryzyka i co zmierzyć przy pierwszym uruchomieniu

- **Moc kota (40–60%)**: wolne wjazdy mogą nie przekraczać 4,5 g. Encja „Szczyty > 2 g”
  pokaże to w pierwszych sesjach, próg da się zmienić bez nowej wersji.
- **Proxy Bluetooth (ESP32)**: 208 Hz to ~150 powiadomień/s. Przez lokalny adapter powinno
  wystarczyć; przez proxy trzeba sprawdzić opóźnienie. Awaryjnie 104 Hz z progiem ~3,5 g
  (mniejszy zapas, patrz pomiary).
- **Strumień > 4 min** i jednocześnie połączone auto: niesprawdzone, stąd ponowne łączenie.
- **Budzenie przez HA**: adapter HA może zgłaszać ogłoszenia rzadziej niż Windows (~7/s);
  progi 3 s / 15 s mają zapas, do potwierdzenia w logu debug.

## Stan implementacji (etap 1, wersja 1.2.0)

Kod: `triki.py`, `triki_link.py`, zmiany w `car.py`; testy `tests-ha/test_triki.py`
i `tests-ha/test_triki_integration.py` (dane syntetyczne; nagrania jeszcze nie).
Różnice i doprecyzowania względem projektu wyżej, część z
[ha-triki](https://github.com/elenium3/ha-triki):

- Czuwanie: ogłoszenie świeższe niż 5 s = czuwa; śpi dopiero po 15 s ciszy **i** co najmniej
  165 s od obudzenia albo naszego rozłączenia (krótsza cisza to zgubione ogłoszenia, nie sen).
- Bateria: wartość odczytana w trakcie strumienia jest pod obciążeniem (27% zamiast 82%
  u ha-triki), więc bierzemy ostatnie powiadomienie `2a19` po STOP, po 3 s spokoju
  (najwyżej 10 s czekania, auto jest już wtedy rozłączone).
- Strażnik strumienia: brak ramek 3 s po START = sesja bez Triki.
- Powtórzone powiadomienia (te same bajty w < 3 ms, widziane przez proxy) są pomijane.
- Dioda: 0,5 s świeci, 1,5 s zgaszona; po 3 nieudanych zapisach z rzędu przestaje migać.
- Postój na kalibrację: 0,5 s ramek neutralnych po połączeniu Triki.
- Odpytywanie historii ogłoszeń co 1 s to odczyt słownika w pamięci HA: bez radia, bez
  łączenia, bez kosztu dla baterii Triki. Bez niego przycisk nie mógłby startować kota,
  bo wtedy auto nie jest jeszcze połączone.

### Po pierwszych testach (2026-12-06)

Rozładowane ogniwo psuło wszystko; z nowym tryb kot działa, ale przycisk często nie łapał
startu, a auto potrafiło pchać ścianę bez końca. Zmiany:

- **Czekanie na przycisk po sesji** (domyślnie 2 min, 0–10): po końcu sesji HA nie puszcza
  Triki, tylko trzyma strumień (stan `listening`, dioda błyska krótko co 4 s). Naciśnięcie
  widać w strumieniu, więc kot rusza od razu, na tym samym połączeniu (bez nowego START).
  Naciśnięcie w pierwszej sekundzie się nie liczy (to może być to, które zakończyło sesję).
  Po czasie: STOP, bateria, rozłączenie i dopiero wtedy ~3 min ślepoty. Koszt: kilka minut
  strumienia na sesję, mało przy CR2032.
- **Naciśnięcie tuż po zaśnięciu:** wcześniej HA uznawał sen po 15 s ciszy, więc
  naciśnięcie w tych 15 s ginęło. Teraz cisza ≥ 6 s, która zaczęła się ≥ 165 s od obudzenia,
  a po niej ogłoszenia = nowe naciśnięcie.
- **Utknięcie** (`StuckDetector`, heurystyka do strojenia na nagraniach). Na filmie z testu
  auto stało nosem przy listwie, silnik wył (koła buksowały) albo krótko burczał, a auto
  tylko raz cofnęło się o kilka cm i wróciło do ściany. Sygnały:
  - **Ruszenie bez prędkości:** 0,4 s po ruszeniu albo zmianie kierunku prędkość (całka
    wygładzonego przyspieszenia w poziomie minus odczyt sprzed ruszenia) < 0,12 m/s =
    utknięcie od razu. Działa też przy buksujących kołach i bez uczenia. Ostatnie 10 wartości
    jest w atrybucie `starts_m_s`, do strojenia progu.
  - Dalej okna 0,25 s, liczone po 0,5 s od ruszenia albo zmiany kierunku.
  - Skręca (koła skręcone ≥ 0,5 s), a obrót wokół pionu < 8 °/s: stoi.
  - Cisza: kołysanie (żyroskop bez składowej pionowej) i drgania w poziomie (przyspieszenie
    minus średnia z 0,1 s) poniżej poziomu spoczynku + 30% drogi do poziomu jazdy. Poziomy
    uczone w sesji: spoczynek z postojów, jazda z okien, w których auto skręcało i się
    obracało ≥ 16 °/s. Do 4 takich okien cisza się nie liczy.
  - 0,75 s pchania bez ruchu w jednym kierunku (sumowane przez przerwy autopilota, zerowane
    oknem z ruchem) = zdarzenie `stuck`.
  - Reakcja: ta sama ucieczka co po zderzeniu, w przeciwną stronę, ale od poziomu 1
    (700 ms cofania zamiast 400: auto już stoi przy ścianie), z eskalacją.
  - Wyuczone poziomy są w atrybutach „Szczyty powyżej 2 g”, do strojenia progów.
- **Kapsel znika i wraca w trakcie sesji** (zgłoszenie: dioda zgasła w połowie, tryb kot
  jechał dalej). Wcześniej HA próbował 3 razy po 15 s i dalej jechał bez Triki do końca.
  Teraz jedna pętla przez całą sesję (co 1 s): połączenie bez danych > 3 s zrywa, a gdy
  kapsel nie jest połączony, ale się ogłasza (świeże ogłoszenie ≤ 5 s), łączy go znowu
  (po nieudanej próbie czeka 5 s). Bez kapsla jest „głupi tryb”: autopilot bez odruchów,
  a pauza po przewróceniu jest zdejmowana (nie widać, czy auto wróciło na koła).
  Kapsel, który dołącza do sesji ruszonej bez niego (spał, sesja z HA), dostaje nową
  kalibrację: auto stoi wtedy 1 s. Po zerwaniu zostaje stara kalibracja (auto jedzie).
  Dioda: po 3 nieudanych zapisach z rzędu 5 s przerwy, potem miga dalej.
- **Uwięzione** (zgłoszenie: pod kanapą auto próbowało bez końca). `Reflex.streak` liczy
  ucieczki z rzędu: kolejne zderzenie albo utknięcie w ciągu 6 s od końca poprzedniej
  ucieczki (to samo okno co eskalacja) zwiększa licznik, dłuższa swobodna jazda go zeruje.
  Ponad limit (domyślnie 8, encja „Próby ucieczki przed poddaniem się”, 0 = bez limitu):
  koniec trybu kot, `last_error` i zdarzenie `trapped`. Kapsel przechodzi potem w czekanie
  na przycisk, więc po wyciągnięciu auta wystarczy go nacisnąć.
