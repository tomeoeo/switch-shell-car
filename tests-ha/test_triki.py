"""Triki cap: frames, calibration, impact detection, escapes (no Home Assistant)."""

from __future__ import annotations

import math
import struct

from custom_components.shell_rc.protocol import NEUTRAL
from custom_components.shell_rc.triki import (
    ESCALATE_WINDOW_MS,
    FrameParser,
    ImpactDetector,
    Reflex,
    Sample,
    StuckDetector,
    start_command,
)

RATE = 208


def frame(ax: float = 0.0, ay: float = 0.0, az: float = 1.0, button: bool = False, gz: float = 0.0) -> bytes:
    raw = [0, 0, int(gz * 1000 / 70), round(ax * 2048), round(ay * 2048), round(az * 2048)]
    raw = [max(-32768, min(32767, v)) for v in raw]
    return bytes([0x22, 1 if button else 0]) + struct.pack("<6h", *raw)


def chunks(data: bytes, sizes=(20, 20, 16)):
    i = k = 0
    while i < len(data):
        n = sizes[k % len(sizes)]
        yield data[i : i + n]
        i += n
        k += 1


def sample(ax=0.0, ay=0.0, az=1.0, button=False) -> Sample:
    return Sample(0.0, 0.0, 0.0, ax, ay, az, button)


def test_commands() -> None:
    assert start_command(208).hex() == "201000d007d00003"
    assert start_command(104).hex() == "201000d007680003"


def test_parser_split_frames_junk_and_header_inside_data() -> None:
    # ax raw 34 = bytes 22 00 inside the payload; a start ack (21 01) and junk in front.
    frames = [frame(ax=34 / 2048, az=1.0), frame(button=True), frame(ay=-2.0)] * 5
    data = bytes.fromhex("2101") + b"\x22\x00\x13" + b"".join(frames)
    parser = FrameParser(skip=0)
    out: list[Sample] = []
    for c in chunks(data):
        out += parser.push(c)
    assert len(out) == len(frames)
    assert math.isclose(out[0].ax, 34 / 2048, abs_tol=1e-6)
    assert [s.button for s in out[:3]] == [False, True, False]
    assert math.isclose(out[2].ay, -2.0, abs_tol=1e-3)


def test_parser_skips_startup_frames() -> None:
    parser = FrameParser()
    out = []
    for c in chunks(b"".join(frame() for _ in range(25))):
        out += parser.push(c)
    assert len(out) == 5


def calibrated(g=(0.0, 0.0, 1.0), threshold=4.5) -> ImpactDetector:
    det = ImpactDetector(threshold)
    for _ in range(int(0.5 * RATE)):
        det.feed(sample(*g), moving=False)
    assert det.calibration.done and det.calibration.still
    return det


def feed(det: ImpactDetector, samples, moving=True):
    events = []
    for s in samples:
        events += det.feed(s, moving)
    return events


def kinds(events):
    return [e.kind for e in events]


def test_wall_hit_horizontal_only() -> None:
    det = calibrated()
    driving = [sample(ax=2.5 * math.sin(i / 3), ay=0.8, az=1.0) for i in range(400)]  # <= 2.9 g
    assert feed(det, driving) == []
    bump = [sample(az=6.5)] * 4 + [sample()] * 50  # vertical: threshold, jump
    assert feed(det, bump) == []
    hit = [sample(ax=-3.0), sample(ax=-8.0), sample(ax=-11.0, ay=2.0), sample(ax=-5.0)] + [sample()] * 20
    events = feed(det, hit)
    assert kinds(events) == ["wall"]
    assert events[0].force_g == 11.2
    assert events[0].vector[0] < 0
    assert det.walls == 1 and det.strongest_g > 11
    assert det.peaks[-1].force_g >= 11 and det.peaks[-1].moving


def test_wall_needs_driving_or_rolling() -> None:
    det = calibrated()
    feed(det, [sample()] * 10, moving=True)
    rolling = [sample()] * int(0.2 * RATE) + [sample(ay=7.0)] + [sample()] * 10
    assert kinds(feed(det, rolling, moving=False)) == ["wall"]
    feed(det, [sample()] * RATE, moving=False)  # stood still for a second
    assert feed(det, [sample(ay=7.0)] + [sample()] * 10, moving=False) == []


