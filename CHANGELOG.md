# Changelog / Zmiany

## 1.2.0 — unreleased

Home Assistant only; the Switch app is unchanged (still 1.1.0).

### English
- Optional Żabka Triki cap on the car ([docs](docs/home-assistant.md#triki-on-the-car-optional)):
  its button starts cat mode (the LED blinks slowly while it runs, a press ends it), wall
  hits make the car back off and turn away (stronger after repeated hits), the motor stops
  when the car tips over, and the cap's battery is measured after each session.
- Triki entities: awake, state, battery, button and impact events, wall hits, strongest
  hit, peaks above 2 g, and settings for the button, the escape and the threshold.
  The state shows the signal, when the cap was last heard and the last wake-up, to check
  range and the cell when the button seems dead.
- After a session the cap stays linked for 2 minutes (adjustable, the LED flashes briefly):
  a press then restarts cat mode at once. A press right after the cap fell asleep is no
  longer missed.
- Stuck detection: when the car pushes without moving (a slow touch of a wall, wedged;
  it starts and gains no speed, or steers and doesn't turn), it escapes the other way,
  longer than after a hit. New, may need tuning.
- The car dropping out mid-session (weak signal) no longer ends cat mode at once: HA
  reconnects for up to 15 s, through the adapter or proxy that hears it best now. The
  status counts link drops.
- Trapped (under a sofa): after 8 escapes in a row that get nowhere (adjustable, 0 = no
  limit) cat mode ends with a `trapped` event, instead of trying forever.
- The cap comes and goes during a session: cat mode drives on without it (out of range,
  a stream that stopped) and takes it back whenever it advertises, for the whole session.
  A session started from HA while the cap slept takes it in when it is pressed. The LED no
  longer stops blinking for good after a few failed writes; the state counts link drops.
- A session that ends while the cap is out of reach no longer leaves its LED lit: HA links
  it once more when it is back (during the wait for the button, at least 20 s) and
  switches the LED off.
- The cat mode switch tells why the last session ended (time up, stopped, trapped, tipped
  over, car out of range, error) and when.
- One adapter for both: the car goes first. A cap relink after the session stops when the
  car connects, and the cap doesn't connect while the car is connecting (that made car
  connects fail with "Not connected" or incomplete services).
- Diagnostics download: state, which adapter or proxy hears the car and the cap, and the
  last 150 events with times.

### Polski
- Opcjonalny kapsel Żabka Triki na aucie ([opis](docs/home-assistant.pl.md#triki-na-aucie-opcjonalnie)):
  jego przycisk włącza tryb kot (w trakcie dioda wolno miga, naciśnięcie kończy), po
  zderzeniu ze ścianą auto cofa i skręca (mocniej po kolejnych uderzeniach), silnik staje,
  gdy auto się przewróci, a bateria kapsla jest mierzona po każdej sesji.
- Encje Triki: czuwa, stan, bateria, zdarzenia przycisku i uderzeń, zderzenia,
  najmocniejsze zderzenie, szczyty powyżej 2 g oraz ustawienia przycisku, ucieczki i progu.
  Stan pokazuje sygnał, kiedy kapsel był ostatnio słyszany i ostatnie wybudzenie, żeby
  sprawdzić zasięg i ogniwo, gdy przycisk nie działa.
- Po sesji kapsel zostaje połączony jeszcze 2 min (do ustawienia, dioda krótko błyska):
  naciśnięcie wtedy od razu włącza kota znowu. Naciśnięcie tuż po zaśnięciu kapsla już nie
  ginie.
- Wykrywanie utknięcia: gdy auto pcha, a się nie rusza (wolny wjazd w ścianę, zaklinowanie;
  rusza i nie nabiera prędkości albo skręca i się nie obraca), ucieka w przeciwną stronę,
  dłużej niż po zderzeniu. Nowe, może wymagać strojenia.
- Zerwane połączenie z autem w trakcie sesji (słaby sygnał) nie kończy od razu trybu kot:
  HA łączy się ponownie przez 15 s, przez adapter albo proxy, który teraz słyszy auto
  najlepiej. Stan liczy zerwania.
- Uwięzione (pod kanapą): po 8 ucieczkach z rzędu bez skutku (do ustawienia, 0 = bez
  limitu) tryb kot się kończy ze zdarzeniem `trapped`, zamiast próbować w nieskończoność.
- Kapsel może znikać w trakcie sesji: tryb kot jeździ dalej bez niego (poza zasięgiem,
  ustały strumień) i bierze go z powrotem, gdy tylko się ogłosi, przez całą sesję. Sesja
  włączona z HA przy śpiącym kapslu dołącza go po naciśnięciu. Dioda nie przestaje już migać
  na dobre po kilku nieudanych zapisach; stan liczy zerwania połączenia.
- Sesja, która kończy się, gdy kapsel jest poza zasięgiem, nie zostawia już zapalonej
  diody: HA łączy go jeszcze raz, gdy wróci (w czasie czekania na przycisk, co najmniej
  20 s), i gasi diodę.
- Przełącznik trybu kot mówi, dlaczego ostatnia sesja się skończyła (minął czas,
  zatrzymany, uwięzione, przewrócone, auto poza zasięgiem, błąd) i kiedy.
- Jeden adapter dla obu: auto ma pierwszeństwo. Łączenie kapsla po sesji przerywa się, gdy
  łączy się auto, a kapsel nie łączy się, póki łączy się auto (przez to łączenie auta
  kończyło się „Not connected” albo niepełną listą usług).
- Pobieranie diagnostyki: stan, który adapter albo proxy słyszy auto i kapsel, oraz 150
  ostatnich zdarzeń z godzinami.

## 1.1.1 — 2026-11-25

Home Assistant only; the Switch app is unchanged (still 1.1.0).

### English
- Fixed: after a failed connection HA could no longer reach the car until it was restarted
  ("Characteristic …9601 was not found!" in the log). An incomplete GATT service list got
  cached, and a failure right after connecting left the module connected to HA, so it stopped
  advertising. Now the cache is cleared and the car is always released, and the integration
  tries once more with a fresh service discovery.

### Polski
- Naprawione: po nieudanym połączeniu HA nie mógł się już połączyć z autem aż do restartu
  („Characteristic …9601 was not found!” w logu). Niepełna lista usług GATT trafiała do
  cache, a błąd tuż po połączeniu zostawiał moduł połączony z HA, więc przestawał się
  ogłaszać. Teraz cache jest czyszczony, auto zawsze zwalniane, a integracja próbuje jeszcze
  raz ze świeżym odczytem usług.

## 1.1.0 — 2026-11-23

### English
- The Switch app speaks English: English is the default for new installs, ZL on the car list
  switches between English and Polish, and the choice is saved as `lang` in `config.json`.
  Existing configs (from 1.0.0) stay Polish until you press ZL.
- `GET /status` keeps the same `state` values in both languages.
- English documentation: [README.md](README.md), [docs/switch.md](docs/switch.md),
  [docs/home-assistant.md](docs/home-assistant.md), [docs/protocol.md](docs/protocol.md).
  The Polish versions moved to `*.pl.md`.
- Bilingual contributing guide, issue templates and release notes.

### Polski
- Aplikacja na Switcha mówi po angielsku: nowe instalacje startują po angielsku, ZL na liście
  aut przełącza angielski i polski, a wybór zapisuje się jako `lang` w `config.json`.
  Istniejące konfiguracje (z 1.0.0) zostają po polsku, dopóki nie naciśniesz ZL.
- `GET /status` zwraca te same wartości `state` w obu językach.
- Dokumentacja po angielsku. Polskie wersje są teraz w plikach `*.pl.md`
  ([README.pl.md](README.pl.md)).
- Dwujęzyczne CONTRIBUTING, szablony zgłoszeń i opis wydania.

## 1.0.0 — 2026-11-23

Pierwsze wydanie. Przetestowane na module Marvel 2026 (`QCAR-B5FDA2`), Switchu z HOS 20.5.0
i Atmosphère 1.10.0 oraz Home Assistancie OS z wbudowanym Bluetooth.

### Switch (`shellrc.nro`)
- Wyszukiwanie aut surowym skanem BLE (systemowe skany ich nie widzą) i automatyczne
  łączenie z ostatnim autem, ok. 1 s od znalezienia.
- Płynny gaz na lewej gałce (od progu ruszania do limitu biegu), ZR/ZL pełny gaz i wsteczny,
  4 biegi (40/60/80/100%), boost na B, światła na A, kalibracja progu ruszania.
- Pomoc przy skręcie przy wolnej jeździe.
- Ramka co 10 ms z osobnego wątku. Bateria na ekranie z ostrzeżeniem ≤ 15%.
- Bezpieczeństwo: start zawsze od ramki neutralnej; HOME, uśpienie, odpięcie pada i zerwanie
  połączenia zatrzymują auto; samo łączy się ponownie.
- Tryb kot: losowa, wolna jazda (domyślnie 2 min, 20–60%), przerywana ruchem pada.
- Opcjonalnie (domyślnie wyłączone) API HTTP i czuwanie z pomiarem baterii.
- Nowy wygląd: wskaźnik gazu z zerem pośrodku, pasek stanu w kolorze połączenia, ikona.

### Home Assistant (`custom_components/shell_rc`)
- Wykrywanie auta przez Bluetooth HA, bez Switcha.
- Tryb kot (przełącznik, czas i zakres prędkości), Stop, bateria (pomiar co 30 min
  i na żądanie), widoczność i ostatnio widziane, stan, światła.

### Projekt
- Licencja MIT, dokumentacja dla nowych użytkowników (`docs/switch.md`,
  `docs/home-assistant.md`, `docs/protocol.md`), szablony zgłoszeń, CI z wydaniami.

### Znane ograniczenia
- Moduł przyjmuje jedno połączenie naraz (Switch albo HA).
- Bateria w czuwaniu spada o ~4% na godzinę, więc wystarcza mniej więcej na dobę.
- Moduł nie raportuje oporu silnika: wykrywanie zderzeń jest niemożliwe.
