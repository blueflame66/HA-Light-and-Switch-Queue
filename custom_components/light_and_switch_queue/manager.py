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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DELAY_SECONDS,
    CONF_PERSIST_QUEUE,
    DEFAULT_DELAY_SECONDS,
    DEFAULT_PERSIST_QUEUE,
    REFRESH_ATTEMPTS,
    STORAGE_KEY,
    STORAGE_VERSION,
    ZWAVE_PLATFORM,
)
from .queue_core import (
    KIND_REFRESH,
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

    def _save_data(self) -> dict[str, Any]:
        data = self.core.storage_data()
        if not self.persist_queue:
            # Settings/history/paused still persist; pending entries don't.
            data["entries"] = []
        return data

    async def async_setup(self) -> None:
        """Restore persisted state and resume processing the queue."""
        restored = self.core.restore(
            await self._store.async_load(),
            restore_entries=self.persist_queue,
        )
        if restored:
            _LOGGER.info(
                "Restored %d queued light/switch operation(s)%s",
                restored,
                " (test mode: paused)" if self.core.paused else "",
            )
            if not self.core.paused:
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
        await self._store.async_save(self._save_data())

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
        self._store.async_delay_save(self._save_data, 1.0)

    # -- operations -----------------------------------------------------

    async def async_enqueue(
        self,
        entity_ids: Iterable[str] | None = None,
        *,
        turn_on: bool = True,
        brightness_pct: Any = None,
        entries: Iterable[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Queue operations, either shared-settings or per-entry.

        ``entity_ids`` share ``turn_on``/``brightness_pct``; ``entries``
        is a list of per-entity dicts (entity_id, turn_on,
        brightness_pct).  Both may be given in one call; shared entries
        queue first.  An entity named more than once in the call is
        queued once, later repeats are reported as skipped.
        """
        specs: list[dict[str, Any]] = [
            {
                "entity_id": entity_id,
                "turn_on": turn_on,
                "brightness_pct": brightness_pct,
            }
            for entity_id in (entity_ids or [])
        ]
        specs.extend(dict(entry) for entry in (entries or []))
        for spec in specs:
            if self._is_zwave(str(spec.get("entity_id", ""))):
                spec["refresh_first"] = True
        try:
            queued, skipped = self.core.enqueue_specs(specs)
        except QueueValidationError as err:
            raise HomeAssistantError(str(err)) from err
        entries = queued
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
        if not self.core.paused:
            self._ensure_worker()
        return {
            "queued": [entry.as_dict() for entry in entries],
            "skipped_duplicates": skipped,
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

    async def async_set_paused(self, paused: bool) -> dict[str, Any]:
        """Test mode: hold entries in the queue without processing.

        Switching pause on lets an entry already executing finish, then
        holds the rest.  Switching it off resumes processing.  The
        paused state is persisted with the queue.
        """
        self.core.set_paused(paused)
        _LOGGER.info(
            "Light and Switch Queue %s",
            "paused (test mode: entries will accumulate)"
            if paused
            else "resumed",
        )
        self._notify()
        if not paused:
            self._ensure_worker()
        return self.core.snapshot()

    async def async_set_refresh_poll_ms(self, value: float) -> dict[str, Any]:
        """Set the Z-Wave refresh timestamp poll delay (device number)."""
        ms = self.core.set_refresh_poll_ms(value)
        _LOGGER.info("Z-Wave refresh poll delay set to %d ms", ms)
        self._notify()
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

    def _is_zwave(self, entity_id: str) -> bool:
        registry_entry = er.async_get(self.hass).async_get(entity_id)
        return (
            registry_entry is not None
            and registry_entry.platform == ZWAVE_PLATFORM
        )

    async def _async_execute(
        self, entry: QueueEntry
    ) -> dict[str, Any] | None:
        if entry.kind == KIND_REFRESH:
            return await self._async_refresh_zwave(entry)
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
        return None

    async def _async_refresh_zwave(
        self, entry: QueueEntry
    ) -> dict[str, Any]:
        """Refresh a Z-Wave entity and wait for its timestamp to move.

        Captures the entity's ``last_updated`` immediately before
        calling ``zwave_js.refresh_value``, then checks up to
        REFRESH_ATTEMPTS times, ``refresh_poll_ms`` apart (the device
        number, default 200 ms), for the timestamp to change.  No
        change means this step fails, which blocks downstream entries
        for the entity until the queue completes (QueueCore.drain).
        """
        state = self.hass.states.get(entry.entity_id)
        if state is None:
            raise HomeAssistantError(
                f"{entry.entity_id} does not exist (any more); "
                "Z-Wave refresh cannot run"
            )
        timestamp_before = state.last_updated
        _LOGGER.debug(
            "Refreshing Z-Wave values for %s (timestamp before: %s)",
            entry.entity_id,
            timestamp_before,
        )
        await self.hass.services.async_call(
            ZWAVE_PLATFORM,
            "refresh_value",
            {"entity_id": entry.entity_id},
            blocking=True,
        )
        for attempt in range(1, REFRESH_ATTEMPTS + 1):
            current = self.hass.states.get(entry.entity_id)
            if current is not None and current.last_updated != timestamp_before:
                return {
                    "detail": (
                        "Z-Wave timestamp changed after "
                        f"{attempt} check(s)"
                    ),
                    "refresh_attempts": attempt,
                }
            if attempt < REFRESH_ATTEMPTS:
                await asyncio.sleep(self.core.refresh_poll_ms / 1000)
        raise HomeAssistantError(
            f"Z-Wave refresh produced no timestamp change for "
            f"{entry.entity_id} after {REFRESH_ATTEMPTS} checks "
            f"({self.core.refresh_poll_ms} ms apart)"
        )
