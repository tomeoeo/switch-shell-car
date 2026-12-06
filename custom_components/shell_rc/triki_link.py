"""The Triki cap on the car: wake-up (= its button), session link, battery, LED.

Measured on firmware 3.2.1-A (docs/research/triki-wyniki.md):
- a sleeping cap does not advertise; only its button wakes it;
- awake, it advertises the same payload for ~180 s, then sleeps;
- connected without a stream it drops the link after ~180 s; a stream keeps it;
- after a disconnect it advertises again ~3 s later and sleeps ~177 s later.

So a press is seen only while the cap sleeps. After a session the link is kept
for a while instead (listening), so the next press is read from the stream.

During a session the cap comes and goes (range, a weak cell): cat mode drives on
without it and links it again whenever it advertises, also when it was asleep
at the start and is pressed later.

Home Assistant calls advertisement callbacks only when the advertised data
changes, which never happens here, so the last advertisement time is polled.
Timings that keep false wake-ups away come from github.com/elenium3/ha-triki.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import math
import time

from bleak import BleakClient
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .journal import Journal
from .triki import (
    BATTERY_LEVEL_UUID,
    CTRL_UUID,
    FIRMWARE_UUID,
    LED_OFF,
    LED_ON,
    NUS_RX_UUID,
    NUS_TX_UUID,
    RATE_HZ,
    STOP,
    FrameParser,
    ImpactDetector,
    TrikiEvent,
    is_triki_name,
    start_command,
)

_LOGGER = logging.getLogger(__name__)

STATE_ASLEEP = "asleep"
STATE_AWAKE = "awake"
STATE_LISTENING = "listening"  # linked after a session, waiting for a press
STATE_CONNECTED = "connected"
STATE_STREAMING = "streaming"
STATES = [STATE_ASLEEP, STATE_AWAKE, STATE_LISTENING, STATE_CONNECTED, STATE_STREAMING]

POLL_S = 1.0
FRESH_S = 5.0  # an advert this fresh: awake right now (connectable)
SLEEP_GAP_S = 15.0  # this long without adverts...
DOZE_MIN_S = 165.0  # ...and at least this long after waking: asleep (sooner = missed adverts)
WAKE_GAP_S = 6.0  # silent from about when it dozes off, then back: pressed again
STREAM_WATCHDOG_S = 3.0  # it can accept the link and still not stream
STREAM_LOST_S = 3.0  # no data this long on a live link: the stream died
WATCH_S = 1.0
STOP_TIMEOUT_S = 2.0
LED_TIMEOUT_S = 2.0
LED_BACKOFF_S = 5.0  # after 3 failed LED writes in a row, pause the blink this long
BATTERY_WAIT_S = 10.0  # it re-measures only after STOP and pushes the value
BATTERY_SETTLE_S = 3.0  # the first value after STOP can still be the loaded one
BLINK_ON_S = 0.5
BLINK_OFF_S = 1.5
RETRY_S = 5.0  # a failed (re)link: try again after this, if it still advertises
DUP_S = 0.003  # identical chunks closer than this are one notification (seen via proxies)
DEFAULT_LINGER_MIN = 2  # listening for the button after a session
LISTEN_EVERY_S = 4.0  # while listening: a short LED flash this often
LISTEN_FLASH_S = 0.15
PRESS_IGNORE_S = 1.0  # the press that ended the session may still be held
TIDY_S = 20.0  # the session ended with the cap out of reach: look for it at least this long


class TrikiUnavailable(Exception):
    """The cap is asleep, out of range or would not stream."""


def advert_age(info_time: float, mono: float) -> float:
    """Seconds since an advert; service_info.time is monotonic (wall-clock accepted too)."""
    age = time.time() - info_time if info_time > mono + 1e6 else mono - info_time
    return max(0.0, age)


class TrikiLink:
    """One cap, owned by one car entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        on_change: Callable[[], None],
        on_wake: Callable[[], None],
        journal: Journal | None = None,
        car_busy: Callable[[], bool] = lambda: False,
    ) -> None:
        self.hass = hass
        self.journal = journal or Journal()
        self._car_busy = car_busy  # the car is connecting: one radio, the car goes first
        self.address = address
        self.name = "Triki"
        self._on_change = on_change
        self._on_wake = on_wake
        self.state = STATE_ASLEEP
        self.rssi: int | None = None
        self.battery: int | None = None
        self.battery_checked: datetime | None = None
        self.firmware: str | None = None
        self.last_seen: datetime | None = None  # last advertisement heard
        self.last_wake: datetime | None = None  # last button wake-up noticed
        self.detector: ImpactDetector | None = None
        self.last_error: str | None = None
        self.reconnects = 0
        self._known = False
        self._last_heard: float | None = None
        self._awake_since = -math.inf
        self._silence_from: float | None = None  # last advert before a silence that just ended
        self._client: BleakClient | None = None
        self._session = False
        self._parser = FrameParser()
        self._first_frame = asyncio.Event()
        self._on_event: Callable[[TrikiEvent], None] | None = None
        self._drive: Callable[[], tuple[int, int]] = lambda: (0, 0)  # throttle, steer sent to the car
        self._on_press: Callable[[], None] | None = None
        self._linger: asyncio.Task | None = None
        self._listen_since = 0.0
        self._has_battery = False
        self._stopped = False
        self._battery_after_stop: int | None = None
        self._battery_after_stop_at = 0.0
        self._last_chunk = b""
        self._last_chunk_at = 0.0
        self._last_data_at = 0.0
        self._keep: asyncio.Task | None = None
        self._retry_at = 0.0
        self._threshold = 4.5
        self._on_link: Callable[[bool, bool], None] | None = None  # (linked, fresh calibration)
        self.drops = 0  # links lost (or streams died) in the current or last session
        self._unsubs: list[CALLBACK_TYPE] = []
        self._tasks: set[asyncio.Task] = set()
        self._blink: asyncio.Task | None = None

    # ------------------------------------------------------------------ wake-up

    async def async_start(self) -> None:
        self._unsubs.append(async_track_time_interval(self.hass, self._poll, timedelta(seconds=POLL_S)))
        self._poll()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._session = False
        for task in list(self._tasks):
            task.cancel()
        if self._blink is not None:
            self._blink.cancel()
        if self._linger is not None:
            self._linger.cancel()
            self._linger = None
        if self._keep is not None:
            self._keep.cancel()
            self._keep = None
        client = self._client
        if client is not None:
            try:
                await asyncio.wait_for(client.write_gatt_char(NUS_RX_UUID, STOP, response=False), STOP_TIMEOUT_S)
            except Exception:  # noqa: BLE001 - shutting down
                pass
            await self._drop(client)

    def _age(self) -> float:
        return math.inf if self._last_heard is None else time.monotonic() - self._last_heard

    @callback
    def _refresh(self) -> None:
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=False)
        if info is None or (info.rssi is not None and info.rssi <= -127):  # stale cache entries
            return
        if is_triki_name(info.name):
            self.name = info.name
        mono = time.monotonic()
        heard = mono - advert_age(info.time, mono)
        if self._last_heard is None or heard > self._last_heard:
            if self._last_heard is not None and heard - self._last_heard >= WAKE_GAP_S:
                self._silence_from = self._last_heard
            self._last_heard = heard
            self.rssi = info.rssi
            self.last_seen = dt_util.utcnow() - timedelta(seconds=mono - heard)

    @callback
    def _poll(self, _now: datetime | None = None) -> None:
        self._refresh()
        silence_from, self._silence_from = self._silence_from, None
        if self.state in (STATE_CONNECTED, STATE_STREAMING, STATE_LISTENING):
            return
        age = self._age()
        before = self.state
        woke = False
        if not self._known:
            # Unknown history (HA just started): never a press, and as if just woken.
            self._known = True
            self.state = STATE_AWAKE if age <= SLEEP_GAP_S else STATE_ASLEEP
            self._awake_since = time.monotonic()
        elif self.state == STATE_ASLEEP and age <= FRESH_S:
            woke = True
        elif (
            self.state == STATE_AWAKE
            and age <= FRESH_S
            and silence_from is not None
            and silence_from - self._awake_since >= DOZE_MIN_S
        ):
            # It fell asleep and was pressed again before we called it asleep.
            woke = True
        elif (
            self.state == STATE_AWAKE
            and age > SLEEP_GAP_S
            and time.monotonic() - self._awake_since >= DOZE_MIN_S
        ):
            self.state = STATE_ASLEEP
        if woke:
            self.state = STATE_AWAKE
            self._awake_since = time.monotonic()
            self.last_wake = dt_util.utcnow()
        if self.state != before or woke:
            _LOGGER.debug("%s: %s -> %s (advert age %.1f s)", self.name, before, self.state, age)
            self._on_change()
        if woke:
            self._note(f"woken up (button), rssi {self.rssi}")
            _LOGGER.info("%s: woken up (button), rssi %s", self.name, self.rssi)
            self._on_wake()

    def awake_now(self) -> bool:
        self._refresh()
        return self.state == STATE_AWAKE and self._age() <= FRESH_S

    def _note(self, what: str) -> None:
        self.journal.note("triki", what)

    @callback
    def give_way(self) -> None:
        """The car is about to connect: drop a post-session relink still looking for the cap.

        It is only there to switch the LED off; a car connect running next to a cap
        connect on the one adapter fails (incomplete services, "Not connected"). A
        listening link stays: the session takes it over.
        """
        task = self._linger
        if task is not None and self.state != STATE_LISTENING:
            self._note("relink dropped, the car connects")
            task.cancel()
            self._linger = None

    # ------------------------------------------------------------------ session

    @property
    def streaming(self) -> bool:
        return self.state == STATE_STREAMING

    async def async_open(
        self,
        on_event: Callable[[TrikiEvent], None],
        drive: Callable[[], tuple[int, int]],
        threshold_g: float,
        on_link: Callable[[bool, bool], None] | None = None,
    ) -> None:
        """Connect and start the stream (or take over a listening link).

        Raises TrikiUnavailable (or BLE errors); then call async_follow.
        """
        listening = self.state == STATE_LISTENING and self._client is not None and self._client.is_connected
        if not listening and not self.awake_now():
            raise TrikiUnavailable("Triki spi (nacisnij przycisk, dolaczy do sesji)")
        self._begin(on_event, drive, threshold_g, on_link)
        self.detector = ImpactDetector(threshold_g, stuck=True)
        if listening:
            self.state = STATE_STREAMING
            self._on_change()
        else:
            try:
                await self._connect_and_stream()
            except BaseException:
                self._session = False
                raise
        self._start_tasks()

    def async_follow(
        self,
        on_event: Callable[[TrikiEvent], None],
        drive: Callable[[], tuple[int, int]],
        threshold_g: float,
        on_link: Callable[[bool, bool], None] | None = None,
    ) -> None:
        """A session started without the cap (asleep, out of range): link it once it shows up."""
        last_error = self.last_error
        self._begin(on_event, drive, threshold_g, on_link)
        self.last_error = last_error
        self.detector = None  # calibrated when it joins
        self._start_tasks()

    def _begin(self, on_event, drive, threshold_g, on_link) -> None:
        if self._linger is not None:
            self._linger.cancel()
            self._linger = None
        self._session = True
        self.reconnects = 0
        self.drops = 0
        self.last_error = None
        self._retry_at = 0.0
        self._on_event = on_event
        self._on_press = None
        self._drive = drive
        self._threshold = threshold_g
        self._on_link = on_link

    def _start_tasks(self) -> None:
        self._blink = self.hass.async_create_background_task(self._blink_loop(), f"shell_rc triki led {self.address}")
        if self._keep is None or self._keep.done():
            self._keep = self.hass.async_create_background_task(
                self._keep_loop(), f"shell_rc triki keep {self.address}"
            )

    async def _connect_and_stream(self) -> None:
        device = bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)
        if device is None:
            raise TrikiUnavailable("Triki niewidoczny")
        self.state = STATE_CONNECTED
        self._on_change()
        self._note("connecting")
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                device,
                self.name,
                disconnected_callback=self._on_disconnect,
                max_attempts=2,
            )
        except BaseException as err:
            self._note(f"connect failed: {type(err).__name__}: {err}")
            self._set_awake()
            raise
        self._client = client
        try:
            services = client.services
            if services.get_characteristic(NUS_RX_UUID) is None or services.get_characteristic(NUS_TX_UUID) is None:
                try:
                    await client.clear_cache()
                except Exception:  # noqa: BLE001
                    pass
                raise TrikiUnavailable("Triki: niepelna lista uslug BLE")
            if self.firmware is None and services.get_characteristic(FIRMWARE_UUID) is not None:
                try:
                    self.firmware = bytes(await client.read_gatt_char(FIRMWARE_UUID)).decode(errors="replace")
                except Exception:  # noqa: BLE001 - nice to have
                    pass
            self._parser = FrameParser()
            self._first_frame = asyncio.Event()
            self._stopped = False
            self._battery_after_stop = None
            await client.start_notify(NUS_TX_UUID, self._on_data)
            self._has_battery = services.get_characteristic(BATTERY_LEVEL_UUID) is not None
            if self._has_battery:
                try:
                    await client.start_notify(BATTERY_LEVEL_UUID, self._on_battery)
                except Exception:  # noqa: BLE001 - the battery is optional
                    self._has_battery = False
            await client.write_gatt_char(NUS_RX_UUID, start_command(RATE_HZ), response=False)
            try:
                await asyncio.wait_for(self._first_frame.wait(), STREAM_WATCHDOG_S)
            except TimeoutError as err:
                raise TrikiUnavailable("Triki nie wysyla danych") from err
        except BaseException as err:
            self._note(f"stream setup failed: {type(err).__name__}: {err}")
            await self._drop(client)
            raise
        self._last_data_at = time.monotonic()
        self.state = STATE_STREAMING
        self._on_change()
        self._note("streaming")

    async def async_linger(self, seconds: float, on_press: Callable[[], None]) -> None:
        """After a session: keep the link a while, so a press starts the next one at once.

        Once let go, the cap advertises for ~3 min and a press then can't be seen.
        Returns at once; the link is closed when the time is up.
        """
        client = self._client
        linked = client is not None and client.is_connected and self.state == STATE_STREAMING
        if not linked and self.drops:
            # It dropped out mid-session and its LED stays as the blink left it (on, often)
            # until it sleeps. Link it once more when it is back: LED off, then listen.
            self._note("session over while not linked: relink to switch the LED off")
            await self._end_session()
            self._linger = self.hass.async_create_background_task(
                self._relink(seconds, on_press), f"shell_rc triki relink {self.address}"
            )
            return
        if seconds <= 0 or not linked:
            await self.async_close()
            return
        self._note(f"listening for the button {seconds:.0f} s")
        self._enter_listening(on_press)
        self._linger = self.hass.async_create_background_task(
            self._listen(seconds), f"shell_rc triki listen {self.address}"
        )

    def _enter_listening(self, on_press: Callable[[], None]) -> None:
        self._session = False
        if self._blink is not None:
            self._blink.cancel()
            self._blink = None
        self._on_event = None
        self._on_link = None
        self._on_press = on_press
        self._listen_since = time.monotonic()
        self.state = STATE_LISTENING
        self._on_change()

    async def _end_session(self) -> None:
        """Session over, nothing linked: stop the blink and the watcher (a half-made link is dropped)."""
        self._session = False
        self._on_event = None
        self._on_link = None
        if self._blink is not None:
            self._blink.cancel()
            self._blink = None
        keep, self._keep = self._keep, None
        if keep is not None and not keep.done():
            keep.cancel()
            await asyncio.wait((keep,), timeout=STOP_TIMEOUT_S)

    async def _relink(self, seconds: float, on_press: Callable[[], None]) -> None:
        """Find the cap that dropped out of the session (back in range) and switch its LED off.

        Looks for it for the linger time (at least TIDY_S); then listens for what is left
        of it, or lets go at once.
        """
        start = time.monotonic()
        give_up = start + max(seconds, TIDY_S)
        while True:
            if time.monotonic() >= give_up:
                self._linger = None
                self._note("relink: not back, its LED goes off when it sleeps")
                return
            if self._car_busy() or not self.awake_now():
                await asyncio.sleep(WATCH_S)
                continue
            if self.detector is None:
                self.detector = ImpactDetector(self._threshold, stuck=True)
            try:
                await self._connect_and_stream()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - try again while it advertises (noted)
                await asyncio.sleep(min(RETRY_S, max(0.0, give_up - time.monotonic())))
                continue
            break
        self._note("relink: back, LED off")
        left = start + seconds - time.monotonic()
        if left <= 0:
            self._linger = None  # async_close must not cancel this task
            await self.async_close()
            return
        self._enter_listening(on_press)
        if self._keep is None or self._keep.done():
            self._keep = self.hass.async_create_background_task(
                self._keep_loop(), f"shell_rc triki keep {self.address}"
            )
        await self._listen(left)

    async def _listen(self, seconds: float) -> None:
        """LED off with a short flash every few seconds, then let go."""
        end = time.monotonic() + seconds
        await self._led(LED_OFF)
        while self.state == STATE_LISTENING and (left := end - time.monotonic()) > 0:
            await asyncio.sleep(min(LISTEN_EVERY_S, left))
            if self.state == STATE_LISTENING and time.monotonic() < end:
                await self._led(LED_ON)
                await asyncio.sleep(LISTEN_FLASH_S)
                await self._led(LED_OFF)
        self._linger = None
        if self.state == STATE_LISTENING:
            self._note("listening: no press, letting go")
            await self.async_close()

    async def _led(self, value: bytes) -> None:
        client = self._client
        if client is None:
            return
        try:
            await asyncio.wait_for(client.write_gatt_char(CTRL_UUID, value, response=True), LED_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - cosmetic
            _LOGGER.debug("%s: LED write failed (%s)", self.name, err)

    async def async_close(self) -> None:
        """STOP, wait for the resting battery value, disconnect. Always lets go."""
        self._session = False
        self._on_press = None
        if self._linger is not None:
            self._linger.cancel()
            self._linger = None
        self._on_link = None
        if self._keep is not None:  # no data after STOP is expected
            self._keep.cancel()
            self._keep = None
        if self._blink is not None:
            self._blink.cancel()
            self._blink = None
        for task in list(self._tasks):
            task.cancel()
        client = self._client
        if client is None:
            return
        self._note("closing: LED off, STOP")
        try:
            if client.is_connected:
                try:
                    await asyncio.wait_for(client.write_gatt_char(CTRL_UUID, LED_OFF, response=True), LED_TIMEOUT_S)
                except Exception:  # noqa: BLE001 - cosmetic
                    pass
                await asyncio.wait_for(client.write_gatt_char(NUS_RX_UUID, STOP, response=False), STOP_TIMEOUT_S)
                self._stopped = True
                if self._has_battery:
                    await self._wait_battery(client)
        except Exception as err:  # noqa: BLE001 - best effort, the cap sleeps on its own
            _LOGGER.debug("%s: close: %s", self.name, err)
        finally:
            await self._drop(client)

    async def _wait_battery(self, client: BleakClient) -> None:
        deadline = time.monotonic() + BATTERY_WAIT_S
        while time.monotonic() < deadline and client.is_connected:
            if (
                self._battery_after_stop is not None
                and time.monotonic() - self._battery_after_stop_at >= BATTERY_SETTLE_S
            ):
                break
            await asyncio.sleep(0.2)
        if self._battery_after_stop is not None:
            self.battery = self._battery_after_stop
            self.battery_checked = dt_util.utcnow()
            _LOGGER.debug("%s: battery %s%%", self.name, self.battery)

    async def _drop(self, client: BleakClient) -> None:
        self._client = None  # the disconnect callback ignores clients we let go
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self._set_awake()

    def _set_awake(self) -> None:
        # After a link it advertises again for ~180 s: that is not a press.
        self.state = STATE_AWAKE
        self._awake_since = time.monotonic()
        self._on_change()

    @callback
    def _on_disconnect(self, client: BleakClient) -> None:
        if client is not self._client:
            return
        self._client = None
        self._link_lost("polaczenie z Triki zerwane")

    @callback
    def _link_lost(self, why: str) -> None:
        """Mid-session: cat mode drives on without it until it is back. Listening: let go."""
        if self._linger is not None and self.state == STATE_LISTENING:
            # (A relink still connecting fails and tries again on its own.)
            self._linger.cancel()
            self._linger = None
        self._on_press = None
        self._note(f"link lost ({why}){' in session' if self._session else ''}")
        self._set_awake()
        if not self._session:
            return
        self.drops += 1
        self.last_error = f"{why}, jazda bez Triki do powrotu"
        _LOGGER.info("%s: %s", self.name, self.last_error)
        if self._on_link is not None:
            self._on_link(False, False)
        self._on_change()

    async def _keep_loop(self) -> None:
        """For the whole session (and while listening after it).

        - A link can stay up while the cap stops sending: drop it.
        - Not linked but advertising (back in range, pressed): link it again.
        """
        while self._session or self.state == STATE_LISTENING:
            await asyncio.sleep(WATCH_S)
            client = self._client
            if client is not None:
                if (
                    self.state in (STATE_STREAMING, STATE_LISTENING)
                    and time.monotonic() - self._last_data_at > STREAM_LOST_S
                ):
                    self._client = None  # the disconnect callback ignores clients we let go
                    try:
                        await client.disconnect()
                    except Exception:  # noqa: BLE001
                        pass
                    self._link_lost("Triki przestal wysylac dane")
                continue
            if not self._session or time.monotonic() < self._retry_at:
                continue
            if self._car_busy() or not self.awake_now():
                continue
            fresh = self.detector is None
            if fresh:
                self.detector = ImpactDetector(self._threshold, stuck=True)
            try:
                await self._connect_and_stream()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - try again while it advertises
                self.last_error = f"{str(err) or type(err).__name__}, ponowie za {RETRY_S:.0f} s"
                self._retry_at = time.monotonic() + RETRY_S
                if fresh:
                    self.detector = None
                _LOGGER.info("%s: %s", self.name, self.last_error)
                self._on_change()
                continue
            if not self._session:  # the session ended meanwhile
                self._keep = None  # async_close must not cancel this task
                await self.async_close()
                return
            if not fresh:
                self.reconnects += 1
            _LOGGER.info("%s: %s", self.name, "joined the session" if fresh else "back in the session")
            if self._on_link is not None:
                self._on_link(True, fresh)

    # ------------------------------------------------------------------ data

    def _on_data(self, _sender, data: bytearray) -> None:
        now = time.monotonic()
        chunk = bytes(data)
        if chunk == self._last_chunk and now - self._last_chunk_at < DUP_S:
            return
        self._last_chunk, self._last_chunk_at = chunk, now
        self._last_data_at = now
        samples = self._parser.push(chunk)
        if self._parser.frames and not self._first_frame.is_set():
            self._first_frame.set()
        detector = self.detector
        if detector is None or not samples:
            return
        throttle, steer = self._drive() if self._session else (0, 0)
        events: list[TrikiEvent] = []
        for s in samples:
            events.extend(detector.feed(s, throttle, steer))
        if not events:
            return
        if self._session and self._on_event is not None:
            on_event = self._on_event
            for ev in events:
                self.hass.loop.call_soon_threadsafe(on_event, ev)
        elif (
            self.state == STATE_LISTENING
            and (on_press := self._on_press) is not None
            and now - self._listen_since >= PRESS_IGNORE_S
            and any(ev.kind == "button" for ev in events)
        ):
            self._note("pressed while listening")
            self.hass.loop.call_soon_threadsafe(on_press)

    def _on_battery(self, _sender, data: bytearray) -> None:
        # While streaming it reports a loaded figure (27% against 82% at rest).
        if not self._stopped or not data:
            return
        self._battery_after_stop = data[0]
        self._battery_after_stop_at = time.monotonic()

    async def _blink_loop(self) -> None:
        """Slow blink while cat mode runs, so you can see the session is on."""
        failures = 0
        while self._session:
            client = self._client
            if client is None or not self.streaming:
                await asyncio.sleep(0.5)
                continue
            try:
                await asyncio.wait_for(client.write_gatt_char(CTRL_UUID, LED_ON, response=True), LED_TIMEOUT_S)
                await asyncio.sleep(BLINK_ON_S)
                await asyncio.wait_for(client.write_gatt_char(CTRL_UUID, LED_OFF, response=True), LED_TIMEOUT_S)
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - writes fail now and then on a fresh link
                failures += 1
                _LOGGER.debug("%s: LED write failed (%s)", self.name, err)
                if failures >= 3:
                    # Busy link: pause the blink, but keep trying for the whole session.
                    _LOGGER.info("%s: LED writes keep failing, pausing the blink", self.name)
                    failures = 0
                    await asyncio.sleep(LED_BACKOFF_S)
            await asyncio.sleep(BLINK_OFF_S)
