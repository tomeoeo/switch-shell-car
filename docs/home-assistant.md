# Home Assistant: the `shell_rc` integration

**English** | [Polski](home-assistant.pl.md)

Home Assistant connects to the car over its own Bluetooth (built-in or an ESPHome proxy).
The Switch is not needed. The integration provides cat mode (the car drives by itself,
randomly and slowly) and keeps an eye on the battery.

Requirements: Home Assistant 2025.2 or newer with a working Bluetooth integration.

## Installation

**From a release:** unzip `shell_rc-ha.zip` (Releases tab) into `/config/custom_components/`
so that you get `/config/custom_components/shell_rc/`. Restart HA.

**With HACS:** HACS → ⋮ menu → Custom repositories → this repository's URL, category
"Integration". Then download "Shell RC" and restart HA.

**From the repository over SSH** (the "Terminal & SSH" add-on): `make deploy-ha HA=ha-address`.

Then switch the car on: HA discovers it by itself (Settings → Devices & services →
"Discovered"), click "Configure". You can also add it manually: Add integration →
"Shell RC". The car is recognized by the manufacturer data in its Bluetooth advertisement
(company `0x5254`, data `00 3c`).

## Entities

| entity | what it does |
|---|---|
| **Cat mode** (switch) | connects, drives randomly, turns itself off and disconnects when the time is up; attributes: seconds left, **End reason** (time up, stopped, trapped, tipped over, car out of range, error) and when |
| Cat mode duration, minimum / maximum speed | sliders: 120 s and 20–60% by default (kept across restarts) |
| **Stop** (button) | ends cat mode immediately |
| **Battery** (%) | last reading (kept across restarts) |
| Check battery (button) | connects briefly and reads the battery |
| Battery checked (timestamp) | when the last reading was taken |
| **Visible** | whether the car advertised (on and in range) in the last 2 minutes |
| Last seen (timestamp) | the last advertisement, to the minute |
| Status | idle / connecting / cat mode / checking battery / unreachable / error (with a `last_error` attribute) |
| Lights | whether the lights are on while driving |
| Connected, Signal strength | diagnostics (signal strength is disabled by default) |

**Options:** how often to check the battery, in minutes (30 by default, `0` = off). A check
only happens while the car is visible. It takes 1 to 75 s, then the integration disconnects.

Outside of sessions the integration is **disconnected**, so "Connected: off" is normal. The
module accepts one connection at a time: while you drive with the Switch, HA shows
"Unreachable" or "Error" and tries again next time. Nothing bad happens.

## Battery in standby

A switched-on module loses about **4% per hour**, so it lasts roughly a day (measured on a
Marvel 2026 module with a check every 30 minutes). The history of the **Battery** and
**Visible** entities will show it for your car. Readings taken while driving can be low
(voltage sag under load). Readings at rest are the reliable ones.

## Triki on the car (optional)

A Żabka **Triki** cap (the motion sensor from the Żappka games, a CR2032 inside) glued flat
to the car's roof gives cat mode a sense of touch:

- **Its button starts cat mode.** A sleeping cap advertises only after a press, so HA
  takes "adverts again after silence" as the press. During cat mode the LED blinks slowly,
  and a press ends the session. After a session HA keeps the cap linked for 2 more minutes
  (the LED flashes briefly every 4 s): a press then starts cat mode again at once.
- **Wall hits:** the car brakes, reverses turning and drives off the other way. Another hit
  within 6 s means the turn was too weak: the next escape is longer and faster (3 levels).
- **Stuck:** the car pushes (e.g. a wall it reached too slowly to count as a hit) but
  doesn't move: it started and gained no speed within 0.4 s, or it steers and doesn't
  turn. Then it escapes the other way, longer than after a plain hit. This detection is new and may
  need tuning (data in the "Peaks above 2 g" attributes).
- **Trapped** (e.g. under a sofa): 8 escapes in a row, none of which gave 6 s of free
  driving, end cat mode (a `trapped` event, e.g. for a notification). The cap then waits for
  its button, so once you pull the car out, a press starts it again.
- **Tipped over or falling:** the motor stops at once; after 10 s on its side the session
  ends.
- **Battery** of the cap, measured at rest after each session.

Set it up: press the cap, then the car's *Configure* → **Triki on the car** → pick it.
Don't add the same cap to the [Żabka Triki](https://github.com/elenium3/ha-triki)
integration: it would keep it connected.

| entity (on the "Triki" device) | what it does |
|---|---|
| Awake | the cap advertises or is connected (it sleeps ~3 min after a press or a session) |
| State | asleep / awake / waiting for the button / connecting / measuring (attributes: last error, signal RSSI, last heard, last wake-up) |
| Battery (%) | at rest after each session; replace the cell below ~30% (a weak cell can freeze the cap) |
| Button (event) | `wake` (a press woke it), `press` (during cat mode or the wait) |
| Impact (event) | `wall` (`force_g`, `vector`), `stuck` (`direction`), `trapped` (`escapes`), `tipped`, `upright` |
| Wall hits, Stuck, Strongest hit | from the current or last session |
| Button controls cat mode | on: a press starts cat mode, a press during it stops it |
| Escape after a hit or getting stuck | off: hits and getting stuck are only counted |
| Wait for the button after a session | 2 min by default, 0 = let the cap go at once |
| Escapes before giving up | 8 by default, 0 = no limit |
| Wall hit threshold | 4.5 g by default: horizontal acceleration that counts as a hit |
| Peaks above 2 g | diagnostics: every peak in the session and the levels the stuck detection learned, for tuning |

