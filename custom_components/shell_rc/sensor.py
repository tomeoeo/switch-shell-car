"""Sensors: battery (kept across restarts), last battery check, last seen, RSSI, status."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ShellRcConfigEntry
from .car import (
    STATUS_BATTERY,
    STATUS_CAT,
    STATUS_CONNECTING,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_UNREACHABLE,
    ShellRcCar,
)
from .entity import ShellRcEntity, TrikiEntity
from .triki_link import STATES as TRIKI_STATES


async def async_setup_entry(
    hass: HomeAssistant, entry: ShellRcConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    car = entry.runtime_data
    entities: list[SensorEntity] = [
        BatterySensor(car),
        BatteryCheckedSensor(car),
        LastSeenSensor(car),
        RssiSensor(car),
        StatusSensor(car),
    ]
    if car.triki is not None:
        entities += [
            TrikiStateSensor(car),
            TrikiBatterySensor(car),
            TrikiWallsSensor(car),
            TrikiStuckSensor(car),
            TrikiStrongestSensor(car),
            TrikiPeaksSensor(car),
        ]
    async_add_entities(entities)


class BatterySensor(ShellRcEntity, RestoreSensor):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "battery")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.car.battery is None and (last := await self.async_get_last_sensor_data()) is not None:
            if isinstance(last.native_value, (int, float)):
                self.car.battery = int(last.native_value)

    @property
    def native_value(self) -> int | None:
        return self.car.battery


class BatteryCheckedSensor(ShellRcEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "battery_checked")

    @property
    def native_value(self) -> datetime | None:
        return self.car.battery_checked


class LastSeenSensor(ShellRcEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "last_seen")

    @property
    def native_value(self) -> datetime | None:
        # Minute resolution: adverts arrive every second, don't spam the recorder.
        return self.car.last_seen.replace(second=0, microsecond=0) if self.car.last_seen else None


class RssiSensor(ShellRcEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "rssi")

    @property
    def native_value(self) -> int | None:
        return self.car.rssi


class StatusSensor(ShellRcEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        STATUS_IDLE,
        STATUS_CONNECTING,
        STATUS_CAT,
        STATUS_BATTERY,
        STATUS_UNREACHABLE,
        STATUS_ERROR,
    ]

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "status")

    @property
    def native_value(self) -> str:
        return self.car.status

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"last_error": self.car.last_error, "link_drops": self.car.link_drops}


class TrikiStateSensor(TrikiEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = TRIKI_STATES

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_state")

    @property
    def native_value(self) -> str:
        return self.triki.state

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "last_error": self.triki.last_error,
            "in_session": self.car.triki_in_session,
            "drops": self.triki.drops,
            "firmware": self.triki.firmware,
            "rssi": self.triki.rssi,
            "last_seen": self.triki.last_seen,
            "last_wake": self.triki.last_wake,
        }


class TrikiBatterySensor(TrikiEntity, RestoreSensor):
    """Measured at rest after each session (a CR2032; replace it below ~30%)."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_battery")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.triki.battery is None and (last := await self.async_get_last_sensor_data()) is not None:
            if isinstance(last.native_value, (int, float)):
                self.triki.battery = int(last.native_value)

    @property
    def native_value(self) -> int | None:
        return self.triki.battery

    @property
    def extra_state_attributes(self) -> dict:
        checked = self.triki.battery_checked
        return {"checked": checked.isoformat() if checked else None}


class TrikiWallsSensor(TrikiEntity, SensorEntity):
    """Wall hits in the current or last cat session."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_walls")

    @property
    def native_value(self) -> int | None:
        d = self.triki.detector
        return None if d is None else d.walls


class TrikiStuckSensor(TrikiEntity, SensorEntity):
    """Times the car pushed without moving in the current or last cat session."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_stuck")

    @property
    def native_value(self) -> int | None:
        d = self.triki.detector
        return None if d is None or d.stuck is None else d.stuck.count


class TrikiStrongestSensor(TrikiEntity, SensorEntity):
    _attr_native_unit_of_measurement = "g"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_strongest")

    @property
    def native_value(self) -> float | None:
        d = self.triki.detector
        return None if d is None or not d.walls else round(d.strongest_g, 1)


class TrikiPeaksSensor(TrikiEntity, SensorEntity):
    """Every horizontal peak above 2 g (last 20), to tune the threshold at cat speed."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, car: ShellRcCar) -> None:
        super().__init__(car, "triki_peaks")

    @property
    def native_value(self) -> int | None:
        d = self.triki.detector
        return None if d is None else len(d.peaks)

    @property
    def extra_state_attributes(self) -> dict:
        d = self.triki.detector
        if d is None:
            return {}
        attrs = {
            "threshold_g": d.threshold_g,
            "peaks_g": [p.force_g for p in d.peaks],
            "while_driving": [p.moving for p in d.peaks],
        }
        if (st := d.stuck) is not None:
            # Learned levels of the stuck detector, to tune it on real floors.
            attrs |= {
                "rest_wobble_dps": round(st.rest_gyro, 1),
                "rest_vibration_g": round(st.rest_vib, 3),
                "drive_wobble_dps": None if st.drive_gyro is None else round(st.drive_gyro, 1),
                "drive_vibration_g": None if st.drive_vib is None else round(st.drive_vib, 3),
                "drive_windows": st.drive_windows,
                "starts_m_s": [v for _, v in st.starts],  # speed 0.4 s after each start
            }
        return attrs
