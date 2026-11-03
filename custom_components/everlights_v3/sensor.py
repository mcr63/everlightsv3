"""Bridge and zone diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfTemperature,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .entity import ZoneEntity, bridge_device


def _number(value):
    return (
        value
        if isinstance(value, int | float) and not isinstance(value, bool)
        else None
    )


def _deci_kelvin_to_celsius(value):
    # The zone reports temperature in 0.1 K (STATUS_REPLY.md tag 'h').
    value = _number(value)
    return round(value / 10 - 273.15, 1) if value else None


@dataclass(frozen=True, kw_only=True)
class ZoneSensorDescription(SensorEntityDescription):
    value_fn: Callable = _number


# Keys are the GET /v1/zones field names (OLD_LOCAL_API.md section 2.4).
ZONE_SENSORS = (
    ZoneSensorDescription(
        key="temperature",
        translation_key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=_deci_kelvin_to_celsius,
    ),
    ZoneSensorDescription(
        key="voltage",
        translation_key="supply_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.MILLIVOLT,
        suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=2,
    ),
    ZoneSensorDescription(
        # Raw ADC-derived value; the firmware's "mA" label is unconfirmed.
        key="current",
        translation_key="current",
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
    ),
    ZoneSensorDescription(
        key="firmwareVersion",
        translation_key="firmware_version",
        value_fn=lambda value: None if value is None else str(value),
    ),
    ZoneSensorDescription(
        key="configuredLength",
        translation_key="led_count",
        icon="mdi:led-strip-variant",
    ),
)


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    entities = [
        DiagnosticSensor(c, None, key, name, unit, device_class)
        for key, name, unit, device_class in [
            ("rebootCount", "Reboot count", None, None),
            ("mqttOutageMs", "Cloud outage", "s", SensorDeviceClass.DURATION),
            ("firmwareVersion", "Firmware", None, None),
        ]
    ]
    for serial in c.data["zones"]:
        entities.extend(
            DiagnosticSensor(c, serial, key, name, unit, device_class)
            for key, name, unit, device_class in [
                ("rssi", "RSSI", "dBm", SensorDeviceClass.SIGNAL_STRENGTH),
                ("snr", "SNR", "dB", None),
                ("rebootCount", "Reboot count", None, None),
            ]
        )
        zone = c.data["zones"][serial]
        entities.extend(
            ZoneSensor(c, serial, description)
            for description in ZONE_SENSORS
            if description.key in zone
        )
    async_add_entities(entities)


class ZoneSensor(ZoneEntity, SensorEntity):
    """Zone telemetry, created only for fields the zone reports."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: ZoneSensorDescription

    def __init__(self, coordinator, serial, description):
        super().__init__(coordinator, serial)
        self.entity_description = description
        self._attr_unique_id = f"{serial}_{description.key}"

    @property
    def native_value(self):
        return self.entity_description.value_fn(
            self.zone.get(self.entity_description.key)
        )


class DiagnosticSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, serial, key, name, unit, device_class):
        super().__init__(coordinator)
        self.serial, self.key = serial, key
        self._attr_unique_id = f"{serial or coordinator.data['bridge']['serial']}_{key}"
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_entity_registry_enabled_default = key not in ("snr", "rebootCount")
        self._attr_device_info = (
            ZoneEntity(coordinator, serial).device_info
            if serial
            else bridge_device(coordinator)
        )
        if unit:
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        data = (
            self.coordinator.data["zones"].get(self.serial, {})
            if self.serial
            else self.coordinator.data["bridge"]
        )
        value = data.get(self.key)
        return (
            value / 1000 if self.key == "mqttOutageMs" and value is not None else value
        )
