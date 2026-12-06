# Home Assistant: integracja `shell_rc`

[English](home-assistant.md) | **Polski**

Home Assistant łączy się z autem przez własny Bluetooth (wbudowany albo proxy ESPHome).
Switch nie jest do tego potrzebny. Integracja daje tryb kot (auto jeździ samo, losowo
i wolno) oraz pilnuje baterii.

Wymagania: Home Assistant 2025.2 lub nowszy z działającą integracją Bluetooth.

## Instalacja

**Z wydania:** rozpakuj `shell_rc-ha.zip` (zakładka Releases) do `/config/custom_components/`,
żeby powstał katalog `/config/custom_components/shell_rc/`. Zrestartuj HA.

**Przez HACS:** HACS → menu ⋮ → Własne repozytoria → adres tego repo, kategoria
„Integration”. Potem pobierz „Shell RC” i zrestartuj HA.

**Z repo przez SSH** (dodatek „Terminal & SSH”): `make deploy-ha HA=adres-ha`.

Potem włącz auto: HA sam je wykryje (Ustawienia → Urządzenia i usługi → „Wykryto”), kliknij
„Skonfiguruj”. Możesz też dodać je ręcznie: Dodaj integrację → „Shell RC”. Auto rozpoznawane
jest po danych producenta w ogłoszeniu Bluetooth (firma `0x5254`, dane `00 3c`).

## Encje

| encja | co robi |
|---|---|
| **Tryb kot** (przełącznik) | łączy się, jeździ losowo, po czasie sam się wyłącza i rozłącza; atrybuty: pozostałe sekundy, **Powód zakończenia** (minął czas, zatrzymany, uwięzione, przewrócone, auto poza zasięgiem, błąd) i kiedy |
| Czas trybu kot, prędkość min / max | suwaki: domyślnie 120 s i 20–60% (pamiętane po restarcie) |
| **Stop** (przycisk) | natychmiast kończy tryb kot |
| **Bateria** (%) | ostatni odczyt (pamiętany po restarcie) |
| Sprawdź baterię (przycisk) | łączy się na chwilę i czyta baterię |
| Pomiar baterii (czas) | kiedy był ostatni odczyt |
| **Widoczne** | czy auto się ogłasza (włączone i w zasięgu) w ostatnich 2 minutach |
| Ostatnio widziane (czas) | ostatnie ogłoszenie, z dokładnością do minuty |
| Stan | czeka / łączenie / tryb kot / pomiar baterii / niedostępne / błąd (z atrybutem `last_error`) |
| Światła | czy światła mają być włączone w trakcie jazdy |
| Połączone, Siła sygnału | diagnostyka (siła sygnału domyślnie wyłączona) |

**Opcje:** co ile minut sprawdzać baterię (domyślnie 30, `0` = wyłączone). Pomiar odbywa
się tylko wtedy, gdy auto jest widoczne. Trwa od 1 do 75 s, potem integracja się rozłącza.

Poza sesjami integracja jest **rozłączona**, więc „Połączone: nie” to normalny stan. Moduł
przyjmuje jedno połączenie naraz: kiedy jeździsz Switchem, HA pokaże „Niedostępne” albo
„Błąd” i spróbuje znowu przy następnej okazji. Nic złego się nie dzieje.

## Bateria w czuwaniu

Włączony moduł traci około **4% na godzinę**, więc wytrzymuje mniej więcej dobę (zmierzone
na module Marvel 2026 z pomiarem co 30 minut). Historia encji **Bateria** i **Widoczne**
pokaże to u Ciebie. Odczyty w trakcie jazdy bywają zaniżone (spadek napięcia pod obciążeniem).
Wiarygodne są odczyty w spoczynku.

## Triki na aucie (opcjonalnie)

Kapsel **Żabka Triki** (czujnik ruchu z gier Żappki, w środku CR2032) przyklejony płasko
do dachu auta daje trybowi kot zmysł dotyku:

- **Jego przycisk włącza tryb kot.** Śpiący kapsel ogłasza się dopiero po naciśnięciu, więc
  HA traktuje „ogłoszenia po ciszy” jako naciśnięcie. W trakcie trybu kot dioda wolno miga,
  a naciśnięcie kończy sesję. Po sesji HA jeszcze 2 min trzyma kapsel (dioda błyska krótko
  co 4 s): naciśnięcie wtedy od razu włącza kota znowu.
- **Zderzenie ze ścianą:** auto hamuje, cofa ze skrętem i odjeżdża w drugą stronę. Kolejne
  uderzenie w ciągu 6 s znaczy, że skręt był za słaby: następna ucieczka jest dłuższa
  i szybsza (3 poziomy).
- **Utknięcie:** auto pcha (np. ścianę, w którą wjechało za wolno na zderzenie), a się nie
  rusza: ruszyło i po 0,4 s nie nabrało prędkości albo skręca i się nie obraca. Wtedy
  ucieczka w przeciwną stronę, od razu dłuższa niż po zwykłym zderzeniu. Wykrywanie jest nowe i może wymagać
  strojenia (dane w atrybutach „Szczyty powyżej 2 g”).
