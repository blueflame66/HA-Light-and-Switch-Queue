"""Queue sensor: how many operations remain, and what they are."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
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
    async_add_entities([QueueSensor(manager, entry)])


class QueueSensor(LightSwitchQueueEntity, SensorEntity):
    """State is the number of operations still to run (active included).

    The ``queue`` attribute lists the pending entries in execution
    order (each with ``age_seconds``); ``active`` is the entry
    executing right now; ``history`` holds recent completed, failed,
    and skipped entries.  The sensor updates on every queue change,
    and the Refresh queue button (or
    ``light_and_switch_queue.refresh_queue`` service) forces a
    re-publish.
    """

    _attr_icon = "mdi:format-list-numbered"
    _attr_native_unit_of_measurement = "operations"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _unrecorded_attributes = frozenset(
        {"queue", "active", "history", "last_completed", "last_error"}
    )

    def __init__(self, manager: LightSwitchQueueManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry, "queue", "Pending operations")

    @property
    def native_value(self) -> int:
        return self._manager.core.remaining_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snapshot = self._manager.core.snapshot()
        snapshot["delay_seconds"] = self._manager.delay_seconds
        snapshot["persist_queue"] = self._manager.persist_queue
        return snapshot
