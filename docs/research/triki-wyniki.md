# Triki — wyniki na sprzęcie (2026-12-05)

Kapsel Żabka Triki, firmware **3.2.1-A**, bateria 25–26% w trakcie testów.
Windows 11, `research/triki_probe.py` (bleak 3.1.0), Triki niesparowany, telefon z Żappką
wyłączony. Do Triki zapisywane były wyłącznie START (`20 10 00 d0 07 68 00 03`, 104 Hz)
i STOP (`20 00 00 00 00 00 00`). Plan i pytania: [triki-plan.md](triki-plan.md).

Przebiegi: 4× `adv` (240 s, 360 s, 150 s, 480 s), 2× `session` na stole (przycisk + stuknięcia
dołem; uderzenia bokiem), `idle`, 2× `session` z Triki przyklejonym płasko do auta
(wjazdy w ścianę; sama jazda bez uderzeń), `session` 240 s bez ruchu (długi strumień),
2× `session` przy 208 Hz (wjazdy w ścianę; sama jazda bez uderzeń).

## Ogłoszenie

- Nazwa `Triki <10 cyfr>` (numer stały), dane producenta `0xFF00: a0 0a`, w pakiecie
  UUID `00000001-0000-1000-8000-00805f9b34fb` (nie NUS). TX power brak.
- Windows zgłasza ~7 raportów/s (894 w 132 s; ogłoszenia i scan response razem).
- Treść ogłoszenia **nigdy się nie zmieniła**: ani po przycisku, ani po ruchu, ani po sesji.
- Uwaga na Windows: dwa razy, dokładnie 60 s po zaśnięciu, przyszedł pojedynczy „duch”
  z RSSI −127 (stary wpis z cache). Takich raportów nie liczyć jako obudzenia.

## Odpowiedzi na pytania 1–7

**1. Czy zasypia, gdy leży? — Tak: ~180 s po obudzeniu, bez względu na ruch.**

| przebieg | co go obudziło | ruch później | ostatnie ogłoszenie |
|---|---|---|---|
| `adv` 4 | przycisk (14,3 s po starcie; wcześniej spał) | potrząśnięcie 150 s po przycisku | **180,9 s** po przycisku, 31 s po potrząśnięciu |
| `adv` 2 | przycisk | potrząśnięcie 50 s po przycisku | **181 s** po przycisku (131 s po potrząśnięciu) |
| `adv` 1 | przycisk w czasie skanu przed startem (godzina nieznana) | odłożenie na stół | 132,3 s po starcie skryptu |
| po sesji | rozłączenie | brak | **177 s** po rozłączeniu |

Licznik ~180 s startuje od przycisku (i od połączenia albo rozłączenia, pkt 5–6), a ruch
**go nie przedłuża**: w przebiegu 4 potrząśnięcie 30 s przed końcem licznika niczego nie zmieniło.

**2. Czy przycisk budzi? — Tak. Treść ogłoszenia się nie zmienia.**
Za każdym razem: po 18,4 s snu (przebieg 1), po ~1 min (przebieg 4: 14 s ciszy od startu,
potem przycisk) i przed sesjami, także po ~6 min snu.
Po obudzeniu nazwa, dane producenta i UUID są te same co przed snem, więc HA **nie odróżni**
„obudzony przyciskiem” od „jeszcze nie zasnął”. Śpiącego Triki budzi jednak tylko przycisk
(pkt 3), więc pojawienie się ogłoszeń po ciszy oznacza przycisk.

**3. Czy budzi go ruch? — Nie.**
Dwie próby (przebieg 2 i 4): potrząsanie kilka sekund bez przycisku, za każdym razem
kilka–kilkadziesiąt sekund po zaśnięciu. W obu zero prawdziwych ogłoszeń do końca przebiegu (~4,7 i ~4,5 min),
tylko „duch” −127. **Ważne dla auta:** ruch ani nie budzi Triki, ani nie przedłuża czuwania.
Bez połączenia zaśnie po ~3 min także w jadącym aucie.

**4. Bateria i wersja — są.**
GATT (9 charakterystyk): Generic Access (`2a00`, `2a01`, `2a04`, `2aa6`), NUS
(`…0002` write / write-without-response, `…0003` notify, `…0004` read/write),
Battery `2a19` (read + **notify**) = 26%, Device Information tylko `2a26` (firmware)
= `3.2.1-A`. Brak modelu, producenta, wersji hw/sw.
Połączenie 1,1–1,8 s (od znalezienia), MTU 247.

**5. STOP i co po rozłączeniu.**
- Przed START po subskrypcji: 0 powiadomień przez 5 s.
- Pierwsza ramka 47–187 ms po START.
- **STOP działa:** po komendzie doszło jeszcze do 8 powiadomień, wszystkie w ciągu 15–47 ms
  (były już w drodze), potem cisza.
