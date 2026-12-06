"""Diagnostics download: state of the car and the cap, what the radio hears, recent history."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
import time
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from . import ShellRcConfigEntry


def _when(value) -> str | None:
    return value.isoformat() if value is not None else None


def _heard(hass: HomeAssistant, address: str) -> dict[str, Any]:
    """Which adapter or proxy hears it, how well, how long ago."""
    out: dict[str, Any] = {
        "connectable_path": bluetooth.async_ble_device_from_address(hass, address, connectable=True) is not None
    }
    info = bluetooth.async_last_service_info(hass, address, connectable=False)
    if info is not None:
        out.update(
            source=info.source,
            rssi=info.rssi,
            heard_s_ago=round(time.monotonic() - info.time, 1),
            connectable=info.connectable,
        )
    return out


def _scanners(hass: HomeAssistant) -> list[dict[str, Any]]:
    out = []
    for scanner in bluetooth.async_current_scanners(hass):
        item: dict[str, Any] = {"name": scanner.name, "connectable": scanner.connectable}
        try:
            item["scanning"] = scanner.scanning
            allocations = scanner.get_allocations()
            if allocations is not None:
                item["slots"] = asdict(allocations) if is_dataclass(allocations) else str(allocations)
        except Exception as err:  # noqa: BLE001 - differs between HA versions
            item["error"] = str(err)
        out.append(item)
    return out


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ShellRcConfigEntry) -> dict[str, Any]:
    car = entry.runtime_data
    data: dict[str, Any] = {
        "car": {
            "status": car.status,
            "last_error": car.last_error,
            "connected": car.connected,
            "cat_active": car.cat_active,
            "cat_left_s": car.cat_left_s,
            "cat_end": car.cat_end,
            "cat_ended": _when(car.cat_ended),
            "link_drops": car.link_drops,
            "battery": car.battery,
            "battery_checked": _when(car.battery_checked),
            "last_seen": _when(car.last_seen),
            "settings": {
                "cat_seconds": car.cat_seconds,
                "cat_min": car.cat_min,
                "cat_max": car.cat_max,
                "triki_button_cat": car.triki_button_cat,
                "triki_react": car.triki_react,
                "triki_threshold": car.triki_threshold,
                "triki_linger_min": car.triki_linger_min,
                "triki_max_escapes": car.triki_max_escapes,
            },
            "heard": _heard(hass, car.address),
        },
        "scanners": _scanners(hass),
        "history": car.journal.items(),
    }
    triki = car.triki
    if triki is not None:
        data["triki"] = {
            "state": triki.state,
            "last_error": triki.last_error,
            "drops": triki.drops,
            "reconnects": triki.reconnects,
            "battery": triki.battery,
            "firmware": triki.firmware,
            "last_seen": _when(triki.last_seen),
            "last_wake": _when(triki.last_wake),
            "in_session": car.triki_in_session,
            "heard": _heard(hass, triki.address),
        }
    return data