- **Uwięzione** (np. pod kanapą): 8 ucieczek z rzędu, z których żadna nie dała 6 s
  swobodnej jazdy, kończy tryb kot (zdarzenie `trapped`, np. do powiadomienia). Kapsel
  czeka potem na przycisk, więc po wyciągnięciu auta wystarczy go nacisnąć.
- **Przewrócone albo spada:** silnik staje od razu; po 10 s na boku sesja się kończy.
- **Bateria** kapsla, mierzona w spoczynku po każdej sesji.

Ustawienie: naciśnij kapsel, potem w aucie *Konfiguruj* → **Triki na aucie** → wybierz go.
Nie dodawaj tego samego kapsla do integracji
[Żabka Triki](https://github.com/elenium3/ha-triki): trzymałaby go połączonego.

| encja (urządzenie „Triki”) | co robi |
|---|---|
| Czuwa | kapsel się ogłasza albo jest połączony (śpi ~3 min po naciśnięciu albo sesji) |
| Stan | śpi / czuwa / czeka na przycisk / łączenie / mierzy (atrybuty: ostatni błąd, sygnał RSSI, ostatnio słyszany, ostatnie wybudzenie) |
| Bateria (%) | w spoczynku po każdej sesji; wymień ogniwo poniżej ~30% (słabe potrafi zawiesić kapsel) |
| Przycisk (zdarzenie) | `wake` (naciśnięcie obudziło kapsel), `press` (w trakcie trybu kot albo czekania) |
| Uderzenie (zdarzenie) | `wall` (`force_g`, `vector`), `stuck` (`direction`), `trapped` (`escapes`), `tipped`, `upright` |
| Zderzenia, Utknięcia, Najmocniejsze zderzenie | z bieżącej albo ostatniej sesji |
| Przycisk steruje trybem kot | włączone: naciśnięcie włącza tryb kot, naciśnięcie w trakcie go kończy |
| Ucieczka po zderzeniu i utknięciu | wyłączone: zderzenia i utknięcia są tylko liczone |
| Czekanie na przycisk po sesji | domyślnie 2 min, 0 = puszcza kapsel od razu |
| Próby ucieczki przed poddaniem się | domyślnie 8, 0 = bez limitu |
| Próg zderzenia | domyślnie 4,5 g: przyspieszenie w poziomie, od którego liczy się uderzenie |
| Szczyty powyżej 2 g | diagnostyka: każdy szczyt w sesji i poziomy uczone przez wykrywanie utknięcia, do strojenia |

Ograniczenia (firmware 3.2.1-A): budzi tylko przycisk, ruch nie. Przez ~3 min po
obudzeniu albo po puszczeniu kapsla (koniec czekania na przycisk) kapsel się ogłasza, więc
drugiego naciśnięcia w tym czasie nie widać. HA łączy się z autem dopiero na sesję (żeby
Switch mógł nim jeździć w pozostałym czasie), więc po naciśnięciu auto musi być włączone
i w zasięgu; połączenie trwa 1–3 s.
Bez kapsla tryb kot jeździ jak dawniej, bez wykrywania zderzeń, i dołącza go, gdy tylko
kapsel się ogłosi: po zgubieniu zasięgu (powrót w zasięg) albo gdy sesja ruszyła z HA przy
śpiącym kapslu (wtedy wystarczy go nacisnąć; auto staje na 1 s, żeby kapsel się
skalibrował). To naciśnięcie dołącza kapsel, nie kończy sesji.

Przycisk nic nie robi? Sprawdź po kolei:

1. Po sesji naciskaj, póki dioda błyska (czeka na przycisk). Później **Czuwa** musi być
   wyłączone przed naciśnięciem: zaraz po ustawieniu (kapsel naciśnięty, żeby pojawił się na
   liście) i po czekaniu odczekaj ~3 min, aż zgaśnie.
2. Po naciśnięciu atrybut **Ostatnie wybudzenie** w *Stan* powinien pokazać tę chwilę.
   Jeśli nie, HA nie słyszy kapsla: **Sygnał (RSSI)** słabszy niż ok. -90 dBm albo
   **Ostatnio słyszany** sprzed wielu minut znaczy za daleko od adaptera albo proxy
   Bluetooth (pomaga proxy ESPHome bliżej) albo słabe ogniwo (CR2032 poniżej ~2,8 V).
3. Wybudzenie jest, a auto nie rusza: zobacz *Stan* auta (auto włączone i w zasięgu?)
   i czy ten kapsel nie jest też w integracji Żabka Triki.
4. Dioda świeci ciągle albo przestała migać w trakcie sesji: połączenie z kapslem padło
   (zapalona zostaje zapalona, aż HA znowu połączy kapsel albo ten zaśnie, ~3 min).
   Atrybuty **Zerwania połączenia** i **Ostatni błąd** w *Stan* mówią, czy połączenie
   padło. Auto jeździ wtedy dalej bez kapsla, a HA łączy się znowu, gdy tylko kapsel się
   ogłosi; jeśli sesja w międzyczasie się skończyła, HA i tak połączy kapsel, gdy wróci w
   zasięg (w czasie czekania na przycisk, co najmniej 20 s), i zgasi diodę. Częste
   zerwania to zwykle słabe ogniwo albo zasięg; kapsel poza zasięgiem dłużej niż ~3 min
   zaśnie i wróci po naciśnięciu.
5. Auto stoi, a dioda nie miga: czy tryb kot jeszcze trwa? Przełącznik **Tryb kot** sam
   się wyłącza na końcu, a jego atrybut **Powód zakończenia** mówi dlaczego (minął czas,
   zatrzymany, uwięzione, przewrócone, auto poza zasięgiem). Auto poza zasięgiem: zobacz
   *Stan* auta (`link_drops`, ostatni błąd). Auto i kapsel jeżdżą razem, więc daleki pokój
   zwykle zabiera oba; pomaga proxy Bluetooth w tym pokoju.
6. Dalej niejasne: *Ustawienia → Urządzenia i usługi → Shell RC → ⋮ → Pobierz diagnostykę*.
   Plik ma stan auta i kapsla, który adapter albo proxy je słyszy (sygnał, jak dawno) i 150
   ostatnich zdarzeń (połączenia, zerwania, błędy, start i koniec sesji) z godzinami. Są w
   nim adresy Bluetooth auta, kapsla i twoich adapterów, nic więcej z twojej sieci.

Tylko jeden adapter Bluetooth (w diagnostyce: jeden skaner; w logu: „1 scanner(s)
registered”)? Naraz skanuje, steruje autem i odbiera strumień kapsla, a łączenie auta obok
łączenia kapsla się nie udaje („Not connected”, niepełna lista usług, „No backend with an
available connection slot”). Auto ma pierwszeństwo (kapsel czeka, aż auto się połączy),
ale najbardziej pomaga proxy Bluetooth ESPHome (ESP32) blisko miejsca, gdzie auto jeździ.
Pomiary i projekt: [triki-wyniki.md](research/triki-wyniki.md),
[triki-integracja.md](research/triki-integracja.md).

## Automatyzacje

Kot pacnął czujnik drgań (np. Aqara Vibration Sensor na drapaku):

```yaml
automation:
  - alias: "Kot się bawi - auto rusza"
    triggers:
      - trigger: state
        entity_id: binary_sensor.drapak_wibracja
        to: "on"
    conditions:
      - condition: state
        entity_id: binary_sensor.qcar_xxxxxx_widoczne
        state: "on"
      - condition: state
        entity_id: switch.qcar_xxxxxx_tryb_kot
        state: "off"
    actions:
      - action: switch.turn_on
        target:
          entity_id: switch.qcar_xxxxxx_tryb_kot
    mode: single
```

Słaba bateria:

```yaml
automation:
  - alias: "Autko - słaba bateria"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.qcar_xxxxxx_bateria
        below: 20
    actions:
      - action: notify.notify
        data:
          message: "Autko ma {{ states('sensor.qcar_xxxxxx_bateria') }}% baterii"
```

Auto uwięzione (z Triki):

```yaml
automation:
  - alias: "Autko utknęło"
    triggers:
      - trigger: state
        entity_id: event.triki_uderzenie
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.event_type == 'trapped' }}"
    actions:
      - action: notify.notify
        data:
          message: "Autko utknęło (pewnie pod kanapą) i przestało jeździć"
```

Identyfikatory encji zależą od nazwy auta i języka HA. Sprawdź je w ustawieniach urządzenia.

## Zasięg i problemy

- **„Widoczne: nie”, choć auto jest włączone:** HA nie słyszy ogłoszeń. Przenieś auto
  bliżej albo postaw w tym pokoju proxy Bluetooth (ESP32 z ESPHome,
  `bluetooth_proxy: active: true`). HA sam wybierze adapter z lepszym sygnałem. Około −80 dBm
  to granica.
- **Stan „Niedostępne” / „Błąd” przy starcie trybu kot:** auto jest połączone z innym
  urządzeniem (Switch, telefon), wyłączone albo poza zasięgiem.
- **Sesja się urywa:** słaby sygnał albo słaba bateria (poniżej ~15% moduł zrywa łącze).
  Gdy połączenie padnie w trakcie sesji, auto staje (jego watchdog), a HA łączy się ponownie
  przez 15 s, przez ten adapter albo proxy, który teraz słyszy je najlepiej; atrybut
  `link_drops` w *Stan* to liczy. Dopiero gdy się nie uda, tryb kot się kończy
  („Nieosiągalne”).
- **„Characteristic … was not found” w logu:** auto zwróciło niepełną listę usług. Od 1.1.1
  integracja sama czyści cache i próbuje ponownie; wcześniej pomagał tylko restart HA.

Logi: Ustawienia → System → Dzienniki, filtr `shell_rc`.