def test_refractory() -> None:
    det = calibrated()
    spike = [sample(ax=8.0)] * 2
    close = spike + [sample()] * int(0.1 * RATE) + spike + [sample()] * 10
    assert kinds(feed(det, close)) == ["wall"]
    later = [sample()] * int(0.5 * RATE) + spike + [sample()] * 10
    assert kinds(feed(det, later)) == ["wall"]


def test_tilted_mount() -> None:
    t = math.radians(30)
    g = (math.sin(t), 0.0, math.cos(t))
    det = calibrated(g)
    assert feed(det, [sample(*g)] * 100) == []  # gravity alone is not horizontal
    hit = [sample(g[0], 7.0, g[2])] * 3 + [sample(*g)] * 10
    assert kinds(feed(det, hit)) == ["wall"]


def test_tipped_and_upright() -> None:
    det = calibrated()
    events = feed(det, [sample(ax=1.0, az=0.0)] * int(0.8 * RATE))  # on its side
    assert kinds(events) == ["tipped"]
    assert feed(det, [sample(ax=9.0)] * 3, moving=True) == []  # no wall hits while tipped
    events = feed(det, [sample()] * int(1.6 * RATE))
    assert kinds(events) == ["upright"]


def test_free_fall() -> None:
    det = calibrated()
    assert kinds(feed(det, [sample(0.0, 0.0, 0.05)] * 4)) == ["tipped"]


def test_button_edges() -> None:
    det = ImpactDetector()
    seq = [sample()] * 3 + [sample(button=True)] * 20 + [sample()] * 5 + [sample(button=True)] * 3
    assert kinds(feed(det, seq)) == ["button", "button"]


def test_escape_sequence() -> None:
    r = Reflex(cruise_max=60)
    cruise = NEUTRAL.__class__(1, 0, 40, lights=True)
    assert r.apply(cruise, 0) == cruise
    r.on_wall(1000, throttle=1)
    assert r.apply(cruise, 1050) == NEUTRAL.__class__(lights=True)  # brake
    back = r.apply(cruise, 1200)
    assert back.throttle == -1 and back.steer != 0 and back.speed == 60 and back.lights
    fwd = r.apply(cruise, 1000 + 150 + 400 + 100)
    assert fwd.throttle == 1 and fwd.steer == -back.steer
    assert not r.take_finished()
    assert r.apply(cruise, 1000 + 150 + 400 + 500) == cruise
    assert r.take_finished() and not r.take_finished()


def test_escape_from_reversing_goes_forward() -> None:
    r = Reflex()
    r.on_wall(0, throttle=-1)
    assert r.apply(NEUTRAL, 300).throttle == 1


def test_escalation_and_reset() -> None:
    r = Reflex(cruise_max=40)
    r.on_wall(0, 1)
    side = r.apply(NEUTRAL, 200).steer
    end = 150 + 400 + 500
    r.apply(NEUTRAL, end)  # escape over
    r.on_wall(end + 1000, 1)  # hit again soon: stronger, same side
    assert r.level == 1
    s1 = r.apply(NEUTRAL, end + 1000 + 200)
    assert s1.steer == side and s1.speed == 60  # max(40, 50) + 10
    assert r.apply(NEUTRAL, end + 1000 + 150 + 650).throttle == -1  # still reversing at 650 ms
    r.on_wall(end + 1100, 1)
    r.on_wall(end + 1200, 1)
    assert r.level == 3
    assert r.apply(NEUTRAL, end + 1200 + 200).steer == -side  # last level: the other side
    r.apply(NEUTRAL, end + 10_000)
    r.on_wall(end + 10_000 + ESCALATE_WINDOW_MS + 1, 1)
    assert r.level == 0


def test_tipped_pauses_and_gives_up() -> None:
    r = Reflex()
    r.on_wall(0, 1)
    r.on_tipped(100)
    assert r.apply(NEUTRAL.__class__(1, 0, 50), 200) == NEUTRAL
    assert not r.give_up(9_000)
    r.on_upright(5_000)
    assert r.take_finished()
    assert r.apply(NEUTRAL.__class__(1, 0, 50), 5_100).throttle == 1
    r.on_tipped(6_000)
    assert r.give_up(16_000)


