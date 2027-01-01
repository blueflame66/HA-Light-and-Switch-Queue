"""Pure queue logic for Light and Switch Queue.

This module deliberately imports nothing from Home Assistant so the queue
rules can be unit tested on their own.  The Home Assistant facing glue
(services, entities, storage, actually calling light/switch services)
lives in manager.py and __init__.py.

Current processing rules:
  * FIFO: entries run strictly one at a time, in the order queued.
  * An entry is removed from the queue once it has been executed.
  * A failed entry is recorded in ``last_error`` and dropped, so one bad
    entity cannot wedge the queue forever.
  * Clearing removes pending entries only; an entry already executing
    is allowed to finish.
  * The same entity may appear in the queue more than once (e.g. on,
    then later off), but only once per enqueue call.
  * Test mode (paused): entries accumulate without being processed
    until processing is resumed.  An entry already executing when
    pause is switched on is allowed to finish.
  * No entry runs until the previous one has finished (completed,
    failed, or been skipped/rescheduled).
  * A Z-Wave action entry is preceded by a refresh entry for the same
    entity (``kind="refresh"``).  If the refresh fails to produce a
    timestamp change, that entity is blocked: its action entry and
    every later entry for the same entity are skipped (recorded in
    history) until the queue is completely drained, then the block
    clears.
  * Every finished entry lands in ``history`` (newest last, capped):
    completed, failed, and skipped outcomes are all shown.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

ALLOWED_DOMAINS = ("light", "switch")
HISTORY_LIMIT = 100
DEFAULT_REFRESH_POLL_MS = 200
MIN_REFRESH_POLL_MS = 10
MAX_REFRESH_POLL_MS = 5000
DEFAULT_CONFIRM_TIMEOUT_MS = 5000
MIN_CONFIRM_TIMEOUT_MS = 100
MAX_CONFIRM_TIMEOUT_MS = 60000
DEFAULT_MAX_RETRIES = 3
MIN_MAX_RETRIES = 3
MAX_MAX_RETRIES = 7
DEFAULT_DELAY_MS = 500
MIN_DELAY_MS = 0
MAX_DELAY_MS = 60000
DEFAULT_REFRESH_ATTEMPTS = 25
MIN_REFRESH_ATTEMPTS = 10
MAX_REFRESH_ATTEMPTS = 50
# Brightness match tolerance in percentage points (HA stores 0-255,
# so a requested percent rarely round-trips exactly).
BRIGHTNESS_TOLERANCE_PCT = 1
KIND_ACTION = "action"
KIND_REFRESH = "refresh"


class QueueValidationError(ValueError):
    """Raised when an enqueue request is not acceptable."""


class ConfirmationTimeout(Exception):
    """The entity did not reach the desired state in time.

    Drain recreates the action entry at the end of the queue with
    its retry count incremented (outcome "retry"), until the retry
    limit is reached, when the entry fails.
    """


class EntrySkipped(Exception):
    """Executor raises this to skip an entry without failing it.

    The entry is recorded in history as skipped with this reason;
    processing continues with the next entry.
    """


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _ms_between(start: str | None, end: str | None) -> int | None:
    start_dt, end_dt = _parse_iso(start), _parse_iso(end)
    if start_dt is None or end_dt is None:
        return None
    return max(0, round((end_dt - start_dt).total_seconds() * 1000))


@dataclass
class QueueEntry:
    """One queued light/switch operation."""

    entity_id: str
    turn_on: bool = True
    brightness_pct: int | None = None
    kind: str = KIND_ACTION
    retry: int = 0
    entry_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    queued_at: str = field(default_factory=_now_iso)
    started_at: str | None = None

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def action(self) -> str:
        if self.kind == KIND_REFRESH:
            return "refresh"
        return "turn_on" if self.turn_on else "turn_off"

    @property
    def age_seconds(self) -> int:
        """Whole seconds since the entry was queued."""
        try:
            queued = datetime.fromisoformat(self.queued_at)
        except ValueError:
            return 0
        if queued.tzinfo is None:
            queued = queued.replace(tzinfo=UTC)
        return max(0, int((datetime.now(UTC) - queued).total_seconds()))

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["action"] = self.action
        data["age_seconds"] = self.age_seconds
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> QueueEntry:
        return cls(
            entity_id=str(data["entity_id"]),
            turn_on=bool(data.get("turn_on", True)),
            brightness_pct=(
                int(data["brightness_pct"])
                if data.get("brightness_pct") is not None
                else None
            ),
            kind=(
                KIND_REFRESH
                if data.get("kind") == KIND_REFRESH
                else KIND_ACTION
            ),
            entry_id=str(data.get("entry_id") or uuid.uuid4().hex[:8]),
            queued_at=str(data.get("queued_at") or _now_iso()),
            started_at=(
                str(data["started_at"]) if data.get("started_at") else None
            ),
            retry=max(0, int(data.get("retry") or 0)),
        )


def validate_entity_ids(entity_ids: Iterable[str]) -> list[str]:
    """Return the ids de-duplicated (order preserved), or raise.

    Only the light and switch domains are accepted.  An entity may be
    named only once per enqueue call; repeats within the call are
    dropped rather than queued twice.
    """
    seen: set[str] = set()
    result: list[str] = []
    invalid: list[str] = []
    for raw in entity_ids:
        entity_id = str(raw).strip()
        if not entity_id or entity_id in seen:
            continue
        seen.add(entity_id)
        domain, dot, object_id = entity_id.partition(".")
        if not dot or not object_id or domain not in ALLOWED_DOMAINS:
            invalid.append(entity_id)
            continue
        result.append(entity_id)
    if invalid:
        raise QueueValidationError(
            "Only light and switch entities can be queued; "
            f"rejected: {', '.join(invalid)}"
        )
    if not result:
        raise QueueValidationError("No light or switch entities were given")
    return result


def validate_brightness_pct(brightness_pct: Any) -> int | None:
    """Normalise an optional brightness percentage to an int 1-100."""
    if brightness_pct is None:
        return None
    try:
        value = int(round(float(brightness_pct)))
    except (TypeError, ValueError) as err:
        raise QueueValidationError(
            f"Brightness must be a percentage between 1 and 100, got {brightness_pct!r}"
        ) from err
    if not 1 <= value <= 100:
        raise QueueValidationError(
            f"Brightness must be between 1 and 100 percent, got {value}"
        )
    return value


def is_dimmable(attributes: Mapping[str, Any] | None) -> bool:
    """Whether a light's state attributes say it supports brightness."""
    if not attributes:
        return False
    modes = attributes.get("supported_color_modes")
    if modes:
        return any(str(mode) != "onoff" for mode in modes)
    return attributes.get("brightness") is not None