- Po rozłączeniu Triki ogłasza się znowu po **3,0–3,2 s** (5 sesji).
- Zasypia **~177 s po rozłączeniu** (Triki nieruszany), czyli tym samym licznikiem ~180 s
  co w pkt 1.

**6. Połączony bez strumienia — sam zrywa po ~3 min. Ze strumieniem nie.**
Połączenie bez START: Triki zerwał je po **183,8 s** od połączenia i od razu zasnął
(0 ogłoszeń przez kolejne 60 s). Ten sam licznik ~180 s co w pkt 1 i 5.
Ze strumieniem połączenie trzyma się: **240 s** bez przerwy (Triki nieruszany, 25 557 ramek,
równe ~2400 powiadomień na każde 30 s, także po 180 s). W czasie strumienia Triki
nie zrywa łącza.

**7. Siła uderzeń.** Szczegóły niżej. W skrócie: przy 208 Hz zderzenie ze ścianą to
**7,5–17,8 g w poziomie, 3–14 ramek powyżej 2 g**, a sama ostra jazda **≤2,9 g w poziomie**.
Przy 104 Hz szczyty były niższe (2–13 g) i często w jednej ramce.

## Strumień

- **~107 Hz** w każdej sesji (3192 ramki / 30 s, 9570 / 90 s, 25 557 / 240 s), bez przerw.
- **208 Hz:** START `20 10 00 d0 07 d0 00 03` daje ~210–213 Hz (18 881 i 19 140 ramek / 90 s),
  bez przerw.
  Wszystkie powiadomienia mają wtedy 20 B (przy 104 Hz 20/20/16 B).
- Powiadomienia 20 + 20 + 16 B (4 ramki po 14 B w 3 powiadomieniach, ramki rozcięte między
  powiadomieniami). Parser musi sklejać bufor, nie zakładać ramki na powiadomienie.
- Śmieci na starcie: na stole tylko **pierwsze 4 ramki** (żyroskop 23–170 °/s w spoczynku).
  Pomijanie 20 ramek (~190 ms) jest bezpieczne.
- Spoczynek płasko: |a| = 1,004 g (oś Z w górę), żyroskop ≤2,2 °/s na oś.
- Przycisk w strumieniu: 4 naciśnięcia = 4 zbocza w bajcie 1 (`22 01`), każde ~0,2 s
  (88 ramek z bitem przycisku łącznie).
- Nasycenie: akcelerometr ±16 g ani razu (max 12,7 g na osi przy 104 Hz, 14,7 g przy 208 Hz). Żyroskop ±2000 °/s
  w 2 ramkach przy stukaniu o stół. Przy zderzeniach auta oś Z max 888 °/s, moduł
  wektora (3 osie) max 1069 °/s.

## Uderzenia (pytanie 7)

Wartości z logów, po pominięciu 20 ramek startowych. „Poziomo” = √(ax² + ay²),
Triki leżał płasko (Z pionowo).

| test | poziomo (XY) | pionowo (Z − 1 g) | czas trwania | uwagi |
|---|---|---|---|---|
| stukanie dołem o stół | nie liczone | do 6,5 g | | uderzenie pionowe, jak upadek; moduł a 5,4–12,7 g |
| pchnięcie bokiem w przeszkodę, na stole (~5 pchnięć, 3 wyraźne) | **3,6 / 8,0 / 9,9 g** | 0,6–1,0 g | 4–12 ramek | obrót wokół Z do 1777 °/s |
| wjazdy autem w ścianę (90 s, od wolnych do szybkich) | **14 skoków 2,0–13,2 g**, 12 z nich > 3 g | do 5,5 g | 1–6 ramek | pierwsze cztery 4,7–6,1 g, najmocniejsze 9,8–13,2 g |
| sama jazda autem, bez uderzeń (60 s) | **≤2,6 g** (tylko 3 ramki > 2 g, 0 > 3 g) | ≤3,6 g | | ostre ruszanie, hamowanie, skręty |
| **208 Hz:** wjazdy autem w ścianę (7 wjazdów + kilka otarć) | **7 skoków 7,5–17,8 g** | do 11 g | 3–14 ramek > 2 g (14–67 ms) | kolejno 7,5 / 15,1 / 14,4 / 17,8 / 14,9 / 11,8 / 13,9 g |
| **208 Hz:** jazda między wjazdami | **≤1,6 g**, jeden skok 2,2 g | ≤2,6 g | | skok 2,2 g z 4,3 g w pionie: podskok albo otarcie |
| **208 Hz:** sama jazda, bez uderzeń (90 s) | **≤2,9 g** (10 ramek > 2 g, 0 > 3 g) | do 5,5 g | | ostre ruszanie, hamowanie, skręty; szczyt 2,9 g razem z 6,5 g w pionie (przejazd przez próg) |

Wnioski do wykrywania zderzeń:
- **Liczyć tylko poziom (XY).** Moduł a z trzech osi myli: sama jazda dała do 5,0 g przez
  skoki w pionie (podskoki auta), więcej niż słabe zderzenia.
