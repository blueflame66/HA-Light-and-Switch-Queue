"""Device switches: test mode and Z-Wave refresh bypass."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    async_add_entities([
        PauseProcessingSwitch(manager, entry),
        BypassZwaveRefreshSwitch(manager, entry),
    ])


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


class BypassZwaveRefreshSwitch(LightSwitchQueueEntity, SwitchEntity):
    """On = skip the Z-Wave refresh step before Z-Wave commands.

    New entries get no refresh entry; refresh entries already
    queued complete immediately as bypassed.  Persists across
    restarts.
    """

    _attr_icon = "mdi:fast-forward-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "bypass_zwave_refresh",
            "Bypass Z-Wave refresh",
        )

    @property
    def is_on(self) -> bool:
        return self._manager.core.bypass_zwave_refresh

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_bypass_zwave_refresh(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_bypass_zwave_refresh(False)