def service_data_for(
    entry: QueueEntry, attributes: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Service data for executing one entry.

    Brightness is sent only when turning a dimmable light on.  It is
    never sent to switches, to non-dimmable lights, or on turn_off,
    where some integrations would reject it.
    """
    data: dict[str, Any] = {"entity_id": entry.entity_id}
    if (
        entry.turn_on
        and entry.domain == "light"
        and entry.brightness_pct is not None
        and is_dimmable(attributes)
    ):
        data["brightness_pct"] = entry.brightness_pct
    return data



def desired_brightness_pct(
    entry: QueueEntry, attributes: Mapping[str, Any] | None
) -> int | None:
    """Brightness that counts for this entry, or None.

    Only a dimmable light being turned on with a requested brightness.
    Switches, non-dimmable lights, and turn-off ignore brightness.
    """
    if (
        entry.turn_on
        and entry.domain == "light"
        and entry.brightness_pct is not None
        and is_dimmable(attributes)
    ):
        return entry.brightness_pct
    return None


def current_brightness_pct(attributes: Mapping[str, Any] | None) -> int | None:
    brightness = (attributes or {}).get("brightness")
    if brightness is None:
        return None
    try:
        return round(float(brightness) * 100 / 255)
    except (TypeError, ValueError):
        return None


def is_at_desired_state(
    entry: QueueEntry,
    state: str | None,
    attributes: Mapping[str, Any] | None,
) -> bool:
    """True if the entity is already at the entry's desired state."""
    if state != ("on" if entry.turn_on else "off"):
        return False
    desired = desired_brightness_pct(entry, attributes)
    if desired is None:
        return True
    current = current_brightness_pct(attributes)
    return (
        current is not None
        and abs(current - desired) <= BRIGHTNESS_TOLERANCE_PCT
    )


def describe_desired_state(
    entry: QueueEntry, attributes: Mapping[str, Any] | None
) -> str:
    desired = desired_brightness_pct(entry, attributes)
    if desired is not None:
        return f"on at {desired}% brightness"
    return "on" if entry.turn_on else "off"


Executor = Callable[[QueueEntry], Awaitable[dict[str, Any] | None]]
Notify = Callable[[], None]
Sleep = Callable[[float], Awaitable[None]]


class QueueCore:
    """FIFO queue of pending operations plus the one executing now."""

    def __init__(self) -> None:
        self._pending: list[QueueEntry] = []
        self.active: QueueEntry | None = None
        self.last_completed: dict[str, Any] | None = None
        self.last_error: dict[str, Any] | None = None
        self.paused = False
        self.history: list[dict[str, Any]] = []
        self.blocked_entities: set[str] = set()
        self.refresh_poll_ms = DEFAULT_REFRESH_POLL_MS
        self.confirm_timeout_ms = DEFAULT_CONFIRM_TIMEOUT_MS
        self.max_retries = DEFAULT_MAX_RETRIES
        self.delay_ms = DEFAULT_DELAY_MS
        self.refresh_attempts = DEFAULT_REFRESH_ATTEMPTS
        self.bypass_zwave_refresh = False
        self.notify_service: str | None = None
        # Called with the history record whenever an entry fails.
        self.failed_listener: Callable[[dict[str, Any]], None] | None = None
        self._stopped = False
        self._clear_generation = 0

    # -- inspection -----------------------------------------------------

    @property
    def pending(self) -> list[QueueEntry]:
        return list(self._pending)

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def remaining_count(self) -> int:
        """Operations still to run, including the one executing now."""
        return len(self._pending) + (1 if self.active is not None else 0)

    @property
    def processing(self) -> bool:
        return self.active is not None

    def snapshot(self) -> dict[str, Any]:
        return {
            "queue_length": self.remaining_count,
            "pending_count": self.pending_count,
            "processing": self.processing,
            "paused": self.paused,
            "active": self.active.as_dict() if self.active else None,
            "queue": [entry.as_dict() for entry in self._pending],
            "blocked_entities": sorted(self.blocked_entities),
            "refresh_poll_ms": self.refresh_poll_ms,
            "confirm_timeout_ms": self.confirm_timeout_ms,
            "max_retries": self.max_retries,
            "delay_ms": self.delay_ms,
            "refresh_attempts": self.refresh_attempts,
            "bypass_zwave_refresh": self.bypass_zwave_refresh,
            "notify_service": self.notify_service,
            "last_completed": self.last_completed,
            "last_error": self.last_error,
            "history": list(self.history),
        }

    def storage_data(self) -> dict[str, Any]:
        """Entries to persist, active first.

        The active entry is included so that if Home Assistant stops
        mid-operation the entry runs again after restart
        (at-least-once execution).
        """
        entries = ([self.active] if self.active else []) + self._pending
        return {
            "entries": [entry.as_dict() for entry in entries],
            "paused": self.paused,
            "blocked_entities": sorted(self.blocked_entities),
            "refresh_poll_ms": self.refresh_poll_ms,
            "confirm_timeout_ms": self.confirm_timeout_ms,
            "max_retries": self.max_retries,
            "delay_ms": self.delay_ms,
            "refresh_attempts": self.refresh_attempts,
            "bypass_zwave_refresh": self.bypass_zwave_refresh,
            "notify_service": self.notify_service,
            "history": list(self.history),
        }

    def restore(
        self, data: Mapping[str, Any] | None, *, restore_entries: bool = True
    ) -> int:
        """Load persisted state; returns how many entries restored.

        Settings, history, and paused state always restore; pending
        entries only when ``restore_entries`` (the persist-queue
        option) is on.
        """
        self.paused = bool((data or {}).get("paused", False))
        self.blocked_entities = {
            str(entity_id)
            for entity_id in (data or {}).get("blocked_entities", [])
        }
        self.history = [
            dict(item)
            for item in (data or {}).get("history", [])
            if isinstance(item, Mapping)
        ][-HISTORY_LIMIT:]
        self.set_refresh_poll_ms(
            (data or {}).get("refresh_poll_ms", DEFAULT_REFRESH_POLL_MS)
        )
        self.set_confirm_timeout_ms(
            (data or {}).get(
                "confirm_timeout_ms", DEFAULT_CONFIRM_TIMEOUT_MS
            )
        )
        self.set_max_retries(
            (data or {}).get("max_retries", DEFAULT_MAX_RETRIES)
        )
        self.set_delay_ms((data or {}).get("delay_ms", DEFAULT_DELAY_MS))
        self.set_refresh_attempts(
            (data or {}).get("refresh_attempts", DEFAULT_REFRESH_ATTEMPTS)
        )
        self.bypass_zwave_refresh = bool(
            (data or {}).get("bypass_zwave_refresh", False)
        )
        notify_service = (data or {}).get("notify_service")
        self.notify_service = (
            str(notify_service) if notify_service else None
        )
        if not restore_entries:
            self.blocked_entities.clear()
            return 0
        restored = 0
        for item in (data or {}).get("entries", []):
            try:
                entry = QueueEntry.from_dict(item)
                validate_entity_ids([entry.entity_id])
                entry.brightness_pct = (
                    None
                    if entry.domain == "switch"
                    else validate_brightness_pct(entry.brightness_pct)
                )
            except (KeyError, TypeError, ValueError):
                continue
            entry.started_at = None  # it has not started in this run
            self._pending.append(entry)
            restored += 1
        return restored

    # -- mutation -------------------------------------------------------

    def enqueue(
        self,
        entity_ids: Iterable[str],
        *,
        turn_on: bool = True,
        brightness_pct: Any = None,
    ) -> list[QueueEntry]:
        """Append one entry per entity, all sharing the same settings."""
        entries, _skipped = self.enqueue_specs(
            [
                {
                    "entity_id": entity_id,
                    "turn_on": turn_on,
                    "brightness_pct": brightness_pct,
                }
                for entity_id in entity_ids
            ]
        )
        return entries

    def enqueue_specs(
        self, specs: Iterable[Mapping[str, Any]]
    ) -> tuple[list[QueueEntry], list[str]]:
        """Append entries with per-entry settings.

        Each spec is a mapping with ``entity_id`` and optional
        ``turn_on`` (default True), ``brightness_pct``, and
        ``refresh_first`` (insert a Z-Wave refresh entry immediately
        before this action entry).  An entity may be named only once
        per call: later repeats are skipped and returned in the second
        list.  Returns (entries added, skipped duplicate entity ids).
        """
        specs = list(specs)
        if not specs:
            raise QueueValidationError("No light or switch entities were given")
        # Validate every entity id up front so a bad call queues nothing.
        validate_entity_ids([str(spec.get("entity_id", "")) for spec in specs])
        seen: set[str] = set()
        entries: list[QueueEntry] = []
        skipped: list[str] = []
        for spec in specs:
            entity_id = str(spec["entity_id"]).strip()
            if entity_id in seen:
                skipped.append(entity_id)
                continue
            seen.add(entity_id)
            if spec.get("refresh_first"):
                entries.append(
                    QueueEntry(entity_id=entity_id, kind=KIND_REFRESH)
                )
            entries.append(
                QueueEntry(
                    entity_id=entity_id,
                    turn_on=bool(spec.get("turn_on", True)),
                    # Switches ignore brightness: only the toggle counts.
                    brightness_pct=(
                        None
                        if entity_id.startswith("switch.")
                        else validate_brightness_pct(
                            spec.get("brightness_pct")
                        )
                    ),
                )
            )
        self._pending.extend(entries)
        self._stopped = False
        # _clear_generation is deliberately not reset here: clearing
        # while a command runs must still suppress its retry even if
        # new entries are enqueued before it times out.
        return entries, skipped

    def set_refresh_poll_ms(self, value: Any) -> int:
        """Set the Z-Wave refresh timestamp poll delay (ms, clamped)."""
        try:
            ms = int(round(float(value)))
        except (TypeError, ValueError):
            ms = DEFAULT_REFRESH_POLL_MS
        self.refresh_poll_ms = max(
            MIN_REFRESH_POLL_MS, min(MAX_REFRESH_POLL_MS, ms)
        )
        return self.refresh_poll_ms

    def set_confirm_timeout_ms(self, value: Any) -> int:
        """Set how long to watch for the desired state (ms, clamped)."""
        try:
            ms = int(round(float(value)))
        except (TypeError, ValueError):
            ms = DEFAULT_CONFIRM_TIMEOUT_MS
        self.confirm_timeout_ms = max(
            MIN_CONFIRM_TIMEOUT_MS, min(MAX_CONFIRM_TIMEOUT_MS, ms)
        )
        return self.confirm_timeout_ms

    def set_max_retries(self, value: Any) -> int:
        """Set the confirmation-timeout retry limit (3-7, clamped)."""
        try:
            retries = int(round(float(value)))
        except (TypeError, ValueError):
            retries = DEFAULT_MAX_RETRIES
        self.max_retries = max(
            MIN_MAX_RETRIES, min(MAX_MAX_RETRIES, retries)
        )
        return self.max_retries

    def set_delay_ms(self, value: Any) -> int:
        """Set the delay between operations (ms, clamped)."""
        try:
            ms = int(round(float(value)))
        except (TypeError, ValueError):
            ms = DEFAULT_DELAY_MS
        self.delay_ms = max(MIN_DELAY_MS, min(MAX_DELAY_MS, ms))
        return self.delay_ms

    def set_refresh_attempts(self, value: Any) -> int:
        """Set Z-Wave refresh checks before failing (10-50, clamped)."""
        try:
            attempts = int(round(float(value)))
        except (TypeError, ValueError):
            attempts = DEFAULT_REFRESH_ATTEMPTS
        self.refresh_attempts = max(
            MIN_REFRESH_ATTEMPTS, min(MAX_REFRESH_ATTEMPTS, attempts)
        )
        return self.refresh_attempts

    def set_bypass_zwave_refresh(self, bypass: bool) -> bool:
        self.bypass_zwave_refresh = bool(bypass)
        return self.bypass_zwave_refresh

    def set_notify_service(self, service: Any) -> str | None:
        """Notify service for failed outcomes; None/''/'None' = off."""
        text = str(service).strip() if service else ""
        self.notify_service = text if text and text != "None" else None
        return self.notify_service

    def set_paused(self, paused: bool) -> bool:
        """Switch test mode on/off; returns the new paused state."""
        self.paused = bool(paused)
        return self.paused

    def clear(self) -> int:
        """Remove all pending entries; returns how many were removed.

        The entry currently executing, if any, is not interrupted,
        but it will not be requeued as a retry if it then times out:
        clearing means clear.
        """
        removed = len(self._pending)
        self._pending.clear()
        self._clear_generation += 1
        if self.active is None:
            # Queue is complete; refresh-failure blocks end with it.
            self.blocked_entities.clear()
        return removed

    def clear_history(self) -> int:
        """Empty the history; returns how many records were removed."""
        removed = len(self.history)
        self.history.clear()
        self.last_completed = None
        self.last_error = None
        return removed

    def restore_interrupted(self, entry: QueueEntry | None) -> bool:
        """Put an interrupted active entry back at the front.

        Used on unload/reload so a command cancelled mid-execution is
        saved and runs again, instead of being lost.
        """
        if entry is None or entry in self._pending:
            return False
        if self.active is entry:
            self.active = None
        entry.started_at = None
        self._pending.insert(0, entry)
        return True

    def stop(self) -> None:
        """Ask the drain loop to exit after the current entry."""
        self._stopped = True

    # -- processing -----------------------------------------------------

    def _record_history(
        self, entry: QueueEntry, outcome: str, **extra: Any
    ) -> dict[str, Any]:
        finished_at = _now_iso()
        # How long the entry sat in the queue before it started (for a
        # skipped entry, until the skip decision), and how long it ran.
        wait_until = entry.started_at or finished_at
        record = {
            **entry.as_dict(),
            "outcome": outcome,
            "finished_at": finished_at,
            "queue_wait_ms": _ms_between(entry.queued_at, wait_until),
            "run_ms": _ms_between(entry.started_at, finished_at),
            **extra,
        }
        self.history.append(record)
        del self.history[:-HISTORY_LIMIT]
        if outcome == "failed" and self.failed_listener is not None:
            self.failed_listener(record)
        return record

    async def drain(
        self,
        executor: Executor,
        *,
        delay_seconds: float = 0.0,
        notify: Notify | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        """Execute pending entries one at a time until the queue empties.

        No entry starts until the previous one has finished, failed,
        or been skipped.  ``executor`` performs one entry, may return a
        detail dict for history, and raises on failure.  A failed
        refresh entry blocks its entity: the following action entry
        and every later entry for that entity are skipped (recorded in
        history) until the queue is completely drained.
        """
        while self._pending and not self._stopped and not self.paused:
            entry = self._pending.pop(0)
            if entry.entity_id in self.blocked_entities:
                self._record_history(
                    entry,
                    "skipped",
                    reason=(
                        f"Skipped: {entry.entity_id} is blocked after a "
                        "failed Z-Wave refresh until the queue completes"
                    ),
                )
                if notify:
                    notify()
                continue
            self.active = entry
            entry.started_at = _now_iso()
            clear_generation = self._clear_generation
            if notify:
                notify()
            skipped = False
            try:
                detail = await executor(entry)
            except EntrySkipped as err:
                skipped = True
                self._record_history(entry, "skipped", reason=str(err))
            except ConfirmationTimeout as err:
                if clear_generation != self._clear_generation:
                    self.last_error = self._record_history(
                        entry,
                        "failed",
                        error=(
                            f"{err}; queue was cleared while it ran, "
                            "not requeued"
                        ),
                    )
                    self.last_error["failed_at"] = self.last_error[
                        "finished_at"
                    ]
                elif entry.retry < self.max_retries:
                    # Recreate the action with the retry count
                    # incremented.  No refresh entry: it already
                    # passed for this entity.  The retry goes ahead
                    # of the first pending entry for the same entity
                    # (otherwise the end of the queue), so it can
                    # never run after a later command for that
                    # entity and leave it in the wrong state.
                    retry_entry = QueueEntry(
                        entity_id=entry.entity_id,
                        turn_on=entry.turn_on,
                        brightness_pct=entry.brightness_pct,
                        kind=KIND_ACTION,
                        retry=entry.retry + 1,
                    )
                    insert_at = next(
                        (
                            index
                            for index, pending in enumerate(self._pending)
                            if pending.entity_id == entry.entity_id
                        ),
                        len(self._pending),
                    )
                    self._pending.insert(insert_at, retry_entry)
                    self._record_history(
                        entry,
                        "retry",
                        error=(
                            f"{err}; requeued as retry "
                            f"{entry.retry + 1} of {self.max_retries}"
                        ),
                    )
                else:
                    self.last_error = self._record_history(
                        entry,
                        "failed",
                        error=(
                            f"{err}; no retries left "
                            f"({self.max_retries} used)"
                        ),
                    )
                    self.last_error["failed_at"] = self.last_error[
                        "finished_at"
                    ]
            except Exception as err:  # noqa: BLE001 - recorded, then dropped
                message = str(err) or err.__class__.__name__
                if entry.kind == KIND_REFRESH:
                    self.blocked_entities.add(entry.entity_id)
                self.last_error = self._record_history(
                    entry, "failed", error=message
                )
                self.last_error["failed_at"] = self.last_error["finished_at"]
            else:
                self.last_completed = self._record_history(
                    entry, "completed", **(detail or {})
                )
                self.last_completed["completed_at"] = self.last_completed[
                    "finished_at"
                ]
            finally:
                self.active = None
                if notify:
                    notify()
            if (
                not skipped
                and self._pending
                and not self._stopped
                and not self.paused
                and delay_seconds > 0
            ):
                await sleep(delay_seconds)
        if not self._pending and self.active is None:
            # Queue complete: refresh-failure blocks end here.
            self.blocked_entities.clear()
            if notify:
                notify()
