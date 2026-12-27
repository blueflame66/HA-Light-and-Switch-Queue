"""Editable device settings: refresh poll delay, confirm timeout."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import LightSwitchQueueEntity
from .manager import LightSwitchQueueManager
from .queue_core import (
    MAX_CONFIRM_TIMEOUT_MS,
    MAX_REFRESH_POLL_MS,
    MIN_CONFIRM_TIMEOUT_MS,
    MIN_REFRESH_POLL_MS,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: LightSwitchQueueManager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            RefreshPollDelayNumber(manager, entry),
            ConfirmTimeoutNumber(manager, entry),
        ]
    )


class RefreshPollDelayNumber(LightSwitchQueueEntity, NumberEntity):
    """Delay between Z-Wave refresh timestamp checks, in milliseconds.

    Shown on the Light and Switch Queue device page; default 200 ms.
    The refresh step checks the entity timestamp up to 25 times with
    this delay between checks.  The value persists across restarts.
    """

    _attr_icon = "mdi:timer-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_native_min_value = MIN_REFRESH_POLL_MS
    _attr_native_max_value = MAX_REFRESH_POLL_MS
    _attr_native_step = 10
    _attr_mode = NumberMode.BOX
    _attr_suggested_display_precision = 0

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "refresh_poll_delay", "Z-Wave refresh poll delay"
        )

    @property
    def native_value(self) -> int:
        return self._manager.core.refresh_poll_ms

    async def async_set_native_value(self, value: float) -> None:
        await self._manager.async_set_refresh_poll_ms(value)


class ConfirmTimeoutNumber(LightSwitchQueueEntity, NumberEntity):
    """How long to watch for the desired state after a command (ms).

    Shown on the Light and Switch Queue device page; default
    5000 ms.  If the entity does not reach the desired state within
    this time, the entry is marked failed.  Persists across restarts.
    """

    _attr_icon = "mdi:timer-check-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_native_min_value = MIN_CONFIRM_TIMEOUT_MS
    _attr_native_max_value = MAX_CONFIRM_TIMEOUT_MS
    _attr_native_step = 100
    _attr_mode = NumberMode.BOX
    _attr_suggested_display_precision = 0

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "confirm_timeout", "State confirmation timeout"
        )

    @property
    def native_value(self) -> int:
        return self._manager.core.confirm_timeout_ms

    async def async_set_native_value(self, value: float) -> None:
        await self._manager.async_set_confirm_timeout_ms(value)
