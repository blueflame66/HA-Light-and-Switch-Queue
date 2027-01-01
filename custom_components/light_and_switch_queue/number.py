"""Editable device settings (all config-category numbers)."""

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
    MAX_DELAY_MS,
    MAX_MAX_RETRIES,
    MAX_REFRESH_ATTEMPTS,
    MAX_REFRESH_POLL_MS,
    MIN_CONFIRM_TIMEOUT_MS,
    MIN_DELAY_MS,
    MIN_MAX_RETRIES,
    MIN_REFRESH_ATTEMPTS,
    MIN_REFRESH_POLL_MS,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    manager: LightSwitchQueueManager = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            DelayNumber(manager, entry),
            RefreshPollDelayNumber(manager, entry),
            RefreshAttemptsNumber(manager, entry),
            ConfirmTimeoutNumber(manager, entry),
            MaxRetriesNumber(manager, entry),
        ]
    )


class RefreshPollDelayNumber(LightSwitchQueueEntity, NumberEntity):
    """Delay between Z-Wave refresh timestamp checks, in milliseconds.

    Shown on the Light and Switch Queue device page; default 200 ms.
    The refresh step checks for an answer up to the configured
    number of attempts (default 25) with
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


class MaxRetriesNumber(LightSwitchQueueEntity, NumberEntity):
    """Retries after a state-confirmation timeout (3-7, default 3).

    When the confirmation watch times out, the action entry is
    recreated at the end of the queue with its retry count
    incremented (no new Z-Wave refresh entry).  Persists across
    restarts.
    """

    _attr_icon = "mdi:repeat"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = MIN_MAX_RETRIES
    _attr_native_max_value = MAX_MAX_RETRIES
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_suggested_display_precision = 0

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry, "max_retries", "Number of retries")

    @property
    def native_value(self) -> int:
        return self._manager.core.max_retries

    async def async_set_native_value(self, value: float) -> None:
        await self._manager.async_set_max_retries(value)


class DelayNumber(LightSwitchQueueEntity, NumberEntity):
    """Delay between operations, in milliseconds (default 500).

    Moved here from the integration configuration screen in
    v0.4.0; a previously configured value was carried over.
    Persists across restarts.
    """

    _attr_icon = "mdi:timer-sand"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_native_min_value = MIN_DELAY_MS
    _attr_native_max_value = MAX_DELAY_MS
    _attr_native_step = 50
    _attr_mode = NumberMode.BOX
    _attr_suggested_display_precision = 0

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "delay_between_operations",
            "Delay between operations",
        )

    @property
    def native_value(self) -> int:
        return self._manager.core.delay_ms

    async def async_set_native_value(self, value: float) -> None:
        await self._manager.async_set_delay_ms(value)


class RefreshAttemptsNumber(LightSwitchQueueEntity, NumberEntity):
    """Z-Wave refresh checks before the step fails (10-50, default 25).

    Each check waits the refresh poll delay.  No answer after this
    many checks fails the refresh and blocks downstream entries for
    that entity.  Persists across restarts.
    """

    _attr_icon = "mdi:counter"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = MIN_REFRESH_ATTEMPTS
    _attr_native_max_value = MAX_REFRESH_ATTEMPTS
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_suggested_display_precision = 0

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(
            manager, entry, "zwave_refresh_attempts",
            "Z-Wave refresh attempts",
        )

    @property
    def native_value(self) -> int:
        return self._manager.core.refresh_attempts

    async def async_set_native_value(self, value: float) -> None:
        await self._manager.async_set_refresh_attempts(value)
