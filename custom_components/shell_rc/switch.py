"""Switches: cat mode (on = connect and wander), lights (used during sessions)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import ShellRcConfigEntry
from .car import ShellRcCar
from .entity import ShellRcEntity, TrikiEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ShellRcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    car = entry.runtime_data
    entities: list[SwitchEntity] = [CatModeSwitch(car), LightsSwitch(car)]
    if car.triki is not None:
        entities += [TrikiSetting(car, "triki_button_cat"), TrikiSetting(car, "triki_react")]
    async_add_entities(entities)


class CatModeSwitch(ShellRcEntity, SwitchEntity):
    """Turns itself off when the session ends (time up, error, stop)."""

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "cat_mode")

    @property
    def is_on(self) -> bool:
        return self.car.cat_active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        car = self.car
        return {
            "seconds_left": car.cat_left_s,
            "last_end": car.cat_end,
            "last_ended": car.cat_ended.isoformat() if car.cat_ended else None,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.car.async_start_cat()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.car.async_stop_cat()


class LightsSwitch(ShellRcEntity, SwitchEntity, RestoreEntity):
    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "lights")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self.car.lights = last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.car.lights

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.car.lights = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.car.lights = False
        self.async_write_ha_state()


class TrikiSetting(TrikiEntity, SwitchEntity, RestoreEntity):
    """triki_button_cat: a press of a sleeping cap starts cat mode, a press during it stops it.
    triki_react: escape after a wall hit (off = only count hits). Both on by default."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, car: ShellRcCar, key: str) -> None:
        super().__init__(car, key)
        self._key = key

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None and last.state in ("on", "off"):
            setattr(self.car, self._key, last.state == "on")

    @property
    def is_on(self) -> bool:
        return bool(getattr(self.car, self._key))

    async def async_turn_on(self, **kwargs: Any) -> None:
        setattr(self.car, self._key, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        setattr(self.car, self._key, False)
        self.async_write_ha_state()
