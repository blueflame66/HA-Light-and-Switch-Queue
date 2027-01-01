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
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STARTED,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DELAY_MS,
    CONF_DELAY_SECONDS,
    CONF_PERSIST_QUEUE,
    DEFAULT_PERSIST_QUEUE,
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
        self._started = False
        self._unsub_started: Callable[[], None] | None = None
        self._unsub_stop: Callable[[], None] | None = None
        self._saved_active_id: str | None = None

    @property
    def delay_ms(self) -> int:
        """Inter-command delay in milliseconds (device number)."""
        return self.core.delay_ms

    @property
    def delay_seconds(self) -> float:
        return self.core.delay_ms / 1000

    def _legacy_delay_ms(self) -> float | None:
        """Delay from the old config-screen option, if one was set."""
        options = {**self.entry.data, **self.entry.options}
        try:
            if CONF_DELAY_MS in options:
                return max(0.0, float(options[CONF_DELAY_MS]))
            if CONF_DELAY_SECONDS in options:
                return max(0.0, float(options[CONF_DELAY_SECONDS]) * 1000)
        except (TypeError, ValueError):
            pass
        return None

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
        self._unsub_stop = self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._async_ha_stop
        )
        stored = await self._store.async_load()
        restored = self.core.restore(
            stored,
            restore_entries=self.persist_queue,
        )
        if "delay_ms" not in (stored or {}) and (
            legacy := self._legacy_delay_ms()
        ) is not None:
            # Delay moved from the config screen to a device number
            # in v0.4.0; carry the configured value over once.
            self.core.set_delay_ms(legacy)
        self.core.failed_listener = self._on_entry_failed
        if restored:
            _LOGGER.info(
                "Restored %d queued light/switch operation(s)%s",
                restored,
                " (test mode: paused)" if self.core.paused else "",
            )
        # Restored entries must not run before devices have loaded:
        # an entity that does not exist yet would be dropped.  Wait
        # for HA to finish starting (immediately true on reload).
        self._started = bool(getattr(self.hass, "is_running", True))
        if self._started:
            if not self.core.paused:
                self._ensure_worker()
        else:
            self._unsub_started = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, self._async_ha_started
            )

    @callback
    def _async_ha_stop(self, _event: Any) -> None:
        """Save the queue, active entry included, on HA shutdown.

        A full Home Assistant restart does not unload integrations
        the way a reload does, so without this an in-progress
        command could be lost if the delayed save had not flushed.
        The active entry is also saved the moment it starts (see
        _notify), so it survives even a hard stop.
        """
        self._unsub_stop = None
        self.core.restore_interrupted(self.core.active)
        self.hass.async_create_task(
            self._store.async_save(self._save_data()),
            name="light_and_switch_queue_stop_save",
        )

    @callback
    def _async_ha_started(self, _event: Any) -> None:
        self._started = True
        self._unsub_started = None
        if not self.core.paused:
            self._ensure_worker()

    async def async_unload(self) -> None:
        if self._unsub_stop is not None:
            self._unsub_stop()
            self._unsub_stop = None
        if self._unsub_started is not None:
            self._unsub_started()
            self._unsub_started = None
        self.core.stop()
        interrupted = self.core.active
        if self._worker is not None and not self._worker.done():
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
        self._worker = None
        # A command cancelled mid-execution goes back to the front so
        # it is saved and runs again after reload/restart, instead of
        # being removed from what gets saved.
        if self.core.restore_interrupted(interrupted):
            _LOGGER.info(
                "Interrupted %s for %s requeued for after reload",
                interrupted.action,
                interrupted.entity_id,
            )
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
        active = self.core.active
        if active is not None and active.entry_id != self._saved_active_id:
            # Save immediately when a command starts, active entry
            # included, so a full HA restart (or crash) mid-command
            # restores and reruns it instead of losing it.
            self._saved_active_id = active.entry_id
            self.hass.async_create_task(
                self._store.async_save(self._save_data()),
                name="light_and_switch_queue_active_save",
            )
        else:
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
            if not self.core.bypass_zwave_refresh and self._is_zwave(
                str(spec.get("entity_id", ""))
            ):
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

    async def async_clear_history(self) -> dict[str, Any]:
        removed = self.core.clear_history()
        _LOGGER.info("Cleared %d history record(s)", removed)
        self._notify()
        return {"cleared_history": removed, **self.core.snapshot()}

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

    async def async_set_delay_ms(self, value: float) -> dict[str, Any]:
        ms = self.core.set_delay_ms(value)
        _LOGGER.info("Delay between operations set to %d ms", ms)
        self._notify()
        return self.core.snapshot()

    async def async_set_refresh_attempts(
        self, value: float
    ) -> dict[str, Any]:
        attempts = self.core.set_refresh_attempts(value)
        _LOGGER.info("Z-Wave refresh attempts set to %d", attempts)
        self._notify()
        return self.core.snapshot()

    async def async_set_bypass_zwave_refresh(
        self, bypass: bool
    ) -> dict[str, Any]:
        self.core.set_bypass_zwave_refresh(bypass)
        _LOGGER.info(
            "Z-Wave refresh %s", "bypassed" if bypass else "enabled"
        )
        self._notify()
        return self.core.snapshot()

    async def async_set_notify_service(
        self, service: str | None
    ) -> dict[str, Any]:
        selected = self.core.set_notify_service(service)
        _LOGGER.info(
            "Failure notifications %s",
            f"via notify.{selected}" if selected else "off",
        )
        self._notify()
        return self.core.snapshot()

    def notify_service_options(self) -> list[str]:
        """Selectable notification platforms: notify.* services.

        ``send_message`` (entity-targeted) and the generic ``notify``
        service are excluded; named platforms like ``pushover`` and
        ``mobile_app_*`` are what the select is for.
        """
        services = self.hass.services.async_services().get("notify", {})
        options = sorted(
            name
            for name in services
            if name not in ("send_message", "notify")
        )
        current = self.core.notify_service
        if current and current not in options:
            options.append(current)
        return ["None", *options]

    @callback
    def _on_entry_failed(self, record: dict[str, Any]) -> None:
        if self.core.notify_service:
            self.hass.async_create_task(
                self._async_notify_failed(record),
                name="light_and_switch_queue_failure_notify",
            )

    async def _async_notify_failed(self, record: dict[str, Any]) -> None:
        service = self.core.notify_service
        if not service:
            return
        entity_id = record.get("entity_id", "")
        state = self.hass.states.get(entity_id)
        title = (
            state.attributes.get("friendly_name")
            if state is not None
            else None
        ) or entity_id
        message = (
            record.get("error")
            or record.get("reason")
            or record.get("detail")
            or "Failed"
        )
        try:
            await self.hass.services.async_call(
                "notify",
                service,
                {"title": title, "message": message},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001 - never break the queue
            _LOGGER.warning(
                "Failure notification via notify.%s failed: %s",
                service,
                err,
            )

    async def async_refresh_queue(self) -> dict[str, Any]:
        """Re-publish the queue sensor state and return the queue."""
        self._notify()
        return self.core.snapshot()

    # -- worker ---------------------------------------------------------

    @callback
    def _ensure_worker(self) -> None:
        if not self._started:
            return  # _async_ha_started starts it once HA is up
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
            if self.core.bypass_zwave_refresh:
                return {"detail": "Z-Wave refresh bypassed"}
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
        timeout = max(15.0, self.core.confirm_timeout_ms / 1000 + 10.0)
        try:
            async with asyncio.timeout(timeout):
                await self.hass.services.async_call(
                    entry.domain, entry.action, data, blocking=True
                )
        except TimeoutError as err:
            raise ConfirmationTimeout(
                f"{entry.domain}.{entry.action} for {entry.entity_id} "
                f"did not return within {timeout:.0f} s"
            ) from err
        except Exception as err:
            # A failed call retries like a confirmation timeout
            # (bounded by Number of retries) instead of dropping.
            raise ConfirmationTimeout(
                f"{entry.domain}.{entry.action} for {entry.entity_id} "
                f"failed: {err}"
            ) from err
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

    def _zwave_value_id(self, entity_id: str) -> str | None:
        """The entity's primary Z-Wave value ID, or None."""
        try:
            from homeassistant.components.zwave_js.helpers import (
                get_value_id_from_unique_id,
            )

            registry_entry = er.async_get(self.hass).async_get(entity_id)
            if registry_entry is None:
                return None
            return get_value_id_from_unique_id(registry_entry.unique_id)
        except Exception as err:  # noqa: BLE001 - deliberate fallback
            _LOGGER.debug(
                "No Z-Wave value ID for %s (%s)", entity_id, err
            )
            return None

    @staticmethod
    def _value_matches(event: Any, target_value_id: str | None) -> bool:
        """True if a value-updated event is for the refreshed value.

        Any update from the node (a power meter report, say) used to
        count as the device answering; now the event's value must be
        the entity's primary value.  If the target is unknown, fall
        back to accepting any update rather than failing refreshes.
        """
        if not target_value_id:
            return True
        value = event.get("value") if isinstance(event, dict) else None
        if value is None:
            return False
        candidates: list[str] = []
        for attr in ("value_id", "id"):
            candidate = getattr(value, attr, None)
            if candidate:
                candidates.append(str(candidate))
        if isinstance(value, dict):
            for key in ("value_id", "id"):
                if value.get(key):
                    candidates.append(str(value[key]))
            command_class = value.get("commandClass", value.get("command_class"))
            endpoint = value.get("endpoint", 0)
            prop = value.get("property", value.get("property_"))
            prop_key = value.get("propertyKey", value.get("property_key"))
        else:
            command_class = getattr(value, "command_class", None)
            endpoint = getattr(value, "endpoint", 0)
            prop = getattr(value, "property_", getattr(value, "property", None))
            prop_key = getattr(value, "property_key", None)
        if command_class is not None and prop is not None:
            built = f"{command_class}-{endpoint}-{prop}"
            if prop_key is not None:
                built += f"-{prop_key}"
            candidates.append(built)
            # Target IDs can carry extra suffixes; command class,
            # endpoint and property identify the primary value.
            target_parts = str(target_value_id).split("-")
            if len(target_parts) >= 3 and target_parts[:3] == [
                str(command_class),
                str(endpoint),
                str(prop),
            ]:
                return True
        return str(target_value_id) in candidates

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
        is kept as a fallback signal.  Checks up to the configured
        refresh_attempts times, ``refresh_poll_ms`` apart (the device number, default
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
        target_value_id = self._zwave_value_id(entry.entity_id)
        if node is not None:
            try:
                unsubscribe = node.on(
                    "value updated",
                    lambda event: answered.set()
                    if self._value_matches(event, target_value_id)
                    else None,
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
            refresh_timeout = (
                self.core.refresh_attempts * self.core.refresh_poll_ms / 1000 + 15.0
            )
            try:
                async with asyncio.timeout(refresh_timeout):
                    await self.hass.services.async_call(
                        ZWAVE_PLATFORM,
                        "refresh_value",
                        {"entity_id": entry.entity_id},
                        blocking=True,
                    )
            except TimeoutError as err:
                raise HomeAssistantError(
                    f"Z-Wave refresh call for {entry.entity_id} did "
                    f"not return within {refresh_timeout:.0f} s"
                ) from err
            for attempt in range(1, self.core.refresh_attempts + 1):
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
                if attempt < self.core.refresh_attempts:
                    await asyncio.sleep(self.core.refresh_poll_ms / 1000)
        finally:
            if callable(unsubscribe):
                unsubscribe()
        raise HomeAssistantError(
            f"Z-Wave refresh got no answer from {entry.entity_id} "
            f"after {self.core.refresh_attempts} checks "
            f"({self.core.refresh_poll_ms} ms apart)"
        )
