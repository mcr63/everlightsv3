"""Zone LED count."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory

from .entity import ZoneEntity

KEY = "configuredLength"


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    async_add_entities(
        LedCountNumber(c, serial)
        for serial, zone in c.data["zones"].items()
        if KEY in zone
    )


class LedCountNumber(ZoneEntity, NumberEntity):
    _attr_translation_key = "led_count"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:led-strip-variant"
    _attr_mode = NumberMode.BOX
    # configuredLength is a uint16 on the bridge.
    _attr_native_min_value = 1
    _attr_native_max_value = 65535
    _attr_native_step = 1

    def __init__(self, coordinator, serial):
        super().__init__(coordinator, serial)
        self._attr_unique_id = f"{serial}_led_count"

    @property
    def native_value(self):
        value = self.zone.get(KEY)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def async_set_native_value(self, value):
        await self.zone_write("set_zone_length", int(value))
