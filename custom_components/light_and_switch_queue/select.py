"""Notification platform select for failed outcomes."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import LightSwitchQueueEntity
from .manager import LightSwitchQueueManager


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: LightSwitchQueueManager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NotifyPlatformSelect(manager, entry)])


class NotifyPlatformSelect(LightSwitchQueueEntity, SelectEntity):
    """Where failure messages go: a notify.* service, or None.

    Options are the named notification services currently
    registered (pushover, mobile_app_*, ...).  When one is
    selected, every entry whose outcome is failed sends it a
    message titled with the entity's friendly name and the
    history Detail as the message.  Persists across restarts.
    """

    _attr_icon = "mdi:bell-alert-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "notification_platform",
            "Notification platform",
        )

    @property
    def options(self) -> list[str]:
        return self._manager.notify_service_options()

    @property
    def current_option(self) -> str:
        return self._manager.core.notify_service or "None"

    async def async_select_option(self, option: str) -> None:
        await self._manager.async_set_notify_service(option)
