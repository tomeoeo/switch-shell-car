"""Triki on the car inside Home Assistant, with fake BLE clients (no radio)."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.shell_rc import car as car_mod, diagnostics, triki_link
from custom_components.shell_rc.const import CONF_ADDRESS, CONF_TRIKI, DOMAIN
from custom_components.shell_rc.protocol import Codec
from custom_components.shell_rc.triki import (
    BATTERY_LEVEL_UUID,
    CTRL_UUID,
    FIRMWARE_UUID,
    LED_OFF,
    LED_ON,
    NUS_RX_UUID,
    NUS_TX_UUID,
    STOP,
    TrikiEvent,
    start_command,
)

from test_integration import ADDRESS, FakeClient
from test_triki import chunks, frame

TRIKI = "D1:22:33:44:55:66"


def _state_car(hass: HomeAssistant, key: str):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_{key}")
    assert entity_id, f"no sensor with key {key}"
    return hass.states.get(entity_id)


def _cat_switch(hass: HomeAssistant):
    entity_id = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_cat_mode")
    return hass.states.get(entity_id)


def _state(hass: HomeAssistant, domain: str, key: str):
    """Triki entities are keyed by the cap's address."""
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{TRIKI}_{key}")
    assert entity_id, f"no {domain} with key {key}"
    state = hass.states.get(entity_id)
    assert state is not None
    return state


class FakeServices:
    def __init__(self, uuids) -> None:
        self._uuids = set(uuids)

    def get_characteristic(self, uuid):
        return object() if uuid in self._uuids else None


class FakeTriki:
    """Streams still frames after START, a resting battery value after STOP."""

    def __init__(self, stream: bool = True) -> None:
        self.services = FakeServices([NUS_RX_UUID, NUS_TX_UUID, CTRL_UUID, BATTERY_LEVEL_UUID, FIRMWARE_UUID])
        self.writes: list[tuple[str, bytes]] = []
        self.notify: dict[str, object] = {}
        self.is_connected = True
        self.disconnected = False
        self._stream = stream

    async def clear_cache(self):
        return True

    async def read_gatt_char(self, uuid):
        assert uuid == FIRMWARE_UUID
        return bytearray(b"3.2.1-A")

    async def start_notify(self, uuid, cb):
        self.notify[uuid] = cb

    async def write_gatt_char(self, uuid, data, response=None):
        data = bytes(data)
        self.writes.append((uuid, data))
        loop = asyncio.get_running_loop()
        if uuid == NUS_RX_UUID and data == start_command(208) and self._stream:
            loop.call_later(0.01, self.push, [frame()] * 140)  # 20 skipped + calibration
        if uuid == NUS_RX_UUID and data == STOP:
            # first the loaded figure, then the resting one
            loop.call_later(0.01, self.notify[BATTERY_LEVEL_UUID], None, bytearray([27]))
            loop.call_later(0.03, self.notify[BATTERY_LEVEL_UUID], None, bytearray([82]))

    def push(self, frames: list[bytes]) -> None:
        for c in chunks(b"".join(frames)):
            self.notify[NUS_TX_UUID](None, bytearray(c))

    async def disconnect(self):
        self.is_connected = False
        self.disconnected = True

    def rx(self) -> list[bytes]:
        return [d for u, d in self.writes if u == NUS_RX_UUID]

    def led(self) -> list[bytes]:
        return [d for u, d in self.writes if u == CTRL_UUID]


class Adverts:
    """What HA's advertisement history says about the cap (None = never heard)."""

    def __init__(self) -> None:
        self.triki_time: float | None = None

    def last_service_info(self, hass, address, connectable=True):
        if address == TRIKI and self.triki_time is not None:
            return SimpleNamespace(
                time=self.triki_time, rssi=-60, name="Triki 1234567890", source="hci0", connectable=True
            )
        return None

    def fresh(self) -> None:
        self.triki_time = time.monotonic()


@pytest.fixture(autouse=True)
def fast(enable_custom_integrations):
    with (
        patch.object(car_mod, "FRAME_INTERVAL_S", 0.01),
        patch.object(car_mod, "TRIKI_CALIBRATION_S", 0.05),
        patch.object(triki_link, "BATTERY_SETTLE_S", 0.1),
        patch.object(triki_link, "BATTERY_WAIT_S", 1.0),
        patch.object(triki_link, "BLINK_ON_S", 0.02),
        patch.object(triki_link, "BLINK_OFF_S", 0.02),
        patch.object(triki_link, "STREAM_WATCHDOG_S", 0.3),
        patch.object(triki_link, "PRESS_IGNORE_S", 0.05),
        patch.object(triki_link, "LISTEN_EVERY_S", 0.05),
        patch.object(triki_link, "LISTEN_FLASH_S", 0.01),
        patch.object(triki_link, "WATCH_S", 0.05),
        patch.object(triki_link, "RETRY_S", 0.2),
        patch.object(car_mod, "TRIKI_JOIN_HOLD_S", 0.1),
    ):
        yield


