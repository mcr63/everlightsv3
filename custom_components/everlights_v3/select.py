"""Zone color order."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory

from .const import COLOR_ORDERS
from .entity import ZoneEntity

KEY = "colorOrder"


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    async_add_entities(
        ColorOrderSelect(c, serial)
        for serial, zone in c.data["zones"].items()
        if KEY in zone
    )


class ColorOrderSelect(ZoneEntity, SelectEntity):
    _attr_translation_key = "color_order"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:palette-swatch-variant"
    _attr_options = COLOR_ORDERS

    def __init__(self, coordinator, serial):
        super().__init__(coordinator, serial)
        self._attr_unique_id = f"{serial}_color_order"

    @property
    def current_option(self):
        value = self.zone.get(KEY)
        return value if value in COLOR_ORDERS else None

    async def async_select_option(self, option):
        await self.zone_write("set_zone_color_order", option)
