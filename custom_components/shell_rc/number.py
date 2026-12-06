"""Numbers: cat mode duration and speed range (kept across restarts)."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ShellRcConfigEntry
from .car import ShellRcCar
from .entity import ShellRcEntity, TrikiEntity
from .triki import DEFAULT_THRESHOLD_G


async def async_setup_entry(
    hass: HomeAssistant, entry: ShellRcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    car = entry.runtime_data
    entities: list[RestoreNumber] = [
        CarNumber(car, "cat_seconds", 10, 1800, 10, UnitOfTime.SECONDS),
        CarNumber(car, "cat_min", 10, 100, 5, PERCENTAGE),
        CarNumber(car, "cat_max", 10, 100, 5, PERCENTAGE),
    ]
    if car.triki is not None:
        entities += [TrikiThreshold(car), TrikiLinger(car), TrikiMaxEscapes(car)]
    async_add_entities(entities)


class CarNumber(ShellRcEntity, RestoreNumber):
    _attr_mode = NumberMode.SLIDER

    def __init__(self, car: ShellRcCar, key: str, lo: int, hi: int, step: int, unit: str) -> None:
        super().__init__(car, key)
        self._key = key
        self._attr_native_min_value = lo
        self._attr_native_max_value = hi
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and last.native_value is not None:
            self._set(int(last.native_value))

    def _set(self, value: int) -> None:
        setattr(self.car, self._key, value)
        # Keep min <= max.
        if self.car.cat_min > self.car.cat_max:
            if self._key == "cat_min":
                self.car.cat_max = self.car.cat_min
            else:
                self.car.cat_min = self.car.cat_max

    @property
    def native_value(self) -> float:
        return float(getattr(self.car, self._key))

    async def async_set_native_value(self, value: float) -> None:
        self._set(int(value))
        self.car._changed()  # noqa: SLF001 - refresh the sibling min/max entities too


class TrikiThreshold(TrikiEntity, RestoreNumber):
    """Horizontal acceleration that counts as a wall hit (taken at the next session)."""

    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 2.0
    _attr_native_max_value = 10.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "g"

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_threshold")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and last.native_value is not None:
            self.car.triki_threshold = float(last.native_value)

    @property
    def native_value(self) -> float:
        return self.car.triki_threshold

    async def async_set_native_value(self, value: float) -> None:
        self.car.triki_threshold = float(value) if value else DEFAULT_THRESHOLD_G
        self.async_write_ha_state()


class TrikiLinger(TrikiEntity, RestoreNumber):
    """Minutes the cap stays linked after a session, so a press restarts cat mode.

    Let go, it advertises ~3 min and a press then can't be seen. 0 = let go at once.
    """

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_linger")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and last.native_value is not None:
            self.car.triki_linger_min = int(last.native_value)

    @property
    def native_value(self) -> float:
        return float(self.car.triki_linger_min)

    async def async_set_native_value(self, value: float) -> None:
        self.car.triki_linger_min = int(value)
        self.async_write_ha_state()


class TrikiMaxEscapes(TrikiEntity, RestoreNumber):
    """Escapes in a row that get nowhere (under a sofa) before cat mode gives up. 0 = never."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 50
    _attr_native_step = 1

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_max_escapes")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and last.native_value is not None:
            self.car.triki_max_escapes = int(last.native_value)

    @property
    def native_value(self) -> float:
        return float(self.car.triki_max_escapes)

    async def async_set_native_value(self, value: float) -> None:
        self.car.triki_max_escapes = int(value)
        if self.car._reflex is not None:  # noqa: SLF001 - takes effect in the running session too
            self.car._reflex.max_escapes = int(value)  # noqa: SLF001
        self.async_write_ha_state()
