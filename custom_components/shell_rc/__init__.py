"""Shell RC: Shell (Marvel 2026) BLE toy cars in Home Assistant.

Cat mode (random slow wandering), battery level, visibility. The car is
connected only during a session; the Nintendo Switch app can drive it the
rest of the time (the module accepts one connection at a time).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .car import ShellRcCar
from .const import CONF_ADDRESS, CONF_BATTERY_INTERVAL, CONF_TRIKI, DEFAULT_BATTERY_INTERVAL, DOMAIN, TRIKI_NONE

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

type ShellRcConfigEntry = ConfigEntry[ShellRcCar]


async def async_setup_entry(hass: HomeAssistant, entry: ShellRcConfigEntry) -> bool:
    car = ShellRcCar(
        hass,
        entry.data[CONF_ADDRESS],
        entry.title,
        entry.options.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL),
        triki_address=_triki(entry),
    )
    await car.async_start()
    entry.runtime_data = car
    # The Triki cap is its own device, linked to the car by id (via_device_id;
    # the via_device identifier tuple is deprecated in newer cores).
    registry = dr.async_get(hass)
    car_device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, car.address)},
        connections={(dr.CONNECTION_BLUETOOTH, car.address)},
        name=car.name,
        manufacturer="Shell / BrandBase",
        model="QCAR (Marvel 2026)",
    )
    if car.triki is not None:
        triki_device = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, car.triki.address)},
            connections={(dr.CONNECTION_BLUETOOTH, car.triki.address)},
            name=car.triki.name,
            manufacturer="Żabka",
            model="Triki",
        )
        if triki_device.via_device_id != car_device.id:
            registry.async_update_device(triki_device.id, via_device_id=car_device.id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ShellRcConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


def _triki(entry: ShellRcConfigEntry) -> str | None:
    address = entry.options.get(CONF_TRIKI, TRIKI_NONE)
    return None if address in (None, "", TRIKI_NONE) else address


async def _async_update_listener(hass: HomeAssistant, entry: ShellRcConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