async def _setup(hass: HomeAssistant, car: FakeClient, triki: FakeTriki | None, adverts: Adverts):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="QCAR-B5FDA2",
        data={CONF_ADDRESS: ADDRESS},
        options={CONF_TRIKI: TRIKI},
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    devices = {ADDRESS: SimpleNamespace(address=ADDRESS), TRIKI: SimpleNamespace(address=TRIKI)}

    async def fake_connect(_cls, device, *args, **kwargs):
        if device.address == TRIKI:
            if triki is None:
                raise car_mod.CarUnreachable("no triki")
            triki.is_connected, triki.disconnected = True, False
            return triki
        car.is_connected, car.disconnected = True, False
        return car

    patches = [
        patch.object(car_mod, "establish_connection", side_effect=fake_connect),
        patch.object(triki_link, "establish_connection", side_effect=fake_connect),
        patch.object(
            car_mod.bluetooth, "async_ble_device_from_address", side_effect=lambda h, a, connectable=True: devices[a]
        ),
        patch.object(car_mod.bluetooth, "async_last_service_info", side_effect=adverts.last_service_info),
    ]
    for p in patches:
        p.start()
        entry.async_on_unload(p.stop)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _until(cond, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)


def _plain(car: FakeClient) -> list[bytes]:
    codec = Codec()
    return [codec.decrypt(w) for w in car.writes]


