"""Pushbuttons: clear the queue, refresh the queue view."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import LightSwitchQueueEntity
from .manager import LightSwitchQueueManager


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: LightSwitchQueueManager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [ClearQueueButton(manager, entry), RefreshQueueButton(manager, entry)]
    )


class ClearQueueButton(LightSwitchQueueEntity, ButtonEntity):
    """Remove every pending entry (an executing entry finishes)."""

    _attr_icon = "mdi:playlist-remove"

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry, "clear_queue", "Clear queue")

    async def async_press(self) -> None:
        await self._manager.async_clear_queue()


class RefreshQueueButton(LightSwitchQueueEntity, ButtonEntity):
    """Force the queue sensor to re-publish the current queue."""

    _attr_icon = "mdi:refresh"

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry, "refresh_queue", "Refresh queue")

    async def async_press(self) -> None:
        await self._manager.async_refresh_queue()
