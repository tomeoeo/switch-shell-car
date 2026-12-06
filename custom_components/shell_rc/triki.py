"""Zabka Triki IMU cap on the car: protocol, frames, impact detection, escapes.

Pure Python, no Home Assistant imports (unit-tested in tests-ha/).
Measurements: docs/research/triki-wyniki.md. Design: docs/research/triki-integracja.md.
Protocol (community reverse engineering): github.com/Maku-hub/TrikiScope,
github.com/elenium3/ha-triki.

Nordic UART service; we write only START, STOP (RX) and the LED bit (CTRL).
A single 0x42 on RX reboots the cap into DFU mode: never write anything else.

Frame (14 bytes): 22 | button(0/1) | gyro x y z | accel x y z (int16 LE)
  gyro +-2000 dps -> 14.286 LSB per deg/s, accel +-16 g -> 2048 LSB per g
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
import math
import struct

from .protocol import NEUTRAL, SPEED_MAX, DriveCmd

NUS_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
CTRL_UUID = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"  # bit 0 = green LED
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"
FIRMWARE_UUID = "00002a26-0000-1000-8000-00805f9b34fb"

RATE_HZ = 208  # at 104 Hz a wall hit is often a single, flattened frame
STOP = bytes.fromhex("20000000000000")
LED_ON = b"\x01"
LED_OFF = b"\x00"

FRAME_LEN = 14
HEADER = 0x22
GYRO_LSB_PER_DPS = 1000 / 70
ACCEL_LSB_PER_G = 2048.0
SKIP_FRAMES = 20  # start-up noise (measured: 4 bad frames)

DEFAULT_THRESHOLD_G = 4.5  # 208 Hz: driving <= 2.9 g, weakest wall hit 7.5 g (horizontal)


def start_command(rate_hz: int = RATE_HZ) -> bytes:
    """0x20, accel +-16 g, gyro +-2000 dps, rate (u16 LE each), flags 0x03."""
    if rate_hz not in (26, 52, 104, 208):
        raise ValueError(f"unsupported rate {rate_hz}")
    return bytes([0x20]) + struct.pack("<HHH", 16, 2000, rate_hz) + b"\x03"


def is_triki_name(name: str | None) -> bool:
    return bool(name) and name.startswith("Triki")


@dataclass(frozen=True, slots=True)
class Sample:
    gx: float
    gy: float
    gz: float
    ax: float
    ay: float
    az: float
    button: bool

    @classmethod
    def from_frame(cls, f: bytes) -> Sample:
        gx, gy, gz, ax, ay, az = struct.unpack_from("<6h", f, 2)
        return cls(
            gx / GYRO_LSB_PER_DPS,
            gy / GYRO_LSB_PER_DPS,
            gz / GYRO_LSB_PER_DPS,
            ax / ACCEL_LSB_PER_G,
            ay / ACCEL_LSB_PER_G,
            az / ACCEL_LSB_PER_G,
            f[1] == 1,
        )


class FrameParser:
    """Rebuilds frames from notifications (20/20/16 B, frames split across them).

    "22 00" also occurs inside data (a raw value of 34), so after losing sync a
    frame boundary is accepted only when another header follows 14 bytes later.
    """

    def __init__(self, skip: int = SKIP_FRAMES) -> None:
        self._buf = bytearray()
        self._synced = False
        self._skip = skip
        self.frames = 0
        self.dropped = 0

    @staticmethod
    def _header(buf: bytearray, i: int) -> bool:
        return buf[i] == HEADER and buf[i + 1] in (0, 1)

    def push(self, data: bytes) -> list[Sample]:
        buf = self._buf
        buf += data
        out: list[Sample] = []
        while True:
            if self._synced:
                if len(buf) < 2:
                    break
                if not self._header(buf, 0):
                    self._synced = False
                    continue
                if len(buf) < FRAME_LEN:
                    break
                frame = bytes(buf[:FRAME_LEN])
                del buf[:FRAME_LEN]
                self.frames += 1
                if self._skip > 0:
                    self._skip -= 1
                else:
                    out.append(Sample.from_frame(frame))
                continue
            # Not synced: find a header confirmed by the next one.
            i = 0
            found = -1
            while i + FRAME_LEN + 1 < len(buf):
                if self._header(buf, i) and self._header(buf, i + FRAME_LEN):
                    found = i
                    break
                i += 1
            if found >= 0:
                self.dropped += found
                del buf[:found]
                self._synced = True
                continue
            # Keep a tail that may still become a confirmed header.
            keep = min(len(buf), FRAME_LEN + 1)
            self.dropped += len(buf) - keep
            del buf[: len(buf) - keep]
            break
        return out


def _norm(v: tuple[float, float, float]) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = _norm(v)
    return (0.0, 0.0, 1.0) if n < 1e-6 else (v[0] / n, v[1] / n, v[2] / n)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class Calibration:
    """Gravity direction while the car stands still at the start of a session.

    Works for a cap glued on at an angle. If it never keeps still, the mean
    acceleration over max_s is taken instead.
    """

    def __init__(self, rate_hz: int = RATE_HZ, still_s: float = 0.4, max_s: float = 2.0) -> None:
        self._window = max(4, int(still_s * rate_hz))
        self._max = int(max_s * rate_hz)
        self._recent: deque[Sample] = deque(maxlen=self._window)
        self._sum = [0.0, 0.0, 0.0]
        self._n = 0
        self.gravity: tuple[float, float, float] | None = None
        self.still = False

    @property
    def done(self) -> bool:
        return self.gravity is not None

    def feed(self, s: Sample) -> bool:
        if self.gravity is not None:
            return True
        self._recent.append(s)
        self._sum[0] += s.ax
        self._sum[1] += s.ay
        self._sum[2] += s.az
        self._n += 1
        if len(self._recent) == self._window:
            mags = [_norm((r.ax, r.ay, r.az)) for r in self._recent]
            mean = sum(mags) / len(mags)
            spread = max(mags) - min(mags)
            rot = max(max(abs(r.gx), abs(r.gy), abs(r.gz)) for r in self._recent)
            if 0.85 < mean < 1.15 and spread < 0.15 and rot < 15:
                w = self._window
                self.gravity = _unit(
                    (
                        sum(r.ax for r in self._recent) / w,
                        sum(r.ay for r in self._recent) / w,
                        sum(r.az for r in self._recent) / w,
                    )
                )
                self.still = True
                return True
        if self._n >= self._max:
            self.gravity = _unit((self._sum[0], self._sum[1], self._sum[2]))
            return True
        return False


@dataclass(frozen=True)
class TrikiEvent:
    kind: str  # "wall", "stuck", "tipped", "upright", "button"
    force_g: float = 0.0
    vector: tuple[float, float, float] = (0.0, 0.0, 0.0)  # horizontal accel at the peak, sensor axes
    direction: int = 0  # stuck: the throttle that got nowhere (1 forward, -1 reverse)


@dataclass
class Peak:
    force_g: float
    moving: bool


class ImpactDetector:
    """Wall hits, tipping over and the button, from 208 Hz samples.

    Only the horizontal part of the acceleration counts (gravity removed with
    the calibrated direction): bumps and thresholds give up to 6.5 g vertically
    while plain driving stays <= 2.9 g horizontally.
    """

    PEAK_FLOOR_G = 2.0  # excursions above this are kept for tuning the threshold
    WINDOW = 5  # frames after the first crossing to find the peak (~24 ms)
    REFRACTORY_S = 0.4
    COAST_S = 0.3  # the car still rolls this long after the motor stops
    TIP_ANGLE = 50.0
    TIP_S = 0.3
    FREEFALL_G = 0.3
    FREEFALL_FRAMES = 3
    UPRIGHT_ANGLE = 20.0
    UPRIGHT_S = 1.0

    def __init__(self, threshold_g: float = DEFAULT_THRESHOLD_G, rate_hz: int = RATE_HZ, stuck: bool = False) -> None:
        self.threshold_g = threshold_g
        self.rate_hz = rate_hz
        self.calibration = Calibration(rate_hz)
        self.stuck = StuckDetector(rate_hz) if stuck else None
        self.peaks: deque[Peak] = deque(maxlen=20)
        self.walls = 0
        self.strongest_g = 0.0
        self.tipped = False
        self._n = 0
        self._button = False
        self._last_moving = -10**9
        self._refractory_until = -1
        self._pending: tuple[int, float, tuple[float, float, float]] | None = None  # start, peak, vector
        self._exc_peak = 0.0
        self._exc_moving = False
        self._exc_quiet = 0
        self._lp: tuple[float, float, float] | None = None
        self._tilt_frames = 0
        self._fall_frames = 0
        self._upright_frames = 0

    def _frames(self, seconds: float) -> int:
        return max(1, int(seconds * self.rate_hz))

    def feed(self, s: Sample, moving: int, steer: int = 0) -> list[TrikiEvent]:
        """moving: the throttle sent to the car (-1, 0, 1; a bool works too)."""
        events: list[TrikiEvent] = []
        if s.button and not self._button:
            events.append(TrikiEvent("button"))
        self._button = s.button
        if not self.calibration.feed(s) or self.calibration.gravity is None:
            return events
        g = self.calibration.gravity
        n = self._n = self._n + 1
        if moving:
            self._last_moving = n
        rolling = n - self._last_moving <= self._frames(self.COAST_S)

        a = (s.ax, s.ay, s.az)
        along = _dot(a, g)
        h = (a[0] - along * g[0], a[1] - along * g[1], a[2] - along * g[2])
        mag = _norm(h)

        # Excursions above 2 g, for the "peaks" diagnostics.
        if mag >= self.PEAK_FLOOR_G:
            self._exc_peak = max(self._exc_peak, mag)
            self._exc_moving = self._exc_moving or rolling
            self._exc_quiet = 0
        elif self._exc_peak:
            self._exc_quiet += 1
            if self._exc_quiet >= 3:
                self.peaks.append(Peak(round(self._exc_peak, 1), self._exc_moving))
                self._exc_peak = 0.0
                self._exc_moving = False

        # Wall hit: first crossing while driving, peak over the next frames.
        if self._pending is not None:
            start, peak, vec = self._pending
            if mag > peak:
                self._pending = (start, mag, h)
            if n - start >= self.WINDOW:
                _, peak, vec = self._pending
                self._pending = None
                self.walls += 1
                self.strongest_g = max(self.strongest_g, peak)
                events.append(TrikiEvent("wall", round(peak, 1), tuple(round(x, 2) for x in vec)))
        elif mag >= self.threshold_g and rolling and n >= self._refractory_until and not self.tipped:
            self._pending = (n, mag, h)
            self._refractory_until = n + self._frames(self.REFRACTORY_S)

        events.extend(self._tip(a, g))
        if self.stuck is not None and (ev := self.stuck.feed(s, g, h, int(moving), steer, self.tipped)):
            events.append(ev)
        return events

    def _tip(self, a: tuple[float, float, float], g: tuple[float, float, float]) -> list[TrikiEvent]:
        alpha = 1.0 / (0.2 * self.rate_hz)
        lp = self._lp = (
            a
            if self._lp is None
            else (
                self._lp[0] + alpha * (a[0] - self._lp[0]),
                self._lp[1] + alpha * (a[1] - self._lp[1]),
                self._lp[2] + alpha * (a[2] - self._lp[2]),
            )
        )
        cos = max(-1.0, min(1.0, _dot(_unit(lp), g)))
        angle = math.degrees(math.acos(cos))
        total = _norm(a)
        self._fall_frames = self._fall_frames + 1 if total < self.FREEFALL_G else 0
        if not self.tipped:
            self._tilt_frames = self._tilt_frames + 1 if angle > self.TIP_ANGLE else 0
            if self._tilt_frames >= self._frames(self.TIP_S) or self._fall_frames >= self.FREEFALL_FRAMES:
                self.tipped = True
                self._upright_frames = 0
                self._pending = None
                return [TrikiEvent("tipped")]
            return []
        upright = angle < self.UPRIGHT_ANGLE and 0.8 < total < 1.2
        self._upright_frames = self._upright_frames + 1 if upright else 0
        if self._upright_frames >= self._frames(self.UPRIGHT_S):
            self.tipped = False
            self._tilt_frames = 0
            return [TrikiEvent("upright")]
        return []


class StuckDetector:
    """The wheels are driven but the car goes nowhere (pushing a wall, wedged).

    A wall touched slowly stays under the hit threshold, and the car would keep
    pushing until the autopilot happens to back off. Three signs:
    - no start: 0.4 s after the motor starts (or reverses), a free car has picked
      up speed; one against a wall has not, even with its wheels spinning. Speed
      is the integral of the smoothed horizontal acceleration, minus what it read
      just before (tilt and bias);
    over 0.25 s windows:
    - turning: the steering is on, yet the car does not rotate about the vertical;
    - quiet: as still as standing, where rolling on a floor shakes the body. The
      levels of standing and of driving are learned in each session (driving from
      windows where the car turned, so it surely moved); until then only the
      turning sign counts.
    Pushing time adds up over segments in the same direction (pauses in between
    do not reset it); any window where the car moves does.
    """

    WINDOW_S = 0.25
    SETTLE_S = 0.5  # after starting or changing direction the car is still getting going
    STEER_SETTLE_S = 0.5  # the whole window after the wheels have turned
    STOPPED_S = 0.8  # motor off this long: the car stands, a "rest" window
    STUCK_S = 0.75  # pushing without moving this long: stuck
    YAW_DPS = 8.0  # turning and less rotation than this: not moving
    MOVING_YAW_DPS = 16.0  # turning and this much rotation: surely moving
    QUIET = 0.3  # below rest + 30% of the way to the driving level: quiet
    LEARN_WINDOWS = 4  # driving windows needed before the quiet sign counts
    REST_GYRO_DPS = 2.0  # measured at rest: <= 2.2 dps per axis
    REST_VIB_G = 0.01
    ALPHA = 0.2  # learning rate of the levels
    PROBE_S = 0.4  # a start is judged this long after it
    START_DV = 0.12  # m/s gained by then, or it did not move
    G = 9.81

    def __init__(self, rate_hz: int = RATE_HZ) -> None:
        self.rate_hz = rate_hz
        self._win = max(1, int(self.WINDOW_S * rate_hz))
        self._n = 0
        self._dir = 0
        self._dir_since = 0
        self._steer = 0
        self._steer_since = 0
        self._lp: tuple[float, float, float] | None = None
        self._k = 0
        self._yaw = self._gyro = self._vib = 0.0
        self._stuck_s = 0.0
        self._stuck_dir = 0
        self.count = 0
        self.rest_gyro = self.REST_GYRO_DPS
        self.rest_vib = self.REST_VIB_G
        self.drive_gyro: float | None = None
        self.drive_vib: float | None = None
        self.drive_windows = 0
        self.last: tuple[float, float, float] | None = None  # yaw dps, wobble dps, vibration g
        self._probe_from: int | None = None  # frame of the start being judged
        self._probe_h0 = (0.0, 0.0, 0.0)
        self._probe_v = (0.0, 0.0, 0.0)
        self._probe_max = 0.0
        self.starts: deque[tuple[int, float]] = deque(maxlen=10)  # (direction, m/s) of recent starts

    def _frames(self, seconds: float) -> int:
        return max(1, int(seconds * self.rate_hz))

    def feed(
        self,
        s: Sample,
        g: tuple[float, float, float],
        h: tuple[float, float, float],
        throttle: int,
        steer: int,
        tipped: bool,
    ) -> TrikiEvent | None:
        n = self._n = self._n + 1
        d = (throttle > 0) - (throttle < 0)
        if d != self._dir:
            self._dir, self._dir_since = d, n
            self._probe_from = n if d != 0 else None
            self._probe_h0 = h if self._lp is None else self._lp
            self._probe_v = (0.0, 0.0, 0.0)
            self._probe_max = 0.0
        if steer != self._steer:
            self._steer, self._steer_since = steer, n
        # Vibration: horizontal acceleration minus its ~0.1 s average.
        alpha = 1.0 / (0.1 * self.rate_hz)
        lp = self._lp = (
            h
            if self._lp is None
            else (
                self._lp[0] + alpha * (h[0] - self._lp[0]),
                self._lp[1] + alpha * (h[1] - self._lp[1]),
                self._lp[2] + alpha * (h[2] - self._lp[2]),
            )
        )
        dv = (h[0] - lp[0], h[1] - lp[1], h[2] - lp[2])
        event = self._probe(n, lp, tipped)
        gyro = (s.gx, s.gy, s.gz)
        yaw = _dot(gyro, g)
        self._yaw += yaw
        # Wobble (pitch and roll): the yaw of a turn would hide a still car.
        self._gyro += _norm((gyro[0] - yaw * g[0], gyro[1] - yaw * g[1], gyro[2] - yaw * g[2]))
        self._vib += _dot(dv, dv)
        self._k += 1
        if self._k < self._win:
            return event
        k = self._k
        yaw, gyro_m, vib = abs(self._yaw / k), self._gyro / k, math.sqrt(self._vib / k)
        self._k = 0
        self._yaw = self._gyro = self._vib = 0.0
        self.last = (round(yaw, 1), round(gyro_m, 1), round(vib, 3))
        return self._window(n, yaw, gyro_m, vib, k / self.rate_hz, tipped) or event

    def _probe(self, n: int, lp: tuple[float, float, float], tipped: bool) -> TrikiEvent | None:
        if self._probe_from is None:
            return None
        h0, v, k = self._probe_h0, self._probe_v, self.G / self.rate_hz
        v = self._probe_v = (v[0] + (lp[0] - h0[0]) * k, v[1] + (lp[1] - h0[1]) * k, v[2] + (lp[2] - h0[2]) * k)
        self._probe_max = max(self._probe_max, _norm(v))
        if n - self._probe_from < self._frames(self.PROBE_S):
            return None
        self._probe_from = None
        if tipped:
            return None
        self.starts.append((self._dir, round(self._probe_max, 2)))
        if self._probe_max >= self.START_DV:
            self._stuck_s = 0.0
            return None
        return self._stuck()

    def _stuck(self) -> TrikiEvent:
        self._stuck_s = 0.0
        self.count += 1
        return TrikiEvent("stuck", direction=self._dir)

    def _learn(self, old: float | None, new: float) -> float:
        return new if old is None else old + self.ALPHA * (new - old)

    def _quiet(self, gyro: float, vib: float) -> bool:
        if self.drive_windows < self.LEARN_WINDOWS or self.drive_gyro is None or self.drive_vib is None:
            return False
        q_gyro = self.rest_gyro + self.QUIET * max(0.0, self.drive_gyro - self.rest_gyro)
        q_vib = self.rest_vib + self.QUIET * max(0.0, self.drive_vib - self.rest_vib)
        return gyro < q_gyro and vib < q_vib

    def _window(self, n: int, yaw: float, gyro: float, vib: float, dur_s: float, tipped: bool) -> TrikiEvent | None:
        if tipped:
            self._stuck_s = 0.0
            return None
        if self._dir == 0:
            if n - self._dir_since >= self._frames(self.STOPPED_S) and gyro < 3 * self.REST_GYRO_DPS:
                self.rest_gyro = self._learn(self.rest_gyro, gyro)
                self.rest_vib = self._learn(self.rest_vib, vib)
            return None
        if n - self._dir_since < self._frames(self.SETTLE_S):
            return None
        turning = self._steer != 0 and n - self._steer_since >= self._frames(self.STEER_SETTLE_S)
        if turning and yaw >= self.MOVING_YAW_DPS:
            self.drive_gyro = self._learn(self.drive_gyro, gyro)
            self.drive_vib = self._learn(self.drive_vib, vib)
            self.drive_windows += 1
        if not ((turning and yaw < self.YAW_DPS) or self._quiet(gyro, vib)):
            self._stuck_s = 0.0
            return None
        if self._dir != self._stuck_dir:
            self._stuck_s, self._stuck_dir = 0.0, self._dir
        self._stuck_s += dur_s
        if self._stuck_s + 1e-9 < self.STUCK_S:
            return None
        return self._stuck()


# Escape after a wall hit: (reverse ms, forward-turn ms, extra speed %) per level.
ESCAPE_LEVELS = ((400, 500, 0), (700, 900, 10), (1000, 1300, 20), (1000, 1300, 20))
ESCAPE_BRAKE_MS = 150
ESCAPE_MIN_SPEED = 50
ESCAPE_MAX_SPEED = 80
ESCALATE_WINDOW_MS = 6000  # a hit this soon after the last escape: it was too weak
TIPPED_GIVE_UP_MS = 10_000  # the car can't right itself
DEFAULT_MAX_ESCAPES = 8  # escapes in a row (each within 6 s of the last) before giving up


@dataclass
class Reflex:
    """Overrides the autopilot after a wall hit: brake, reverse turning, drive off.

    The car steers with a front motor, so reversing with the wheels to one side
    swings the nose to the other side; the forward part keeps turning that way.
    Without the hit direction (stage 1) the side alternates between escapes and
    is kept while escalating, except at the last level.
    """

    cruise_max: int = 60  # the cat's upper speed
    max_escapes: int = DEFAULT_MAX_ESCAPES  # 0 = never give up
    level: int = 0
    escapes: int = 0
    streak: int = 0  # escapes in a row, none of which got it free for 6 s
    trapped: bool = False  # under a sofa and the like: stop trying
    paused: bool = False
    _steps: list[tuple[DriveCmd, int]] = field(default_factory=list)  # (cmd, until_ms)
    _side: int = 1
    _last_end_ms: int | None = None
    _tipped_since: int | None = None
    _finished: bool = False

    @property
    def active(self) -> bool:
        return bool(self._steps)

    def on_wall(self, now_ms: int, throttle: int, min_level: int = 0) -> None:
        if self.paused:
            return
        if self.trapped:
            return
        recent = self.active or (
            self._last_end_ms is not None and now_ms - self._last_end_ms <= ESCALATE_WINDOW_MS
        )
        self.streak = self.streak + 1 if recent else 1
        if self.max_escapes and self.streak > self.max_escapes:
            self.trapped = True
            self._steps = []
            return
        if recent:
            self.level = min(self.level + 1, len(ESCAPE_LEVELS) - 1)
            if self.level == len(ESCAPE_LEVELS) - 1:
                self._side = -self._side
        else:
            self.level = 0
            self._side = -self._side
        self.level = max(self.level, min(min_level, len(ESCAPE_LEVELS) - 2))
        back_ms, turn_ms, boost = ESCAPE_LEVELS[self.level]
        speed = min(ESCAPE_MAX_SPEED, SPEED_MAX, max(self.cruise_max, ESCAPE_MIN_SPEED) + boost)
        away = -throttle if throttle else -1  # unknown direction: assume it was going forward
        t = now_ms + ESCAPE_BRAKE_MS
        steps = [(NEUTRAL, t)]
        t += back_ms
        steps.append((DriveCmd(away, self._side, speed), t))
        t += turn_ms
        steps.append((DriveCmd(-away, -self._side, speed), t))
        self._steps = steps
        self.escapes += 1

    def on_tipped(self, now_ms: int) -> None:
        self.paused = True
        self._steps = []
        self._tipped_since = now_ms

    def on_upright(self, now_ms: int) -> None:
        self.paused = False
        self._tipped_since = None
        self._finished = True  # start a fresh autopilot segment

    def give_up(self, now_ms: int) -> bool:
        return self._tipped_since is not None and now_ms - self._tipped_since >= TIPPED_GIVE_UP_MS

    def apply(self, cmd: DriveCmd, now_ms: int) -> DriveCmd:
        """The command to send instead of the autopilot's, if any."""
        if self.paused or self.trapped:
            return replace(NEUTRAL, lights=cmd.lights)
        while self._steps and now_ms >= self._steps[0][1]:
            self._steps.pop(0)
            if not self._steps:
                self._last_end_ms = now_ms
                self._finished = True
        if self._steps:
            return replace(self._steps[0][0], lights=cmd.lights)
        return cmd

    def take_finished(self) -> bool:
        """True once after an escape (or a pause) ended: start a new segment."""
        done, self._finished = self._finished, False
        return done
