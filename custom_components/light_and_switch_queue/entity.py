"""Shared entity base for Light and Switch Queue."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .manager import LightSwitchQueueManager


class LightSwitchQueueEntity(Entity):
    """Base entity backed by the manager's listener notifications."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        manager: LightSwitchQueueManager,
        entry: ConfigEntry,
        key: str,
        name: str,
    ) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Light and Switch Queue",
            manufacturer="blueflame66",
            model="Queued light/switch operations",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._manager.async_add_listener(self._handle_update))

    def _handle_update(self) -> None:
        self.async_write_ha_state()
