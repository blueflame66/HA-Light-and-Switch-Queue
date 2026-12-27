"""Test-mode switch: hold entries in the queue without processing."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    async_add_entities([PauseProcessingSwitch(manager, entry)])


class PauseProcessingSwitch(LightSwitchQueueEntity, SwitchEntity):
    """On = test mode: queued entries accumulate, nothing executes.

    An entry already executing when the switch is turned on finishes
    first.  Turning the switch off resumes processing the queue in
    order.  The state survives a Home Assistant restart.
    """

    _attr_icon = "mdi:pause-circle-outline"

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "pause_processing", "Test mode (pause processing)"
        )

    @property
    def is_on(self) -> bool:
        return self._manager.core.paused

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_paused(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_paused(False)
