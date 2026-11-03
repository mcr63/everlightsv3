"""Zone reboot."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory

from .entity import ZoneEntity


async def async_setup_entry(hass, entry, async_add_entities):
    c = entry.runtime_data
    async_add_entities(RebootButton(c, serial) for serial in c.data["zones"])


class RebootButton(ZoneEntity, ButtonEntity):
    """Reboot a zone (bridge sends LoRa funcId 0x06, ESP.restart)."""

    _attr_translation_key = "reboot"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, serial):
        super().__init__(coordinator, serial)
        self._attr_unique_id = f"{serial}_reboot"

    async def async_press(self):
        await self.zone_write("reboot_zone")
