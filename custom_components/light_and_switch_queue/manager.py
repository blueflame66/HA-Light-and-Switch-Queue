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
    ConfirmationTimeout,
    EntrySkipped,
    QueueCore,
    QueueEntry,
    QueueValidationError,
    describe_desired_state,
    is_at_desired_state,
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

    async def async_set_confirm_timeout_ms(
        self, value: float
    ) -> dict[str, Any]:
        """Set the desired-state confirmation timeout (device number)."""
        ms = self.core.set_confirm_timeout_ms(value)
        _LOGGER.info("State confirmation timeout set to %d ms", ms)
        self._notify()
        return self.core.snapshot()

    async def async_set_max_retries(self, value: float) -> dict[str, Any]:
        """Set the confirmation-timeout retry limit (device number)."""
        retries = self.core.set_max_retries(value)
        _LOGGER.info("Number of retries set to %d", retries)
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
        desired = describe_desired_state(entry, state.attributes)
        if is_at_desired_state(entry, state.state, state.attributes):
            raise EntrySkipped(
                f"Skipped: {entry.entity_id} is already at the desired "
                f"state ({desired})"
            )
        data = service_data_for(entry, state.attributes)
        _LOGGER.debug(
            "Executing queued %s.%s for %s", entry.domain, entry.action, data
        )
        await self.hass.services.async_call(
            entry.domain, entry.action, data, blocking=True
        )
        return await self._async_confirm_desired_state(entry, desired)

    async def _async_confirm_desired_state(
        self, entry: QueueEntry, desired: str
    ) -> dict[str, Any]:
        """Watch until the entity reaches the desired state.

        Checks every 100 ms for up to ``confirm_timeout_ms`` (the
        device number, default 5000 ms).  Not reaching it in time
        fails the entry.
        """
        timeout_ms = self.core.confirm_timeout_ms
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            current = self.hass.states.get(entry.entity_id)
            elapsed_ms = round((loop.time() - started) * 1000)
            if current is not None and is_at_desired_state(
                entry, current.state, current.attributes
            ):
                return {
                    "detail": (
                        f"Reached desired state ({desired}) "
                        f"in {elapsed_ms} ms"
                    ),
                    "confirm_ms": elapsed_ms,
                }
            if elapsed_ms >= timeout_ms:
                last = current.state if current is not None else "missing"
                raise ConfirmationTimeout(
                    f"{entry.entity_id} did not reach the desired state "
                    f"({desired}) within {timeout_ms} ms "
                    f"(last state: {last})"
                )
            await asyncio.sleep(
                min(0.1, max(0.0, (timeout_ms - elapsed_ms) / 1000))
            )

    def _zwave_node(self, entity_id: str) -> Any | None:
        """The zwave_js node for an entity, or None if unavailable.

        Uses zwave_js internals; any failure (integration not loaded,
        API moved) falls back to the timestamp check alone.
        """
        try:
            from homeassistant.components.zwave_js.helpers import (
                async_get_node_from_entity_id,
            )

            return async_get_node_from_entity_id(self.hass, entity_id)
        except Exception as err:  # noqa: BLE001 - deliberate fallback
            _LOGGER.debug(
                "No Z-Wave node for %s (%s); timestamp check only",
                entity_id,
                err,
            )
            return None

    async def _async_refresh_zwave(
        self, entry: QueueEntry
    ) -> dict[str, Any]:
        """Refresh a Z-Wave entity and wait for the device to answer.

        Listening for the node's ``value updated`` event is the
        primary signal: it fires even when the refreshed value is
        unchanged, whereas the entity's ``last_updated`` /
        ``last_reported`` timestamps do not move in that case (HA
        does not rewrite an identical state).  The timestamp change
        is kept as a fallback signal.  Checks up to REFRESH_ATTEMPTS
        times, ``refresh_poll_ms`` apart (the device number, default
        200 ms).  No answer means this step fails, which blocks
        downstream entries for the entity until the queue completes
        (QueueCore.drain).
        """
        state = self.hass.states.get(entry.entity_id)
        if state is None:
            raise HomeAssistantError(
                f"{entry.entity_id} does not exist (any more); "
                "Z-Wave refresh cannot run"
            )
        timestamps_before = (state.last_updated, state.last_reported)
        answered = asyncio.Event()
        unsubscribe = None
        node = self._zwave_node(entry.entity_id)
        if node is not None:
            try:
                unsubscribe = node.on(
                    "value updated", lambda _event: answered.set()
                )
            except Exception as err:  # noqa: BLE001 - deliberate fallback
                _LOGGER.debug(
                    "Cannot listen for Z-Wave value updates on %s (%s)",
                    entry.entity_id,
                    err,
                )
                unsubscribe = None
        _LOGGER.debug(
            "Refreshing Z-Wave values for %s (timestamps before: %s, "
            "event listener: %s)",
            entry.entity_id,
            timestamps_before,
            "on" if unsubscribe is not None else "off",
        )
        try:
            await self.hass.services.async_call(
                ZWAVE_PLATFORM,
                "refresh_value",
                {"entity_id": entry.entity_id},
                blocking=True,
            )
            for attempt in range(1, REFRESH_ATTEMPTS + 1):
                if answered.is_set():
                    return {
                        "detail": (
                            "Z-Wave device answered (value updated) "
                            f"after {attempt} check(s)"
                        ),
                        "refresh_attempts": attempt,
                    }
                current = self.hass.states.get(entry.entity_id)
                if current is not None and (
                    current.last_updated,
                    current.last_reported,
                ) != timestamps_before:
                    return {
                        "detail": (
                            "Z-Wave timestamp changed after "
                            f"{attempt} check(s)"
                        ),
                        "refresh_attempts": attempt,
                    }
                if attempt < REFRESH_ATTEMPTS:
                    await asyncio.sleep(self.core.refresh_poll_ms / 1000)
        finally:
            if callable(unsubscribe):
                unsubscribe()
        raise HomeAssistantError(
            f"Z-Wave refresh got no answer from {entry.entity_id} "
            f"after {REFRESH_ATTEMPTS} checks "
            f"({self.core.refresh_poll_ms} ms apart)"
        )