def run(
    det: ImpactDetector,
    seconds: float,
    throttle: int = 1,
    steer: int = 0,
    yaw: float = 0.0,
    shake: float = 0.0,
    kick: float = 0.0,
):
    """Frames for `seconds`: rotation about the vertical, a floor's shake (+-shake g)
    and, for the first 0.2 s, the push of a car picking up speed (kick g)."""
    events = []
    for i in range(int(seconds * RATE)):
        a = shake if i % 2 else -shake
        push = kick if i < 0.2 * RATE else 0.0
        events += det.feed(Sample(a * 20, 0.0, yaw, a + push, 0.0, 1.0, False), throttle, steer)
    return events


def stuck_detector() -> ImpactDetector:
    det = ImpactDetector(stuck=True)
    run(det, 0.5, throttle=0)  # calibration
    return det


def test_stuck_turning_without_rotation() -> None:
    det = stuck_detector()
    assert run(det, 3.0, steer=1, yaw=60, shake=0.3, kick=0.3) == []  # turning: moving
    events = run(det, 1.3, steer=1, shake=0.3)  # wheels turned, no rotation: pushing a wall
    assert kinds(events) == ["stuck"] and events[0].direction == 1
    assert det.stuck.count == 1


def test_stuck_quiet_needs_learned_levels() -> None:
    det = stuck_detector()
    assert run(det, 3.0, kick=0.3) == []  # straight and smooth: unknown floor, no verdict yet
    run(det, 2.0, steer=-1, yaw=-50, shake=0.3)  # driving levels learned while turning
    assert det.stuck.drive_windows >= StuckDetector.LEARN_WINDOWS
    assert run(det, 1.0, shake=0.3) == []  # straight, shaking: rolling
    events = run(det, 1.4, throttle=-1, kick=-0.3)  # reversing, then as still as at rest
    assert kinds(events) == ["stuck"] and events[0].direction == -1


def test_start_that_goes_nowhere() -> None:
    det = stuck_detector()
    assert run(det, 0.5, kick=0.3, shake=0.3) == []  # picks up speed: fine
    run(det, 1.0, throttle=0)
    events = run(det, 0.45, shake=0.3)  # wheels spinning against a wall, no speed gained
    assert kinds(events) == ["stuck"] and events[0].direction == 1
    run(det, 1.0, throttle=0)
    assert run(det, 0.45, throttle=-1, kick=-0.3) == []  # backs off freely
    assert [d for d, _ in det.stuck.starts] == [1, 1, -1]
    assert det.stuck.starts[0][1] > 0.3 and det.stuck.starts[1][1] < 0.05


def test_no_stuck_while_tipped() -> None:
    det = stuck_detector()
    tipped = [Sample(0.0, 0.0, 0.0, 1.0, 0.0, 0.0, False)] * int(1.0 * RATE)
    assert kinds(feed(det, tipped)) == ["tipped"]
    assert [e for e in feed(det, tipped * 2) if e.kind == "stuck"] == []


def test_stuck_escape_starts_longer() -> None:
    r = Reflex(cruise_max=40)
    r.on_wall(0, throttle=1, min_level=1)
    assert r.level == 1
    assert r.apply(NEUTRAL, 150 + 650).throttle == -1  # still reversing at 650 ms


def test_gives_up_when_trapped() -> None:
    r = Reflex(max_escapes=3)
    t = 0
    for _ in range(3):  # each one ends, and it is stuck again within 6 s
        r.on_wall(t, throttle=1, min_level=1)
        t += 4000
        r.apply(NEUTRAL, t)
    assert r.streak == 3 and not r.trapped
    r.on_wall(t, throttle=1)
    assert r.trapped
    assert r.apply(NEUTRAL.__class__(1, 0, 50), t + 10) == NEUTRAL


def test_free_spell_resets_the_count() -> None:
    r = Reflex(max_escapes=2)
    r.on_wall(0, 1)
    r.apply(NEUTRAL, 3000)
    r.on_wall(4000, 1)
    r.apply(NEUTRAL, 8000)
    r.on_wall(8000 + ESCALATE_WINDOW_MS + 1, 1)  # it drove free for a while in between
    assert r.streak == 1 and not r.trapped
    assert not Reflex(max_escapes=0).trapped
