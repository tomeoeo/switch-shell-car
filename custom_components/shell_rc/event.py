"""Events of the Triki cap: its button and what it felt (wall hit, tipped over)."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ShellRcConfigEntry
from .car import ShellRcCar
from .entity import TrikiEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ShellRcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    car = entry.runtime_data
    if car.triki is None:
        return
    async_add_entities(
        [
            # wake: a press woke a sleeping cap; press: a press during cat mode
            TrikiEventEntity(car, "triki_button", ["wake", "press"]),
            # wall (force_g, vector), tipped, upright: only during cat mode
            TrikiEventEntity(car, "triki_impact", ["wall", "stuck", "trapped", "tipped", "upright"]),
        ]
    )


class TrikiEventEntity(TrikiEntity, EventEntity):
    def __init__(self, car: ShellRcCar, key: str, types: list[str]) -> None:
        super().__init__(car, key)
        self._channel = key
        self._attr_event_types = types

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.car.add_event_listener(self._channel, self._handle))

    @callback
    def _handle(self, event_type: str, attrs: dict) -> None:
        self._trigger_event(event_type, attrs)
        self.async_write_ha_state()