async def test_press_starts_cat_with_blinking_and_stops(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    assert _state(hass, "sensor", "triki_state").state == "asleep"

    adverts.fresh()  # a press woke it
    link._poll()
    await _until(lambda: car.triki_in_session)
    assert car.cat_active and link.state == "streaming"
    assert _state(hass, "event", "triki_button").attributes["event_type"] == "wake"
    assert triki.rx() == [start_command(208)]
    await _until(lambda: LED_ON in triki.led() and LED_OFF in triki.led())  # slow blink

    # A press during the session ends it; the cap stays linked, listening.
    triki.push([frame(button=True)] * 3 + [frame()] * 3)
    await _until(lambda: not car.cat_active)
    await _until(lambda: link.state == "listening")
    assert car_client.disconnected and not triki.disconnected
    assert _state(hass, "sensor", "triki_state").state == "listening"
    await _until(lambda: triki.led().count(LED_ON) >= 3)  # short flashes while listening

    # The next press starts cat mode again at once, on the same link.
    car_client.disconnected, car_client.is_connected = False, True
    triki.push([frame(button=True)] * 3 + [frame()] * 100)
    await _until(lambda: car.triki_in_session)
    assert car.cat_active and link.state == "streaming"
    assert triki.rx() == [start_command(208)]
    assert _state(hass, "event", "triki_button").attributes["event_type"] == "press"

    # Stopped from HA this time; nobody presses, so it lets go after the wait.
    car.triki_linger_min = 0.005  # 0.3 s
    await car.async_stop_cat()
    await _until(lambda: triki.disconnected)
    await hass.async_block_till_done()
    assert triki.rx()[-1] == STOP
    assert triki.led()[-1] == LED_OFF
    assert car_client.disconnected
    assert _state(hass, "sensor", "triki_battery").state == "82"  # the resting value
    assert link.firmware == "3.2.1-A"

    # Adverts right after our own session are not a press.
    adverts.fresh()
    link._poll()
    await hass.async_block_till_done()
    assert not car.cat_active and link.state == "awake"


async def test_wall_hit_escape(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    car._drive = lambda: (1, 0)  # the autopilot may be pausing right now
    car.async_start_cat(30)
    await _until(lambda: car._reflex is not None and car.triki.detector.calibration.done)
    triki.push([frame(ax=-9.0)] * 3 + [frame()] * 10)
    await _until(lambda: car._reflex.escapes == 1)
    await asyncio.sleep(0.4)  # brake + part of the reverse
    reflex = car._reflex
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert reflex.escapes == 1
    assert any(p[5] == 1 and p[9] >= 50 for p in _plain(car_client))  # reversing at escape speed
    assert _state(hass, "sensor", "triki_walls").state == "1"
    assert _state(hass, "sensor", "triki_strongest").state == "9.0"
    impact = _state(hass, "event", "triki_impact")
    assert impact.attributes["event_type"] == "wall" and impact.attributes["force_g"] == 9.0


async def test_stuck_escape(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    car.triki_linger_min = 0
    car._drive = lambda: (1, 1)  # forward, turning
    car.async_start_cat(30)
    await _until(lambda: car._reflex is not None and car.triki.detector.calibration.done)
    triki.push([frame()] * 100)  # ...yet gaining no speed at all
    await _until(lambda: car._reflex.escapes == 1)
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert _state(hass, "sensor", "triki_stuck").state == "1"
    impact = _state(hass, "event", "triki_impact")
    assert impact.attributes["event_type"] == "stuck" and impact.attributes["direction"] == "forward"
    assert triki.disconnected  # no listening with the wait set to 0


async def test_stream_dies_mid_session_reconnects(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0
    with patch.object(triki_link, "STREAM_LOST_S", 0.3):
        car.async_start_cat(30)
        await _until(lambda: car.triki_in_session and link.state == "streaming")
        # The link stays up but nothing arrives: dropped, then back once it advertises.
        await _until(lambda: link.drops == 1)
        assert "przestal wysylac" in link.last_error
        adverts.fresh()
        await _until(lambda: triki.rx().count(start_command(208)) == 2 and link.state == "streaming")
        assert _state(hass, "sensor", "triki_state").attributes["drops"] == 1
        assert link.reconnects == 1 and car.triki_in_session
        await car.async_stop_cat()
    await hass.async_block_till_done()
    assert triki.rx()[-1] == STOP


async def test_out_of_range_drives_on_and_relinks(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0
    car.async_start_cat(30)
    await _until(lambda: car.triki_in_session)
    car._reflex.on_tipped(0)  # it had just tipped over when the link went
    adverts.triki_time = link._last_heard = time.monotonic() - 60  # out of range: nothing heard since
    triki.is_connected = False
    link._on_disconnect(triki)
    assert not car.triki_in_session and link.state == "awake"
    assert not car._reflex.paused  # it can't see any more: drive on
    await asyncio.sleep(0.3)
    assert car.cat_active and triki.rx().count(start_command(208)) == 1  # no adverts, no tries
    adverts.fresh()  # back in range
    await _until(lambda: car.triki_in_session and link.state == "streaming")
    assert triki.rx().count(start_command(208)) == 2
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert triki.rx()[-1] == STOP


async def test_triki_joins_a_session_started_without_it(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0
    car.async_start_cat(30)  # from HA, the cap asleep: plain cat mode
    await asyncio.sleep(0.2)
    assert car.cat_active and not car.triki_in_session and car._reflex is None
    assert triki.writes == []
    adverts.fresh()  # pressed: it joins
    link._poll()
    await _until(lambda: car.triki_in_session)
    assert car.cat_active and car._reflex is not None
    assert link.detector is not None
    await _until(lambda: link.detector.calibration.done)
    assert _state(hass, "event", "triki_button").attributes["event_type"] == "wake"
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert triki.rx()[-1] == STOP


async def test_trapped_under_the_sofa_ends_cat_mode(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    car.triki_linger_min = 0
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _state(hass, "number", "triki_max_escapes").entity_id, "value": 2},
        blocking=True,
    )
    car.async_start_cat(60)
    await _until(lambda: car._reflex is not None)
    for _ in range(3):  # stuck again and again, never free
        car._on_triki_event(TrikiEvent("stuck", direction=1))
    await _until(lambda: not car.cat_active)
    await hass.async_block_till_done()
    assert "uwiezione" in car.last_error
    assert any("triki stuck forward" in line and "streak" in line for line in car.journal.items())
    assert _cat_switch(hass).attributes["last_end"] == "trapped"
    impact = _state(hass, "event", "triki_impact")
    assert impact.attributes["event_type"] == "trapped" and impact.attributes["escapes"] == 2
    assert car_client.disconnected and triki.rx()[-1] == STOP


async def test_car_dropped_mid_session_comes_back(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client = FakeClient()
    entry = await _setup(hass, car_client, FakeTriki(), Adverts())
    car = entry.runtime_data
    car.triki_linger_min = 0
    car.async_start_cat(60)
    await _until(lambda: car.status == "cat")
    car_client.is_connected = False  # the link went (interference, a far adapter)
    car._on_disconnect(car_client)
    await _until(lambda: car.link_drops == 1 and car.status == "cat" and car_client.is_connected)
    assert car.cat_active and "odzyskane" in car.last_error
    status = _state_car(hass, "status")
    assert status.attributes["link_drops"] == 1
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert car.status == "idle"


async def test_car_out_of_range_ends_cat_mode(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client = FakeClient()
    entry = await _setup(hass, car_client, FakeTriki(), Adverts())
    car = entry.runtime_data
    car.triki_linger_min = 0
    with patch.object(car_mod, "CAR_RECONNECT_S", 0.3):
        car.async_start_cat(60)
        await _until(lambda: car.status == "cat")
        with patch.object(car_mod.bluetooth, "async_ble_device_from_address", return_value=None):
            car_client.is_connected = False
            car._on_disconnect(car_client)
            await _until(lambda: not car.cat_active)
    await hass.async_block_till_done()
    assert car.status == "unreachable" and "poza zasiegiem" in car.last_error
    assert _cat_switch(hass).attributes["last_end"] == "car_lost"


def _gone(link, triki: FakeTriki, adverts: Adverts) -> None:
    """Out of range: the link goes and nothing is heard from it."""
    adverts.triki_time = link._last_heard = time.monotonic() - 60
    triki.is_connected = False
    link._on_disconnect(triki)


async def test_session_ends_with_triki_away_then_led_off(hass: HomeAssistant, mock_bluetooth) -> None:
    """Its LED stays as the blink left it: once back in range it is switched off."""
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0.01  # 0.6 s of listening
    car.async_start_cat(30)
    await _until(lambda: car.triki_in_session and LED_ON in triki.led())
    _gone(link, triki, adverts)
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert not car.cat_active and link.state == "awake"
    seen = len(triki.writes)
    await asyncio.sleep(0.2)
    assert len(triki.writes) == seen  # nothing to link to yet
    adverts.fresh()  # back in range
    await _until(lambda: link.state == "listening")
    assert triki.rx().count(start_command(208)) == 2
    await _until(lambda: any(u == CTRL_UUID for u, _ in triki.writes[seen:]))
    assert [d for u, d in triki.writes[seen:] if u == CTRL_UUID][0] == LED_OFF  # first thing: LED off
    # nobody presses: let go
    await _until(lambda: link.state == "awake" and triki.disconnected, timeout=5)
    assert triki.rx()[-1] == STOP and link._linger is None


async def test_session_ends_with_triki_away_no_listening(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0
    car.async_start_cat(30)
    await _until(lambda: car.triki_in_session and LED_ON in triki.led())
    _gone(link, triki, adverts)
    await car.async_stop_cat()
    await hass.async_block_till_done()
    seen = len(triki.writes)
    adverts.fresh()
    await _until(lambda: triki.disconnected and len(triki.writes) > seen)
    new = triki.writes[seen:]
    assert (CTRL_UUID, LED_OFF) in new and new[-1] == (NUS_RX_UUID, STOP)
    assert link.state == "awake" and link._linger is None


async def test_session_ends_with_triki_away_for_good(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 0
    with patch.object(triki_link, "TIDY_S", 0.3):
        car.async_start_cat(30)
        await _until(lambda: car.triki_in_session)
        _gone(link, triki, adverts)
        await car.async_stop_cat()
        await hass.async_block_till_done()
        seen = len(triki.writes)
        await _until(lambda: link._linger is None)
    assert len(triki.writes) == seen and link.state == "awake"


async def test_cat_without_triki_when_asleep(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    entry = await _setup(hass, car_client, triki, Adverts())
    car = entry.runtime_data
    car.async_start_cat(30)
    await asyncio.sleep(0.2)
    assert car.cat_active and not car.triki_in_session
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert triki.writes == []
    assert "spi" in car.triki.last_error
    assert car_client.disconnected


async def test_cat_goes_on_when_triki_does_not_stream(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki(stream=False)
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    car.async_start_cat(30)
    await _until(lambda: triki.disconnected)
    assert car.cat_active and not car.triki_in_session
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert car_client.disconnected


async def test_button_setting_off(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": _state(hass, "switch", "triki_button_cat").entity_id}, blocking=True
    )
    adverts.fresh()
    car.triki._poll()
    await hass.async_block_till_done()
    assert not car.cat_active
    assert _state(hass, "event", "triki_button").attributes["event_type"] == "wake"
    assert _state(hass, "binary_sensor", "triki_awake").state == "on"
    attrs = _state(hass, "sensor", "triki_state").attributes
    assert attrs["last_wake"] is not None and attrs["last_seen"] is not None


async def test_wake_detection_timing(hass: HomeAssistant, mock_bluetooth) -> None:
    adverts = Adverts()
    entry = await _setup(hass, FakeClient(), FakeTriki(), adverts)
    link = entry.runtime_data.triki
    with patch.object(link, "_on_wake") as woke:
        adverts.triki_time = time.monotonic() - 30  # heard long ago: asleep
        link._poll()
        assert link.state == "asleep"
        adverts.fresh()
        link._poll()
        assert link.state == "awake" and woke.call_count == 1
        # 20 s of silence shortly after waking: missed adverts, not sleep.
        adverts.triki_time -= 20
        link._last_heard -= 20
        link._awake_since -= 20
        link._poll()
        assert link.state == "awake"
        link._awake_since -= 180  # the same silence 3 min after waking: asleep
        link._poll()
        assert link.state == "asleep"
        adverts.fresh()
        link._poll()
        assert woke.call_count == 2
        # Fell asleep ~3 min later and pressed again within 15 s: still seen.
        link._awake_since -= 180
        link._last_heard -= 8
        adverts.fresh()
        link._poll()
        assert link.state == "awake" and woke.call_count == 3
        # A gap that soon after waking is missed adverts, not a press.
        link._last_heard -= 8
        adverts.fresh()
        link._poll()
        assert woke.call_count == 3


async def test_options_list_triki_caps(hass: HomeAssistant, mock_bluetooth) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="QCAR-B5FDA2", data={CONF_ADDRESS: ADDRESS}, unique_id=ADDRESS)
    entry.add_to_hass(hass)
    seen = [
        SimpleNamespace(name="Triki 1234567890", address=TRIKI),
        SimpleNamespace(name=None, address=ADDRESS),
    ]
    with (
        patch("custom_components.shell_rc.async_setup_entry", return_value=True),
        patch("custom_components.shell_rc.config_flow.async_discovered_service_info", return_value=seen),
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        schema = result["data_schema"].schema
        choices = next(v.container for k, v in schema.items() if k == CONF_TRIKI)
        assert set(choices) == {"none", TRIKI}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"battery_interval": 30, CONF_TRIKI: TRIKI}
        )
    assert entry.options[CONF_TRIKI] == TRIKI


async def test_triki_device_linked_to_car(hass: HomeAssistant, mock_bluetooth) -> None:
    from homeassistant.helpers import device_registry as dr

    await _setup(hass, FakeClient(), FakeTriki(), Adverts())
    registry = dr.async_get(hass)
    car_dev = registry.async_get_device(identifiers={(DOMAIN, ADDRESS)})
    triki_dev = registry.async_get_device(identifiers={(DOMAIN, TRIKI)})
    assert triki_dev.via_device_id == car_dev.id
    assert triki_dev.model == "Triki"


async def test_car_goes_first(hass: HomeAssistant, mock_bluetooth) -> None:
    """One adapter: a relink after the session yields to the car, the session waits for the car."""
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    link = car.triki
    car.triki_linger_min = 1
    car.async_start_cat(30)
    await _until(lambda: car.triki_in_session and LED_ON in triki.led())
    _gone(link, triki, adverts)
    await car.async_stop_cat()
    await hass.async_block_till_done()
    assert link._linger is not None  # looking for it
    car.async_check_battery()  # the car connects: the relink stops
    await _until(lambda: link._linger is None)
    await _until(lambda: car._task.done())
    assert any("relink dropped" in line for line in car.journal.items())

    # Mid-session the cap comes back while the car is connecting: it waits.
    car.async_start_cat(30)
    await _until(lambda: car.status == "cat")
    car._car_connecting = True
    adverts.fresh()
    await asyncio.sleep(0.3)
    assert link.state == "awake" and not car.triki_in_session
    car._car_connecting = False
    await _until(lambda: car.triki_in_session)
    await car.async_stop_cat()
    await hass.async_block_till_done()


async def test_diagnostics(hass: HomeAssistant, mock_bluetooth) -> None:
    car_client, triki = FakeClient(), FakeTriki()
    adverts = Adverts()
    adverts.fresh()
    entry = await _setup(hass, car_client, triki, adverts)
    car = entry.runtime_data
    car.triki_linger_min = 0
    car.async_start_cat(30)
    await _until(lambda: car.triki_in_session)
    await car.async_stop_cat()
    await hass.async_block_till_done()
    data = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
    json.dumps(data)  # it must serialise
    assert data["car"]["cat_end"] == "stopped" and data["triki"]["heard"]["source"] == "hci0"
    history = "\n".join(data["history"])
    for line in ("car: cat mode start", "car: connected", "triki: streaming", "car: cat mode ended: stopped"):
        assert line in history, history
