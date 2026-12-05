"""Triki probe: how the Zabka Triki IMU cap sleeps, wakes and streams.

Questions this answers before we build cat-mode collision detection on it:
  adv      - does it stop advertising when left alone (sleep)? does the
             button or a shake wake it? does the advert change on a press?
  session  - battery / device info, stream start, button flag (22 01),
             impact peaks, does the stop command stop the stream, how soon
             it advertises again after we disconnect.
  idle     - connected but not streaming: does it drop the link by itself?

Safety: the only bytes ever written are the documented START and STOP
commands to the NUS RX characteristic. Nothing else is written (a single
0x42 on RX reboots it into DFU mode). No SWD, no firmware.

    pip install bleak
    python research/triki_probe.py adv
    python research/triki_probe.py session
    python research/triki_probe.py idle

Every event goes to triki_probe_<mode>_<time>.jsonl in the current folder.
Protocol notes: https://github.com/Maku-hub/TrikiScope (README).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import struct
import sys
import time
from pathlib import Path

from bleak import BleakClient, BleakScanner

NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"
DEVICE_INFO = {
    "fw": "00002a26-0000-1000-8000-00805f9b34fb",
    "hw": "00002a27-0000-1000-8000-00805f9b34fb",
    "sw": "00002a28-0000-1000-8000-00805f9b34fb",
    "model": "00002a24-0000-1000-8000-00805f9b34fb",
    "maker": "00002a29-0000-1000-8000-00805f9b34fb",
}

# 0x20, accel +-16 g, gyro +-2000 dps, ODR (u16 LE), flags 0x03
def start_command(odr: int) -> bytes:
    return bytes([0x20]) + struct.pack("<HHH", 16, 2000, odr) + b"\x03"

STOP_COMMAND = bytes.fromhex("20000000000000")
GYRO_LSB_PER_DPS = 1000 / 70  # +-2000 dps
ACCEL_LSB_PER_G = 2048.0  # +-16 g
FRAME = 14


class Log:
    def __init__(self, mode: str) -> None:
        self.t0 = time.monotonic()
        self.path = Path(f"triki_probe_{mode}_{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
        self.f = self.path.open("w", encoding="utf-8")

    def t(self) -> float:
        return round(time.monotonic() - self.t0, 3)

    def event(self, kind: str, **data) -> None:
        self.f.write(json.dumps({"t": self.t(), "event": kind, **data}) + "\n")
        self.f.flush()

    def say(self, msg: str) -> None:
        print(f"[{self.t():7.1f}s] {msg}", flush=True)
        self.event("note", msg=msg)

    def close(self) -> None:
        self.f.close()
        print(f"\nLog: {self.path.resolve()}")


def adv_summary(dev, adv) -> dict:
    return {
        "address": dev.address,
        "name": adv.local_name or dev.name,
        "rssi": adv.rssi,
        "tx_power": adv.tx_power,
        "mfr": {str(k): v.hex() for k, v in adv.manufacturer_data.items()},
        "service_data": {k: v.hex() for k, v in adv.service_data.items()},
        "uuids": sorted(adv.service_uuids),
    }


def is_triki(name_part: str, address: str | None, dev, adv) -> bool:
    if address:
        return dev.address.upper() == address.upper()
    name = adv.local_name or dev.name or ""
    return name_part.lower() in name.lower()


async def find(log: Log, args, timeout: float = 30.0):
    log.say(f"Scanning for '{args.name}' (press the Triki button if it sleeps)...")
    found: asyncio.Future = asyncio.get_running_loop().create_future()

    def cb(dev, adv):
        if not found.done() and is_triki(args.name, args.address, dev, adv):
            found.set_result((dev, adv))

    async with BleakScanner(cb):
        try:
            dev, adv = await asyncio.wait_for(found, timeout)
        except asyncio.TimeoutError:
            return None
    info = adv_summary(dev, adv)
    log.event("found", **info)
    log.say(f"Found {info['name']} {info['address']} rssi {info['rssi']}")
    return dev


# ---------------------------------------------------------------- adv

async def run_adv(log: Log, args) -> None:
    print(
        "Passive watch, nothing is connected. Suggested script (follow the clock):\n"
        "  0-150 s   leave Triki completely still  -> does it stop advertising?\n"
        "  150 s     press the button once          -> does it come back / change?\n"
        "  200 s     shake it, no button            -> does motion wake it?\n"
        "  Ctrl+C ends early.\n"
    )
    last_seen: dict[str, float] = {}
    last_content: dict[str, str] = {}
    counts: dict[str, int] = {}
    silent_reported: set[str] = set()

    def cb(dev, adv):
        if not is_triki(args.name, args.address, dev, adv):
            return
        info = adv_summary(dev, adv)
        now = time.monotonic()
        addr = dev.address
        content = json.dumps({k: info[k] for k in ("name", "mfr", "service_data", "uuids")}, sort_keys=True)
        gap = now - last_seen[addr] if addr in last_seen else None
        if addr not in last_seen:
            log.say(f"{info['name']} {addr} appears, rssi {info['rssi']}, mfr {info['mfr']}")
        elif addr in silent_reported:
            log.say(f"{info['name']} back after {gap:.1f} s of silence")
        elif content != last_content[addr]:
            log.say(f"advert content changed: {content}")
        silent_reported.discard(addr)
        last_seen[addr] = now
        last_content[addr] = content
        counts[addr] = counts.get(addr, 0) + 1
        log.event("adv", gap=None if gap is None else round(gap, 3), **info)

    async with BleakScanner(cb):
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            await asyncio.sleep(1)
            for addr, seen in last_seen.items():
                if addr not in silent_reported and time.monotonic() - seen > args.silence:
                    silent_reported.add(addr)
                    log.say(f"{addr} silent for {args.silence:.0f} s (asleep?)")
    for addr, n in counts.items():
        log.say(f"{addr}: {n} adverts in {args.seconds:.0f} s")


# ---------------------------------------------------------------- session

class Stream:
    """Reassembles 14-byte frames (22 00 / 22 01) from notifications."""

    def __init__(self, log: Log) -> None:
        self.log = log
        self.buf = bytearray()
        self.notifies = 0
        self.frames = 0
        self.button_frames = 0
        self.presses = 0
        self.pressed = False
        self.max_accel_g = 0.0
        self.max_gyro_dps = 0.0
        self.first_frame_t: float | None = None
        self.last_notify_t: float | None = None
        self.discard = 20  # start-up noise

    def feed(self, data: bytes) -> None:
        self.notifies += 1
        self.last_notify_t = time.monotonic()
        self.log.event("notify", hex=data.hex())
        self.buf += data
        while len(self.buf) >= FRAME:
            if self.buf[0] != 0x22 or self.buf[1] not in (0, 1):
                del self.buf[0]
                continue
            frame = bytes(self.buf[:FRAME])
            del self.buf[:FRAME]
            self.frame(frame)

    def frame(self, f: bytes) -> None:
        self.frames += 1
        if self.first_frame_t is None:
            self.first_frame_t = time.monotonic()
        pressed = f[1] == 1
        if pressed:
            self.button_frames += 1
        if pressed and not self.pressed:
            self.presses += 1
            self.log.say(f"button DOWN (press #{self.presses})")
        elif self.pressed and not pressed:
            self.log.say("button UP")
        self.pressed = pressed
        if self.discard > 0:
            self.discard -= 1
            return
        gx, gy, gz, ax, ay, az = struct.unpack("<6h", f[2:])
        a = math.sqrt(ax * ax + ay * ay + az * az) / ACCEL_LSB_PER_G
        g = math.sqrt(gx * gx + gy * gy + gz * gz) / GYRO_LSB_PER_DPS
        if a > 3.0 and a > self.max_accel_g:
            self.log.say(f"impact peak {a:.1f} g")
        self.max_accel_g = max(self.max_accel_g, a)
        self.max_gyro_dps = max(self.max_gyro_dps, g)


async def read_info(log: Log, client: BleakClient) -> None:
    services = client.services
    tree = []
    for s in services:
        for c in s.characteristics:
            tree.append({"service": s.uuid, "char": c.uuid, "props": c.properties})
    log.event("gatt", chars=tree)
    log.say(f"GATT: {len(tree)} characteristics (full list in the log)")
    for label, uuid in [("battery", BATTERY_LEVEL), *DEVICE_INFO.items()]:
        if services.get_characteristic(uuid) is None:
            continue
        try:
            v = bytes(await client.read_gatt_char(uuid))
        except Exception as e:  # noqa: BLE001
            log.say(f"{label}: read failed ({e})")
            continue
        shown = f"{v[0]}%" if label == "battery" and v else v.decode(errors="replace")
        log.event("read", what=label, hex=v.hex())
        log.say(f"{label}: {shown}")


async def watch_after_disconnect(log: Log, args, seconds: float) -> None:
    log.say(f"Disconnected. Watching adverts for {seconds:.0f} s (don't touch it)...")
    first: float | None = None
    last: float | None = None
    t_disc = time.monotonic()
    n = 0

    def cb(dev, adv):
        nonlocal first, last, n
        if is_triki(args.name, args.address, dev, adv):
            n += 1
            last = time.monotonic()
            if first is None:
                first = last
                log.say(f"advertising again {first - t_disc:.1f} s after disconnect")
            log.event("adv", **adv_summary(dev, adv))

    async with BleakScanner(cb):
        await asyncio.sleep(seconds)
    if first is None:
        log.say("no adverts after disconnect (sleeps right away?)")
    else:
        log.say(f"{n} adverts, last one {last - t_disc:.1f} s after disconnect")


async def run_session(log: Log, args) -> None:
    dev = await find(log, args)
    if dev is None:
        log.say("Triki not found.")
        return
    stream = Stream(log)
    t_conn = time.monotonic()
    async with BleakClient(dev, timeout=20) as client:
        log.say(f"connected in {time.monotonic() - t_conn:.1f} s, MTU {client.mtu_size}")
        await read_info(log, client)
        await client.start_notify(NUS_TX, lambda _s, d: stream.feed(bytes(d)))

        log.say("subscribed, no START yet: 5 s of silence expected...")
        await asyncio.sleep(5)
        log.say(f"before START: {stream.notifies} notifications")

        cmd = start_command(args.odr)
        log.event("write", hex=cmd.hex())
        await client.write_gatt_char(NUS_RX, cmd, response=False)
        log.say(
            f"START sent ({args.odr} Hz). For the next {args.seconds:.0f} s: press the button a few "
            "times, then tap Triki hard on the table a few times (fake collisions)."
        )
        t_start = time.monotonic()
        await asyncio.sleep(args.seconds)
        dur = time.monotonic() - (stream.first_frame_t or t_start)
        rate = stream.frames / dur if dur > 0 else 0
        log.say(
            f"stream: {stream.frames} frames in {stream.notifies} notifications, ~{rate:.0f} Hz, "
            f"first frame {((stream.first_frame_t or t_start) - t_start) * 1000:.0f} ms after START"
        )
        log.say(
            f"button frames {stream.button_frames}, presses {stream.presses}, "
            f"peak {stream.max_accel_g:.1f} g, peak {stream.max_gyro_dps:.0f} dps"
        )

        log.event("write", hex=STOP_COMMAND.hex())
        await client.write_gatt_char(NUS_RX, STOP_COMMAND, response=False)
        before = stream.notifies
        await asyncio.sleep(3)
        log.say(f"after STOP: {stream.notifies - before} notifications in 3 s (0 = stop works)")
        try:
            await client.stop_notify(NUS_TX)
        except Exception:  # noqa: BLE001
            pass
    await watch_after_disconnect(log, args, args.after)


# ---------------------------------------------------------------- idle

async def run_idle(log: Log, args) -> None:
    dev = await find(log, args)
    if dev is None:
        log.say("Triki not found.")
        return
    dropped = asyncio.Event()

    def on_disc(_c):
        dropped.set()

    t0 = time.monotonic()
    async with BleakClient(dev, timeout=20, disconnected_callback=on_disc) as client:
        log.say(f"connected, no stream. Waiting up to {args.seconds:.0f} s for Triki to drop the link...")
        try:
            await asyncio.wait_for(dropped.wait(), args.seconds)
            log.say(f"Triki dropped the link after {time.monotonic() - t0:.0f} s")
        except asyncio.TimeoutError:
            log.say(f"still connected after {args.seconds:.0f} s (no idle timeout)")
        if client.is_connected:
            await client.disconnect()
    await watch_after_disconnect(log, args, args.after)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["adv", "session", "idle"])
    p.add_argument("--name", default="Triki", help="part of the advertised name")
    p.add_argument("--address", help="only this BLE address")
    p.add_argument("--seconds", type=float, help="adv: watch time (240), session: stream time (30), idle: max wait (300)")
    p.add_argument("--silence", type=float, default=10, help="adv: report a device silent after N s")
    p.add_argument("--after", type=float, default=60, help="session/idle: watch adverts N s after disconnect")
    p.add_argument("--odr", type=int, default=104, choices=[26, 52, 104, 208], help="IMU rate (the Zappka app uses 52)")
    args = p.parse_args()
    if args.seconds is None:
        args.seconds = {"adv": 240, "session": 30, "idle": 300}[args.mode]
    log = Log(args.mode)
    log.event("start", mode=args.mode, argv=sys.argv[1:], platform=sys.platform)
    try:
        asyncio.run({"adv": run_adv, "session": run_session, "idle": run_idle}[args.mode](log, args))
    except KeyboardInterrupt:
        log.say("interrupted")
    finally:
        log.close()


if __name__ == "__main__":
    main()
