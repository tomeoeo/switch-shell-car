"""One Shell RC car: BLE sessions (cat mode, battery checks) and state.

The module accepts a single BLE connection, so we only connect for a cat
session or a short battery check and disconnect afterwards. While the
Nintendo Switch app drives the car, our connection attempts fail; that is
reported in the status sensor, nothing else happens.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import time

from bleak import BleakClient
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    BATTERY_WAIT_S,
    DEFAULT_CAT_MAX,
    DEFAULT_CAT_MIN,
    DEFAULT_CAT_SECONDS,
    FRAME_INTERVAL_S,
    VISIBLE_WINDOW_S,
)
from .protocol import BATTERY_UUID, CONTROL_UUID, Autopilot, Codec, DriveCmd, SteerAssist, neutral
from .triki import DEFAULT_MAX_ESCAPES, DEFAULT_THRESHOLD_G, Reflex, TrikiEvent
from .journal import Journal
from .triki_link import DEFAULT_LINGER_MIN, TrikiLink

_LOGGER = logging.getLogger(__name__)

STATUS_IDLE = "idle"
STATUS_CONNECTING = "connecting"
STATUS_CAT = "cat"
STATUS_BATTERY = "battery_check"
STATUS_UNREACHABLE = "unreachable"
STATUS_ERROR = "error"


TRIKI_CALIBRATION_S = 0.5  # the car stands still while the cap measures gravity
TRIKI_JOIN_HOLD_S = 1.0  # joining a running session: stop so it can calibrate
CAR_RECONNECT_S = 15.0  # the car dropped out of cat mode: try to get it back this long

# Why a cat session ended (attribute of the cat mode switch).
CAT_END_TIME = "time_up"
CAT_END_STOPPED = "stopped"  # switched off, Triki press, HA stop
CAT_END_TRAPPED = "trapped"
CAT_END_TIPPED = "tipped"
CAT_END_CAR_LOST = "car_lost"
CAT_END_ERROR = "error"


class CarUnreachable(Exception):
    """No connectable advertisement / connection failed."""


def _has_characteristics(client: BleakClient) -> bool:
    try:
        services = client.services
        return all(services.get_characteristic(uuid) is not None for uuid in (CONTROL_UUID, BATTERY_UUID))
    except Exception:  # noqa: BLE001 - no service list at all counts as incomplete
        return False


class ShellRcCar:
    """State + BLE logic for one car. Entities subscribe with add_listener."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        battery_interval_min: int,
        triki_address: str | None = None,
    ) -> None:
        self.hass = hass
        self.address = address
        self.name = name
        self._battery_interval = battery_interval_min
        self._codec = Codec()
        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._session_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._stop_cat = asyncio.Event()
        self._battery_event = asyncio.Event()

        # state for entities
        self.status = STATUS_IDLE
        self.last_error: str | None = None
        self.connected = False
        self.battery: int | None = None
        self.battery_checked: datetime | None = None
        self.last_seen: datetime | None = None
        self.rssi: int | None = None
        self.cat_active = False
        self.cat_left_s = 0
        self.cat_end: str | None = None  # why the last session ended, see CAT_END_*
        self.cat_ended: datetime | None = None
        self.lights = False
        self.cat_seconds = DEFAULT_CAT_SECONDS
        self.cat_min = DEFAULT_CAT_MIN
        self.cat_max = DEFAULT_CAT_MAX

        self.journal = Journal()  # recent history for the diagnostics download
        self._car_connecting = False

        # Triki cap on the car (optional): wake-up button, impacts, escapes.
        self.triki: TrikiLink | None = (
            TrikiLink(
                hass,
                triki_address,
                self._changed,
                self._on_triki_wake,
                journal=self.journal,
                car_busy=lambda: self._car_connecting,
            )
            if triki_address
            else None
        )
        self.triki_button_cat = True
        self.triki_react = True
        self.triki_threshold = DEFAULT_THRESHOLD_G
        self.triki_linger_min = DEFAULT_LINGER_MIN
        self.triki_max_escapes = DEFAULT_MAX_ESCAPES
        self.triki_in_session = False
        self._triki_hold_until = 0.0
        self.link_drops = 0  # car links lost in the current or last cat session
        self._reflex: Reflex | None = None
        self._last_cmd: DriveCmd = neutral()
        self._session_t0 = 0.0
        self._event_listeners: dict[str, list[Callable[[str, dict], None]]] = {}

    # ------------------------------------------------------------------
    # listeners

    @callback
    def add_listener(self, cb: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(cb)

        @callback
        def remove() -> None:
            self._listeners.remove(cb)

        return remove

    @callback
    def _changed(self) -> None:
        for cb in list(self._listeners):
            cb()

    @callback
    def add_event_listener(self, channel: str, cb: Callable[[str, dict], None]) -> CALLBACK_TYPE:
        self._event_listeners.setdefault(channel, []).append(cb)

        @callback
        def remove() -> None:
            self._event_listeners[channel].remove(cb)

        return remove

    @callback
    def _fire(self, channel: str, event_type: str, attrs: dict | None = None) -> None:
        for cb in list(self._event_listeners.get(channel, [])):
            cb(event_type, attrs or {})

    @property
    def visible(self) -> bool:
        return self.last_seen is not None and dt_util.utcnow() - self.last_seen < timedelta(
            seconds=VISIBLE_WINDOW_S
        )

    # ------------------------------------------------------------------
    # lifecycle

    async def async_start(self) -> None:
        self._unsubs.append(
            bluetooth.async_register_callback(
                self.hass,
                self._on_advertisement,
                bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=False),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
        )
        # Re-evaluate "visible" even when no adverts arrive any more.
        self._unsubs.append(
            async_track_time_interval(self.hass, self._tick_visibility, timedelta(seconds=30))
        )
        if self._battery_interval > 0:
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._periodic_battery, timedelta(minutes=self._battery_interval)
                )
            )
        self._refresh_from_history()
        if self.triki is not None:
            await self.triki.async_start()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._stop_cat.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutting down
                pass
        if self.triki is not None:
            await self.triki.async_stop()

    @callback
    def _on_advertisement(
        self, info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        was_visible = self.visible
        self.last_seen = dt_util.utcnow()
        self.rssi = info.rssi
        if not was_visible:
            _LOGGER.debug("%s visible again (rssi %s)", self.name, info.rssi)
        self._changed()

    @callback
    def _refresh_from_history(self) -> None:
        """Take "last seen" from HA's advertisement history.

        HA calls advertisement callbacks only when the advert *content*
        changes, and this module sends an identical advert forever, so the
        callback fires once. The history entry, however, is refreshed on
        every advert (service_info.time is monotonic seconds).
        """
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=False)
        if info is None:
            return
        mono = time.monotonic()
        # service_info.time is monotonic; the HA frontend shows it converted to
        # wall-clock. Accept both, just in case.
        age = time.time() - info.time if info.time > mono + 1e6 else mono - info.time
        age = max(0.0, age)
        seen = dt_util.utcnow() - timedelta(seconds=age)
        if self.last_seen is None or seen > self.last_seen:
            self.last_seen = seen
            self.rssi = info.rssi

    @callback
    def _tick_visibility(self, _now: datetime) -> None:
        self._refresh_from_history()
        self._changed()

    @callback
    def _periodic_battery(self, _now: datetime) -> None:
        self._refresh_from_history()
        if self._task is None or self._task.done():
            if self.visible:
                self.async_check_battery()

    # ------------------------------------------------------------------
    # BLE helpers

    async def _connect(self) -> BleakClient:
        if self.triki is not None:
            self.triki.give_way()  # one radio: the car goes first
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is None:
            self._note("not visible: " + self._heard())
            raise CarUnreachable("auto nie jest widoczne (wylaczone albo poza zasiegiem)")
        self.status = STATUS_CONNECTING
        self._changed()
        self._note("connecting: " + self._heard())
        self._car_connecting = True
        try:
            client = await self._connect_device(device)
        finally:
            self._car_connecting = False
        self._note("connected")
        return client

    def _heard(self) -> str:
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=False)
        if info is None:
            return "never heard"
        return f"heard {time.monotonic() - info.time:.0f} s ago via {info.source}, rssi {info.rssi}"

    def _note(self, what: str) -> None:
        self.journal.note("car", what)

    async def _connect_device(self, device) -> BleakClient:
        # Two tries: when service discovery comes back incomplete (the module
        # was still busy, or the link dropped mid-discovery), that incomplete
        # list gets cached and every later connection fails with
        # "Characteristic ... was not found" until HA restarts. Drop the cache
        # and connect again with a fresh discovery.
        for attempt in (1, 2):
            client = await establish_connection(
                BleakClientWithServiceCache,
                device,
                self.name,
                disconnected_callback=self._on_disconnect,
                max_attempts=3,
            )
            # From here on the car is ours: any failure must disconnect, or the
            # module (one connection at a time) stays taken and stops advertising.
            try:
                if _has_characteristics(client):
                    self.connected = True
                    self.last_seen = dt_util.utcnow()  # it answered, so it is here
                    self._battery_event.clear()
                    await client.start_notify(BATTERY_UUID, self._on_notify)
                    # Always start from neutral.
                    await self._write(client, neutral(self.lights))
                    self._changed()
                    return client
            except Exception:
                await self._abandon(client, clear_cache=True)
                raise
            except BaseException:  # cancelled while setting up
                await self._abandon(client, clear_cache=False)
                raise
            self._note(f"incomplete GATT services (try {attempt}), clearing the cache")
            await self._abandon(client, clear_cache=True)
        raise CarUnreachable("auto nie pokazalo charakterystyk BLE (cache uslug wyczyszczony)")

    async def _abandon(self, client: BleakClient, clear_cache: bool) -> None:
        """Let go of a connection that never became a session."""
        if clear_cache:
            try:
                await client.clear_cache()
            except Exception:  # noqa: BLE001 - best effort
                pass
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self.connected = False
        self._changed()

    @callback
    def _on_disconnect(self, _client: BleakClient) -> None:
        self._note("link down")
        self.connected = False
        self._changed()

    def _on_notify(self, _sender, data: bytearray) -> None:
        decoded = self._codec.decode_battery(bytes(data))
        if decoded is None:
            return
        self.battery, counter = decoded
        self.battery_checked = dt_util.utcnow()
        _LOGGER.debug("%s battery %s%% (counter %s)", self.name, self.battery, counter)
        self._battery_event.set()
        self.hass.loop.call_soon_threadsafe(self._changed)

    async def _write(self, client: BleakClient, cmd: DriveCmd) -> None:
        await client.write_gatt_char(CONTROL_UUID, self._codec.encode(cmd), response=False)

    async def _disconnect(self, client: BleakClient) -> None:
        try:
            if client.is_connected:
                for _ in range(3):  # ~150 ms of neutral before letting go
                    await self._write(client, neutral(self.lights))
                    await asyncio.sleep(FRAME_INTERVAL_S)
        except Exception:  # noqa: BLE001 - best effort, the watchdog stops the car anyway
            pass
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self.connected = False

    def _fail(self, err: Exception) -> None:
        if isinstance(err, CarUnreachable):
            self.status = STATUS_UNREACHABLE
        else:
            self.status = STATUS_ERROR
        self.last_error = str(err) or type(err).__name__
        self._note(f"failed: {type(err).__name__}: {err}")
        _LOGGER.warning("%s: %s", self.name, self.last_error)

    # ------------------------------------------------------------------
    # public actions

    @callback
    def async_start_cat(self, seconds: int | None = None) -> None:
        if self.cat_active:
            self._note("cat mode start: already on")
            return
        self._note("cat mode start")
        if self._task is not None and not self._task.done():
            # A battery check is running: cancel it, the cat session also reads the battery.
            self._note("cancelling the running task (battery check or session wind-down)")
            self._task.cancel()
        self._stop_cat.clear()
        self.cat_active = True
        self._changed()
        self._task = self.hass.async_create_background_task(
            self._run_cat(seconds or self.cat_seconds), f"shell_rc cat {self.address}"
        )

    async def async_stop_cat(self) -> None:
        self._stop_cat.set()
        if self._task is not None and not self._task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=3)
            except (TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    @callback
    def async_check_battery(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = self.hass.async_create_background_task(
            self._run_battery_check(), f"shell_rc battery {self.address}"
        )

    # ------------------------------------------------------------------
    # sessions

    async def _run_cat(self, seconds: int) -> None:
        client: BleakClient | None = None
        triki_open = False
        triki_used = False  # linked or followed in this session
        end = CAT_END_STOPPED
        try:
            async with self._session_lock:
                client = await self._connect()
                self.status = STATUS_CAT
                self.link_drops = 0
                self._session_t0 = time.monotonic()
                self._last_cmd = neutral(self.lights)
                triki_open = await self._open_triki(client)
                triki_used = self.triki is not None
                self._reflex = self._new_reflex() if triki_open else None
                if triki_open:
                    await self._hold_neutral(client, TRIKI_CALIBRATION_S)
                elif self.triki is not None:
                    # Drive without it; it joins once it advertises (pressed, back in range).
                    self.triki.async_follow(
                        self._on_triki_event, self._drive, self.triki_threshold, self._on_triki_link
                    )
                start = self._session_t0
                now_ms = int((time.monotonic() - start) * 1000)
                pilot = Autopilot(
                    int(time.time() * 1000) & 0xFFFFFFFF, now_ms, int(seconds * 1000), self.cat_min, self.cat_max
                )
                steer = SteerAssist()
                _LOGGER.info(
                    "%s: cat mode %s s, speed %s-%s%%%s",
                    self.name,
                    seconds,
                    self.cat_min,
                    self.cat_max,
                    " with Triki" if triki_open else "",
                )
                next_t = time.monotonic()
                last_left = -1
                while not self._stop_cat.is_set():
                    if not client.is_connected:
                        # Its watchdog has stopped it already; get it back (a nearer proxy, too).
                        client = await self._resume_car(client)
                        if client is None:
                            break
                        next_t = time.monotonic()
                    now_ms = int((time.monotonic() - start) * 1000)
                    cmd = pilot.update(now_ms, self.lights)
                    reflex = self._reflex
                    if reflex is not None:
                        cmd = reflex.apply(cmd, now_ms)
                        if reflex.take_finished():
                            pilot.skip_segment(now_ms)
                        if reflex.give_up(now_ms):
                            _LOGGER.info("%s: tipped over for 10 s, ending cat mode", self.name)
                            self.last_error = "auto przewrocone, koniec trybu kot"
                            end = CAT_END_TIPPED
                            break
                        if reflex.trapped:
                            _LOGGER.info(
                                "%s: %s escapes in a row got nowhere, ending cat mode", self.name, reflex.max_escapes
                            )
                            self.last_error = (
                                f"auto uwiezione ({reflex.max_escapes} ucieczek bez skutku), koniec trybu kot"
                            )
                            self._fire("triki_impact", "trapped", {"escapes": reflex.max_escapes})
                            end = CAT_END_TRAPPED
                            break
                    cmd = steer.apply(cmd, now_ms)
                    if time.monotonic() < self._triki_hold_until:
                        cmd = neutral(self.lights)  # the cap calibrates on a still car
                    self._last_cmd = cmd
                    await self._write(client, cmd)
                    if pilot.done:
                        end = CAT_END_TIME
                        break
                    left = pilot.remaining_s(now_ms)
                    if left != last_left:
                        self.cat_left_s = last_left = left
                        self._changed()
                    next_t += FRAME_INTERVAL_S
                    await asyncio.sleep(max(0.0, next_t - time.monotonic()))
                if client is not None and not client.is_connected and not pilot.done:
                    raise CarUnreachable("polaczenie zerwane w trakcie trybu kot")
                self.status = STATUS_IDLE
        except asyncio.CancelledError:
            self.status = STATUS_IDLE
            raise
        except Exception as err:  # noqa: BLE001 - report any BLE failure in the status sensor
            end = CAT_END_CAR_LOST if isinstance(err, CarUnreachable) else CAT_END_ERROR
            self._fail(err)
        finally:
            self._last_cmd = neutral(self.lights)
            if client is not None:
                await self._disconnect(client)
            self.cat_end = end
            self.cat_ended = dt_util.utcnow()
            self._note(f"cat mode ended: {end}")
            _LOGGER.info("%s: cat mode ended (%s)", self.name, end)
            self.cat_active = False
            self.cat_left_s = 0
            self._reflex = None
            self.triki_in_session = False
            self._changed()
            if triki_used and self.triki is not None:
                # Linked: keep listening for the next press, then STOP, resting battery,
                # disconnect. Not linked: just stop following it.
                await self.triki.async_linger(self.triki_linger_min * 60, self._on_triki_listen_press)
                self._changed()

    # ------------------------------------------------------------------
    # Triki

    async def _resume_car(self, old: BleakClient) -> BleakClient | None:
        """Reconnect the car mid-session; None if stopped meanwhile. Raises CarUnreachable."""
        self.link_drops += 1
        self._last_cmd = neutral(self.lights)  # it stands: the Triki must not take it for stuck
        self.last_error = "polaczenie z autem zerwane, lacze ponownie"
        self._note(f"link lost during cat mode ({self.link_drops}x), reconnecting")
        _LOGGER.info("%s: link lost during cat mode, reconnecting", self.name)
        self._changed()
        try:
            await old.disconnect()
        except Exception:  # noqa: BLE001
            pass
        deadline = time.monotonic() + CAR_RECONNECT_S
        while not self._stop_cat.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                self._note("not back in time: " + self._heard())
                raise CarUnreachable("polaczenie z autem zerwane w trakcie trybu kot (poza zasiegiem?)")
            try:
                client = await asyncio.wait_for(self._connect(), left)
            except Exception as err:  # noqa: BLE001 - any BLE failure: try again until the deadline
                self._note(f"reconnect failed: {type(err).__name__}: {err}")
                await asyncio.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
                continue
            self.status = STATUS_CAT
            self.last_error = f"polaczenie z autem zerwane ({self.link_drops}x), odzyskane"
            self._changed()
            _LOGGER.info("%s: back in cat mode", self.name)
            return client
        return None

    async def _open_triki(self, client: BleakClient) -> bool:
        """Connect the cap after the car; a session runs fine without it.

        The car keeps getting neutral frames meanwhile (a connect can take seconds).
        """
        if self.triki is None:
            return False
        feeder = asyncio.create_task(self._hold_neutral(client, 30.0))
        try:
            await self.triki.async_open(self._on_triki_event, self._drive, self.triki_threshold, self._on_triki_link)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - cat mode goes on without impact detection
            self.triki.last_error = str(err) or type(err).__name__
            self._note(f"cat mode without Triki: {self.triki.last_error}")
            _LOGGER.info("%s: cat mode without Triki: %s", self.name, self.triki.last_error)
            self._changed()
            return False
        finally:
            feeder.cancel()
            try:
                await feeder
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - only keeps the car fed
                pass
        self.triki_in_session = True
        self._changed()
        return True

    async def _hold_neutral(self, client: BleakClient, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self._stop_cat.is_set() and client.is_connected:
            await self._write(client, neutral(self.lights))
            await asyncio.sleep(FRAME_INTERVAL_S)

    def _new_reflex(self) -> Reflex:
        return Reflex(cruise_max=self.cat_max, max_escapes=self.triki_max_escapes)

    def _drive(self) -> tuple[int, int]:
        return self._last_cmd.throttle, self._last_cmd.steer

    @callback
    def _on_triki_wake(self) -> None:
        """Its button woke the cap (a sleeping cap advertises only after a press)."""
        self._fire("triki_button", "wake")
        if self.triki_button_cat and not self.cat_active:
            _LOGGER.info("%s: Triki button, starting cat mode", self.name)
            self.async_start_cat()

    @callback
    def _on_triki_link(self, linked: bool, fresh: bool) -> None:
        """The cap dropped out of the session or came (back) into it."""
        self.triki_in_session = linked
        if linked:
            if self._reflex is None:
                self._reflex = self._new_reflex()
            if fresh:
                self._triki_hold_until = time.monotonic() + TRIKI_JOIN_HOLD_S
            _LOGGER.info("%s: Triki %s", self.name, "joined cat mode" if fresh else "back in cat mode")
        elif (reflex := self._reflex) is not None and reflex.paused:
            # It can't tell any more whether the car is back on its wheels.
            reflex.on_upright(int((time.monotonic() - self._session_t0) * 1000))
        self._changed()

    @callback
    def _on_triki_listen_press(self) -> None:
        """A press while the cap is still linked after a session."""
        self._fire("triki_button", "press")
        if self.triki_button_cat and not self.cat_active:
            _LOGGER.info("%s: Triki button, starting cat mode again", self.name)
            self.async_start_cat()

    @callback
    def _on_triki_event(self, ev: TrikiEvent) -> None:
        now_ms = int((time.monotonic() - self._session_t0) * 1000)
        reflex = self._reflex
        if ev.kind == "button":
            self._fire("triki_button", "press")
            if self.triki_button_cat and self.cat_active:
                _LOGGER.info("%s: Triki button, stopping cat mode", self.name)
                self._stop_cat.set()
            return
        attrs: dict = {}
        if ev.kind == "wall":
            attrs = {"force_g": ev.force_g, "vector": list(ev.vector)}
            _LOGGER.debug("%s: wall %.1f g %s", self.name, ev.force_g, ev.vector)
            if reflex is not None and self.triki_react:
                reflex.on_wall(now_ms, self._last_cmd.throttle)
        elif ev.kind == "stuck":
            attrs = {"direction": "forward" if ev.direction > 0 else "reverse"}
            _LOGGER.debug("%s: stuck going %s", self.name, attrs["direction"])
            if reflex is not None and self.triki_react:
                # The same escape, the other way; it is already at the wall, so a longer one.
                reflex.on_wall(now_ms, ev.direction, min_level=1)
        elif ev.kind == "tipped" and reflex is not None:
            reflex.on_tipped(now_ms)  # safety: always, even with reactions off
        elif ev.kind == "upright" and reflex is not None:
            reflex.on_upright(now_ms)
        detail = f" {ev.force_g:.1f} g" if ev.kind == "wall" else f" {attrs['direction']}" if ev.kind == "stuck" else ""
        level = f", escape level {reflex.level}, streak {reflex.streak}" if reflex is not None else ""
        self._note(f"triki {ev.kind}{detail} at {now_ms / 1000:.1f} s{level}")
        self._fire("triki_impact", ev.kind, attrs)
        self._changed()

    async def _run_battery_check(self) -> None:
        client: BleakClient | None = None
        try:
            async with self._session_lock:
                self._note("battery check")
                client = await self._connect()
                self.status = STATUS_BATTERY
                self._changed()
                deadline = time.monotonic() + BATTERY_WAIT_S
                # Keep feeding neutral frames while waiting (like the official app).
                while not self._battery_event.is_set() and time.monotonic() < deadline:
                    if not client.is_connected:
                        raise CarUnreachable("polaczenie zerwane w trakcie pomiaru")
                    await self._write(client, neutral(self.lights))
                    try:
                        await asyncio.wait_for(self._battery_event.wait(), timeout=0.2)
                    except TimeoutError:
                        pass
                if not self._battery_event.is_set():
                    raise CarUnreachable("brak odczytu baterii")
                self.status = STATUS_IDLE
        except asyncio.CancelledError:
            self.status = STATUS_IDLE
            raise
        except Exception as err:  # noqa: BLE001
            self._fail(err)
        finally:
            if client is not None:
                await self._disconnect(client)
            self._changed()
