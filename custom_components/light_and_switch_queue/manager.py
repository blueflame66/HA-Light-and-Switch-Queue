"""Home Assistant facing queue manager.

Owns the QueueCore, the worker task that drains it one operation at a
time, persistence of pending entries, and listener notification for the
sensor and button entities.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DELAY_SECONDS,
    CONF_PERSIST_QUEUE,
    DEFAULT_DELAY_SECONDS,
    DEFAULT_PERSIST_QUEUE,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .queue_core import (
    QueueCore,
    QueueEntry,
    QueueValidationError,
    service_data_for,
)

_LOGGER = logging.getLogger(__name__)


class LightSwitchQueueManager:
    """Runs queued light/switch operations strictly one at a time."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.core = QueueCore()
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, STORAGE_KEY
        )
        self._listeners: set[Callable[[], None]] = set()
        self._worker: asyncio.Task[None] | None = None

    @property
    def delay_seconds(self) -> float:
        options = {**self.entry.data, **self.entry.options}
        try:
            return max(0.0, float(options.get(CONF_DELAY_SECONDS, DEFAULT_DELAY_SECONDS)))
        except (TypeError, ValueError):
            return DEFAULT_DELAY_SECONDS

    @property
    def persist_queue(self) -> bool:
        options = {**self.entry.data, **self.entry.options}
        return bool(options.get(CONF_PERSIST_QUEUE, DEFAULT_PERSIST_QUEUE))

    async def async_setup(self) -> None:
        """Restore any persisted queue and resume processing it."""
        if self.persist_queue:
            restored = self.core.restore(await self._store.async_load())
            if restored:
                _LOGGER.info(
                    "Restored %d queued light/switch operation(s)", restored
                )
                self._ensure_worker()

    async def async_unload(self) -> None:
        self.core.stop()
        if self._worker is not None and not self._worker.done():
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
        self._worker = None
        if self.persist_queue:
            await self._store.async_save(self.core.storage_data())

    # -- listeners ------------------------------------------------------

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)

        @callback
        def _remove() -> None:
            self._listeners.discard(listener)

        return _remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()
        if self.persist_queue:
            self._store.async_delay_save(self.core.storage_data, 1.0)

    # -- operations -----------------------------------------------------

    async def async_enqueue(
        self,
        entity_ids: Iterable[str],
        *,
        turn_on: bool = True,
        brightness_pct: Any = None,
    ) -> dict[str, Any]:
        try:
            entries = self.core.enqueue(
                entity_ids, turn_on=turn_on, brightness_pct=brightness_pct
            )
        except QueueValidationError as err:
            raise HomeAssistantError(str(err)) from err
        unknown = [
            entry.entity_id
            for entry in entries
            if self.hass.states.get(entry.entity_id) is None
        ]
        if unknown:
            _LOGGER.warning(
                "Queued entities not currently known to Home Assistant "
                "(they will fail at execution if still missing): %s",
                ", ".join(unknown),
            )
        self._notify()
        self._ensure_worker()
        return {
            "queued": [entry.as_dict() for entry in entries],
            "unknown_entities": unknown,
            **self.core.snapshot(),
        }

    async def async_clear_queue(self) -> dict[str, Any]:
        removed = self.core.clear()
        _LOGGER.info("Cleared %d pending light/switch operation(s)", removed)
        self._notify()
        return {"cleared": removed, **self.core.snapshot()}

    def get_queue(self) -> dict[str, Any]:
        return self.core.snapshot()

    async def async_refresh_queue(self) -> dict[str, Any]:
        """Re-publish the queue sensor state and return the queue."""
        self._notify()
        return self.core.snapshot()

    # -- worker ---------------------------------------------------------

    @callback
    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = self.hass.async_create_task(
                self.core.drain(
                    self._async_execute,
                    delay_seconds=self.delay_seconds,
                    notify=self._notify,
                ),
                name="light_and_switch_queue_worker",
            )

    async def _async_execute(self, entry: QueueEntry) -> None:
        state = self.hass.states.get(entry.entity_id)
        if state is None:
            raise HomeAssistantError(
                f"{entry.entity_id} does not exist (any more); entry dropped"
            )
        data = service_data_for(entry, state.attributes)
        _LOGGER.debug(
            "Executing queued %s.%s for %s", entry.domain, entry.action, data
        )
        await self.hass.services.async_call(
            entry.domain, entry.action, data, blocking=True
        )