- **Używać 208 Hz.** Przy 104 Hz zderzenie to często jedna ramka, a szczyt bywa zaniżony
  (średnia z 3 ramek spada do 0,8–5,0 g). Przy 208 Hz zderzenie ma 3–14 ramek powyżej 2 g
  i szczyty 7,5–17,8 g. Wszystkie 7 wjazdów (liczonych przez kierowcę) dało skok > 7 g,
  a 90 s samej ostrej jazdy nie przekroczyło 2,9 g.
- **Próg w poziomie przy 208 Hz: ~4–5 g.** Sama jazda max 2,9 g, najsłabszy wjazd 7,5 g,
  więc próg 4–5 g ma zapas w obie strony. Próg 3 g też by przeszedł (0 ramek > 3 g w jeździe),
  ale tylko o 0,1 g. Podskoki dają duże skoki w pionie (do 6,5 g) przy ≤2,9 g w poziomie,
  dlatego moduł z trzech osi się nie nadaje.
- Przy 104 Hz sama ostra jazda dała max 2,6 g, a wjazdy 12 skoków > 3 g (liczby wjazdów
  wtedy nie notowaliśmy, wolne wjazdy 4,7–6,1 g). Tam próg 3 g miałby zapas tylko 0,4 g.
- Otarcia i lekkie puknięcia (2,0–2,3 g) są nie do odróżnienia od jazdy samym progiem.
  Dla kota to zaleta: liczą się prawdziwe wjazdy w ścianę.
- Zmiana prędkości w ~93 ms (całka XY, 104 Hz): zderzenia 0,43–1,37 m/s, sama jazda do
  0,72 m/s (ostry start). Sama w sobie nie rozdziela, ale może potwierdzać próg.
- Kierunek: 12 z 14 skoków miało dodatnie X, dwa z najmocniejszych (10,8 i 13,2 g) ujemne X
  (odbicie albo uderzenie tyłem). Kierunek siły mówi, w którą stronę uciekać.

## Wnioski dla trybu kot

- **Przycisk jako wyzwalacz bez stałego połączenia: tak, pośrednio.** Śpiącego Triki budzi
  tylko przycisk, a obudzony ogłasza się ~180 s. HA może traktować pojawienie się ogłoszeń
  po ciszy jako „naciśnięto” (encja zdarzenia, np. start kota). Zastrzeżenie: w ciągu ~3 min
  po poprzednim przycisku albo po sesji Triki jeszcze się ogłasza, więc kolejnego
  naciśnięcia wtedy nie widać. W trakcie sesji przycisk widać pewnie w strumieniu.
- **Triki nie musi być połączony cały czas, ale sesja musi ruszyć w ciągu ~3 min od
  przycisku** (albo trzeba nacisnąć go znowu). Ruch nie podtrzymuje czuwania, więc Triki
  na jadącym aucie bez połączenia też zaśnie.
- **Sesja:** połączyć, od razu START, na końcu STOP i rozłączyć. Strumień trzyma połączenie
  (240 s sprawdzone), bez strumienia Triki zerwie je po ~3 min.
- **Bez zabawy Triki śpi sam** ~180 s po przycisku albo rozłączeniu. HA nie musi niczego
  robić, żeby go uśpić.
- **Bateria:** sesja może czytać `2a19` przy połączeniu (jest też notify).
- **Skręt po zderzeniu ma rosnąć.** Każde zderzenie daje kierunek (znak i proporcja ax/ay)
  i siłę. Kolejne uderzenie w podobnym kierunku z podobną siłą znaczy, że poprzedni skręt
  był za słaby: następny wykonać mocniej (dłuższy skręt albo większa zmiana kierunku),
  a po udanym odjeździe wrócić do zwykłego. Tryb kot jeździ na 40–60% mocy silnika,
  więc skręca słabiej niż przy 100% i ta eskalacja będzie potrzebna częściej.

## Do sprawdzenia

- Strumień dłuższy niż 4 min (sprawdzone 240 s) i strumień w ruchu dłużej niż 90 s.
- **Wjazdy w ścianę przy mocy trybu kot (40–60%).** Wszystkie pomiary zderzeń były przy
  ręcznej jeździe, prędkości nie mierzyliśmy. Przy 40–60% skoki będą słabsze. Trzeba
  sprawdzić, czy wolne wjazdy nadal przekraczają próg 4–5 g (przy 104 Hz wolne wjazdy dały
  4,7–6,1 g, więc zapas może się skończyć).
- Kierunek siły przy wjazdach przodem, bokiem i tyłem (do rozróżniania, w którą stronę uciekać).
- `triki_probe.py` wypisuje na bieżąco tylko nowy rekord „impact peak”, słabsze uderzenia
  są tylko w logu. Przy pierwszym ogłoszeniu wypisuje też fałszywe „advert content changed”
  (scan response bez UUID).