Limits (firmware 3.2.1-A): only the button wakes the cap, motion doesn't. For ~3 min after
it woke up or was let go (the end of the wait for the button) it keeps advertising, so a
second press in that time is not seen. HA connects to the car only for a session (so the
Switch can drive it the rest of the time), so after a press the car must be on and in
range; connecting takes 1–3 s. If
the cap is asleep or doesn't answer, cat mode runs as before, without hit detection, and
takes the cap in as soon as it advertises: back in range after losing it, or pressed when
the session was started from HA while it slept (the car stops for 1 s so the cap can
calibrate). That press brings the cap in; it doesn't end the session.

The button does nothing? Check in order:

1. After a session, press while the LED flashes (waiting for the button). Later, **Awake**
   must be off before the press: right after setup (you pressed the cap so it showed up in
   the list) and after the wait, give it ~3 min to turn off.
2. After a press, the **Last wake-up** attribute of *State* should show that moment. If it
   doesn't, HA can't hear the cap: **Signal (RSSI)** weaker than about -90 dBm or **Last
   heard** many minutes ago means it is too far from the Bluetooth adapter or proxy (an
   ESPHome proxy closer helps) or the cell is weak (a CR2032 below ~2.8 V).
3. Woken up, but the car doesn't move: see the car's *State* (is the car on and in range?)
   and whether the cap is also in the Żabka Triki integration.
4. The LED stays lit or stopped blinking mid-session: the link to the cap went down (a lit
   LED stays lit until HA links the cap again or it sleeps, ~3 min). The **Link drops** and
   **Last error** attributes of *State* tell whether the link went down. The car drives on
   without the cap and HA links it again as soon as it advertises; if the session ended
   meanwhile, HA still links it once it is back in range (during the wait for the button,
   at least 20 s) to switch the LED off. Frequent drops usually mean a weak cell or range;
   a cap out of range for more than ~3 min falls asleep and comes back with a press.
5. The car stands and the LED doesn't blink: is cat mode still on? The **Cat mode**
   switch turns itself off at the end, and its **End reason** attribute says why (time up,
   stopped, trapped, tipped over, car out of range). Car out of range: see the car's
   *Status* (`link_drops`, last error). Car and cap ride together, so a far room usually
   takes both; a Bluetooth proxy there helps.
6. Still unclear: *Settings → Devices & services → Shell RC → ⋮ → Download diagnostics*.
   The file holds the state of the car and the cap, which adapter or proxy hears them
   (signal, how long ago) and the last 150 events (connects, drops, errors, session start
   and end) with times. It has the Bluetooth addresses of the car, the cap and your
   adapters, nothing else from your network.

One Bluetooth adapter only (in the diagnostics: one scanner; in the log: "1 scanner(s)
registered")? It scans, drives the car and takes the cap's stream at once, and a car
connect next to a cap connect fails ("Not connected", incomplete services, "No backend
with an available connection slot"). The car goes first (the cap waits until the car is
connected), but an ESPHome Bluetooth proxy (an ESP32) near where the car plays helps most.
Measurements and design: [triki-wyniki.md](research/triki-wyniki.md),
[triki-integracja.md](research/triki-integracja.md) (Polish).

## Automations

The cat hit a vibration sensor (e.g. an Aqara Vibration Sensor on the scratching post):

```yaml
automation:
  - alias: "Cat is playing - car starts"
    triggers:
      - trigger: state
        entity_id: binary_sensor.scratching_post_vibration
        to: "on"
    conditions:
      - condition: state
        entity_id: binary_sensor.qcar_xxxxxx_visible
        state: "on"
      - condition: state
        entity_id: switch.qcar_xxxxxx_cat_mode
        state: "off"
    actions:
      - action: switch.turn_on
        target:
          entity_id: switch.qcar_xxxxxx_cat_mode
    mode: single
```

Low battery:

```yaml
automation:
  - alias: "Car - low battery"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.qcar_xxxxxx_battery
        below: 20
    actions:
      - action: notify.notify
        data:
          message: "The car has {{ states('sensor.qcar_xxxxxx_battery') }}% battery"
```

The car got trapped (with a Triki):

```yaml
automation:
  - alias: "Car trapped"
    triggers:
      - trigger: state
        entity_id: event.triki_impact
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.event_type == 'trapped' }}"
    actions:
      - action: notify.notify
        data:
          message: "The car got stuck (under the sofa?) and stopped"
```

Entity IDs depend on the car name and the HA language. Check them in the device settings.

## Range and troubleshooting

- **"Visible: off" although the car is on:** HA doesn't hear the advertisements. Move the
  car closer, or put a Bluetooth proxy in that room (an ESP32 with ESPHome,
  `bluetooth_proxy: active: true`). HA picks the adapter with the better signal by itself.
  About −80 dBm is the limit.
- **Status "Unreachable" / "Error" when cat mode starts:** the car is connected to another
  device (Switch, phone), switched off, or out of range.
- **The session cuts out:** weak signal or low battery (below ~15% the module drops the link).
  When the link drops mid-session, the car stops (its watchdog) and HA reconnects for up
  to 15 s, through whichever adapter or proxy hears it best now; the *Status* attribute
  `link_drops` counts it. Only if that fails does cat mode end ("Unreachable").
- **"Characteristic … was not found" in the log:** the car returned an incomplete service
  list. Since 1.1.1 the integration clears its cache and retries by itself; before that only
  an HA restart helped.

Logs: Settings → System → Logs, filter `shell_rc`.
