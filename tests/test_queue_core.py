"""Tests for the pure queue logic (no Home Assistant needed).

Run with:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "light_and_switch_queue"
    ),
)

import queue_core
from queue_core import QueueCore, QueueValidationError


class ValidationTests(unittest.TestCase):
    def test_only_lights_and_switches(self) -> None:
        self.assertEqual(
            queue_core.validate_entity_ids(["light.kitchen", "switch.pump"]),
            ["light.kitchen", "switch.pump"],
        )
        for bad in (["sensor.temp"], ["light"], ["light."], [".kitchen"], []):
            with self.assertRaises(QueueValidationError):
                queue_core.validate_entity_ids(bad)

    def test_entity_once_per_call_order_preserved(self) -> None:
        self.assertEqual(
            queue_core.validate_entity_ids(
                ["switch.b", "light.a", "switch.b", "light.a", "light.c"]
            ),
            ["switch.b", "light.a", "light.c"],
        )

    def test_brightness_validation(self) -> None:
        self.assertIsNone(queue_core.validate_brightness_pct(None))
        self.assertEqual(queue_core.validate_brightness_pct(50), 50)
        self.assertEqual(queue_core.validate_brightness_pct(50.0), 50)
        for bad in (0, 101, "bright"):
            with self.assertRaises(QueueValidationError):
                queue_core.validate_brightness_pct(bad)

    def test_dimmable_detection(self) -> None:
        self.assertTrue(
            queue_core.is_dimmable({"supported_color_modes": ["brightness"]})
        )
        self.assertTrue(queue_core.is_dimmable({"brightness": 128}))
        self.assertFalse(
            queue_core.is_dimmable({"supported_color_modes": ["onoff"]})
        )
        self.assertFalse(queue_core.is_dimmable({}))
        self.assertFalse(queue_core.is_dimmable(None))

    def test_brightness_only_for_dimmable_light_turn_on(self) -> None:
        dimmable = {"supported_color_modes": ["color_temp"]}
        plain = {"supported_color_modes": ["onoff"]}

        entry = queue_core.QueueEntry("light.a", True, 40)
        self.assertEqual(
            queue_core.service_data_for(entry, dimmable),
            {"entity_id": "light.a", "brightness_pct": 40},
        )
        self.assertEqual(
            queue_core.service_data_for(entry, plain), {"entity_id": "light.a"}
        )

        switch = queue_core.QueueEntry("switch.a", True, 40)
        self.assertEqual(
            queue_core.service_data_for(switch, dimmable),
            {"entity_id": "switch.a"},
        )

        off = queue_core.QueueEntry("light.a", False, 40)
        self.assertEqual(
            queue_core.service_data_for(off, dimmable), {"entity_id": "light.a"}
        )


class QueueBehaviourTests(unittest.IsolatedAsyncioTestCase):
    async def test_fifo_one_at_a_time_and_removed_after_execution(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "switch.b"], turn_on=True, brightness_pct=60)
        core.enqueue(["light.a"], turn_on=False)  # same entity, later call

        running: list[str] = []
        executed: list[tuple[str, bool, int | None]] = []
        max_concurrent = 0

        async def executor(entry: queue_core.QueueEntry) -> None:
            nonlocal max_concurrent
            running.append(entry.entity_id)
            max_concurrent = max(max_concurrent, len(running))
            await asyncio.sleep(0.01)
            executed.append((entry.entity_id, entry.turn_on, entry.brightness_pct))
            running.remove(entry.entity_id)

        await core.drain(executor)

        self.assertEqual(
            executed,
            # switch.b brightness is dropped: switches ignore brightness
            [("light.a", True, 60), ("switch.b", True, None), ("light.a", False, None)],
        )
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(core.remaining_count, 0)
        self.assertIsNone(core.active)
        self.assertEqual(core.last_completed["entity_id"], "light.a")
        self.assertIsNone(core.last_error)

    async def test_delay_between_entries_not_after_last(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b", "light.c"])
        sleeps: list[float] = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            return None

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        await core.drain(executor, delay_seconds=0.5, sleep=fake_sleep)
        self.assertEqual(sleeps, [0.5, 0.5])

    async def test_failed_entry_recorded_dropped_and_queue_continues(self) -> None:
        core = QueueCore()
        core.enqueue(["light.bad", "light.good"])
        executed: list[str] = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            if entry.entity_id == "light.bad":
                raise RuntimeError("device unreachable")
            executed.append(entry.entity_id)

        await core.drain(executor)

        self.assertEqual(executed, ["light.good"])
        self.assertEqual(core.remaining_count, 0)
        self.assertEqual(core.last_error["entity_id"], "light.bad")
        self.assertIn("device unreachable", core.last_error["error"])

    async def test_clear_removes_pending_but_not_active(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b", "light.c"])
        started = asyncio.Event()
        release = asyncio.Event()
        executed: list[str] = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            executed.append(entry.entity_id)
            started.set()
            await release.wait()

        task = asyncio.create_task(core.drain(executor))
        await started.wait()
        self.assertEqual(core.active.entity_id, "light.a")
        self.assertEqual(core.clear(), 2)
        release.set()
        await task

        self.assertEqual(executed, ["light.a"])
        self.assertEqual(core.remaining_count, 0)

    async def test_enqueue_while_draining_extends_queue(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a"])
        executed: list[str] = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            executed.append(entry.entity_id)
            if entry.entity_id == "light.a":
                core.enqueue(["switch.late"], turn_on=False)

        await core.drain(executor)
        self.assertEqual(executed, ["light.a", "switch.late"])

    def test_storage_round_trip_includes_active_first(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a"], brightness_pct=25)
        core.enqueue(["switch.b"], turn_on=False)
        core.active = core._pending.pop(0)

        restored = QueueCore()
        self.assertEqual(restored.restore(core.storage_data()), 2)
        snapshot = restored.snapshot()
        self.assertEqual(
            [item["entity_id"] for item in snapshot["queue"]],
            ["light.a", "switch.b"],
        )
        self.assertEqual(snapshot["queue"][0]["brightness_pct"], 25)
        self.assertEqual(snapshot["queue"][1]["action"], "turn_off")

    def test_restore_skips_garbage(self) -> None:
        core = QueueCore()
        restored = core.restore(
            {
                "entries": [
                    {"entity_id": "sensor.nope"},
                    {"nope": True},
                    {"entity_id": "light.ok", "brightness_pct": 999},
                    {"entity_id": "switch.ok"},
                ]
            }
        )
        self.assertEqual(restored, 1)
        self.assertEqual(core.pending[0].entity_id, "switch.ok")

    async def test_entries_with_per_entity_settings(self) -> None:
        core = QueueCore()
        entries, skipped = core.enqueue_specs(
            [
                {"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 60},
                {"entity_id": "switch.pump", "turn_on": False},
                {"entity_id": "light.hall", "brightness_pct": 25},
                {"entity_id": "light.kitchen", "turn_on": False},  # repeat: skipped
            ]
        )
        self.assertEqual(skipped, ["light.kitchen"])
        executed = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            executed.append((entry.entity_id, entry.turn_on, entry.brightness_pct))

        await core.drain(executor)
        self.assertEqual(
            executed,
            [
                ("light.kitchen", True, 60),
                ("switch.pump", False, None),
                ("light.hall", True, 25),  # turn_on defaults to True
            ],
        )

    async def test_bad_entry_queues_nothing(self) -> None:
        core = QueueCore()
        with self.assertRaises(QueueValidationError):
            core.enqueue_specs(
                [
                    {"entity_id": "light.ok"},
                    {"entity_id": "sensor.nope"},
                ]
            )
        self.assertEqual(core.remaining_count, 0)

    async def test_paused_queue_accumulates_until_resumed(self) -> None:
        core = QueueCore()
        core.set_paused(True)
        core.enqueue(["light.a", "switch.b"])
        executed = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            executed.append(entry.entity_id)

        await core.drain(executor)
        self.assertEqual(executed, [])
        self.assertEqual(core.remaining_count, 2)
        self.assertTrue(core.snapshot()["paused"])

        core.set_paused(False)
        await core.drain(executor)
        self.assertEqual(executed, ["light.a", "switch.b"])
        self.assertEqual(core.remaining_count, 0)

    async def test_pause_mid_drain_finishes_active_then_holds(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b", "light.c"])
        executed = []

        async def executor(entry: queue_core.QueueEntry) -> None:
            executed.append(entry.entity_id)
            core.set_paused(True)

        await core.drain(executor)
        self.assertEqual(executed, ["light.a"])
        self.assertEqual(core.pending_count, 2)

    def test_paused_state_survives_storage_round_trip(self) -> None:
        core = QueueCore()
        core.set_paused(True)
        core.enqueue(["light.a"])
        restored = QueueCore()
        restored.restore(core.storage_data())
        self.assertTrue(restored.paused)
        self.assertEqual(restored.pending_count, 1)

    async def test_zwave_refresh_entry_inserted_before_action(self) -> None:
        core = QueueCore()
        entries, skipped = core.enqueue_specs(
            [
                {"entity_id": "switch.garage", "turn_on": False, "refresh_first": True},
                {"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 50},
            ]
        )
        self.assertEqual(skipped, [])
        self.assertEqual(
            [(e.entity_id, e.kind, e.action) for e in entries],
            [
                ("switch.garage", "refresh", "refresh"),
                ("switch.garage", "action", "turn_off"),
                ("light.kitchen", "action", "turn_on"),
            ],
        )
        snapshot = core.snapshot()
        self.assertIn("age_seconds", snapshot["queue"][0])
        self.assertGreaterEqual(snapshot["queue"][0]["age_seconds"], 0)

    async def test_failed_refresh_blocks_downstream_same_entity_only(self) -> None:
        core = QueueCore()
        core.enqueue_specs(
            [{"entity_id": "switch.garage", "turn_on": False, "refresh_first": True}]
        )
        # Later calls queue more for the same entity, plus another entity.
        core.enqueue_specs(
            [{"entity_id": "switch.garage", "turn_on": True, "refresh_first": True}]
        )
        core.enqueue(["light.kitchen"])
        executed = []

        async def executor(entry: queue_core.QueueEntry):
            executed.append((entry.entity_id, entry.kind))
            if entry.kind == "refresh":
                raise RuntimeError("no timestamp change after 25 checks")
            return None

        await core.drain(executor)

        # Refresh failed; its action and the later garage refresh+action
        # were skipped; the unrelated light still ran.
        self.assertEqual(
            executed, [("switch.garage", "refresh"), ("light.kitchen", "action")]
        )
        outcomes = [(h["entity_id"], h["kind"], h["outcome"]) for h in core.history]
        self.assertEqual(
            outcomes,
            [
                ("switch.garage", "refresh", "failed"),
                ("switch.garage", "action", "skipped"),
                ("switch.garage", "refresh", "skipped"),
                ("switch.garage", "action", "skipped"),
                ("light.kitchen", "action", "completed"),
            ],
        )
        self.assertIn("blocked", core.history[1]["reason"])
        # Queue complete: the block has cleared, so a fresh enqueue runs.
        self.assertEqual(core.blocked_entities, set())
        core.enqueue_specs(
            [{"entity_id": "switch.garage", "turn_on": True, "refresh_first": True}]
        )

        async def ok_executor(entry: queue_core.QueueEntry):
            executed.append((entry.entity_id, entry.kind))
            return {"detail": "timestamp changed"} if entry.kind == "refresh" else None

        await core.drain(ok_executor)
        self.assertEqual(
            executed[-2:],
            [("switch.garage", "refresh"), ("switch.garage", "action")],
        )
        self.assertEqual(core.history[-2]["detail"], "timestamp changed")

    def test_history_blocked_and_kind_survive_storage(self) -> None:
        core = QueueCore()
        core.enqueue_specs(
            [{"entity_id": "switch.garage", "refresh_first": True}]
        )
        core.blocked_entities.add("switch.other")
        core.history.append({"entity_id": "light.a", "outcome": "completed"})
        restored = QueueCore()
        self.assertEqual(restored.restore(core.storage_data()), 2)
        self.assertEqual(
            [(e.entity_id, e.kind) for e in restored.pending],
            [("switch.garage", "refresh"), ("switch.garage", "action")],
        )
        self.assertEqual(restored.blocked_entities, {"switch.other"})
        self.assertEqual(restored.history[0]["outcome"], "completed")

    def test_age_seconds(self) -> None:
        from datetime import UTC, datetime, timedelta

        entry = queue_core.QueueEntry("light.a")
        entry.queued_at = (datetime.now(UTC) - timedelta(seconds=42)).isoformat()
        self.assertIn(entry.age_seconds, (42, 43))
        self.assertEqual(entry.as_dict()["age_seconds"], entry.age_seconds)

    async def test_history_records_queue_wait_and_run_ms(self) -> None:
        from datetime import UTC, datetime, timedelta

        core = QueueCore()
        core.enqueue(["light.a", "light.b"])
        # Pretend the first entry sat in the queue for ~1.5 s.
        core._pending[0].queued_at = (
            datetime.now(UTC) - timedelta(milliseconds=1500)
        ).isoformat(timespec="milliseconds")

        async def executor(entry: queue_core.QueueEntry) -> None:
            await asyncio.sleep(0.02)

        await core.drain(executor)
        first, second = core.history
        self.assertGreaterEqual(first["queue_wait_ms"], 1500)
        self.assertLess(first["queue_wait_ms"], 2500)
        self.assertGreaterEqual(first["run_ms"], 15)
        # Second entry waited behind the first one's run time.
        self.assertGreaterEqual(second["queue_wait_ms"], 15)
        self.assertIsNotNone(second["started_at"])

    def test_refresh_poll_ms_default_clamp_and_storage(self) -> None:
        core = QueueCore()
        self.assertEqual(core.refresh_poll_ms, 200)
        self.assertEqual(core.set_refresh_poll_ms(350), 350)
        self.assertEqual(core.set_refresh_poll_ms(1), 10)
        self.assertEqual(core.set_refresh_poll_ms(99999), 5000)
        self.assertEqual(core.set_refresh_poll_ms("junk"), 200)
        core.set_refresh_poll_ms(275)
        restored = QueueCore()
        restored.restore(core.storage_data())
        self.assertEqual(restored.refresh_poll_ms, 275)
        self.assertEqual(restored.snapshot()["refresh_poll_ms"], 275)

    def test_restore_without_entries_keeps_settings(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a"])
        core.set_paused(True)
        core.set_refresh_poll_ms(300)
        restored = QueueCore()
        count = restored.restore(core.storage_data(), restore_entries=False)
        self.assertEqual(count, 0)
        self.assertEqual(restored.pending_count, 0)
        self.assertTrue(restored.paused)
        self.assertEqual(restored.refresh_poll_ms, 300)

    def test_switch_brightness_ignored(self) -> None:
        core = QueueCore()
        entries, _ = core.enqueue_specs(
            [
                {"entity_id": "switch.pump", "turn_on": True, "brightness_pct": 70},
                {"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 70},
            ]
        )
        self.assertIsNone(entries[0].brightness_pct)
        self.assertEqual(entries[1].brightness_pct, 70)

    def test_is_at_desired_state(self) -> None:
        dimmable = {"supported_color_modes": ["brightness"], "brightness": 128}
        entry = queue_core.QueueEntry("light.a", turn_on=True, brightness_pct=50)
        self.assertTrue(queue_core.is_at_desired_state(entry, "on", dimmable))
        self.assertFalse(queue_core.is_at_desired_state(entry, "off", dimmable))
        dim = {"supported_color_modes": ["brightness"], "brightness": 64}
        self.assertFalse(queue_core.is_at_desired_state(entry, "on", dim))
        # No brightness requested: on/off alone decides.
        plain = queue_core.QueueEntry("light.a", turn_on=True)
        self.assertTrue(queue_core.is_at_desired_state(plain, "on", dim))
        # Switch: brightness never counts.
        switch = queue_core.QueueEntry("switch.a", turn_on=False, brightness_pct=50)
        self.assertTrue(queue_core.is_at_desired_state(switch, "off", {}))
        self.assertEqual(
            queue_core.describe_desired_state(entry, dimmable),
            "on at 50% brightness",
        )

    async def test_entry_skipped_recorded_and_queue_continues(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b"])
        executed = []

        async def executor(entry: queue_core.QueueEntry):
            executed.append(entry.entity_id)
            if entry.entity_id == "light.a":
                raise queue_core.EntrySkipped(
                    "Skipped: light.a is already at the desired state (on)"
                )
            return {"detail": "Reached desired state (on) in 12 ms"}

        await core.drain(executor)
        self.assertEqual(executed, ["light.a", "light.b"])
        self.assertEqual(
            [(h["entity_id"], h["outcome"]) for h in core.history],
            [("light.a", "skipped"), ("light.b", "completed")],
        )
        self.assertIn("already at the desired state", core.history[0]["reason"])
        self.assertIsNone(core.last_error)

    def test_confirm_timeout_default_clamp_and_storage(self) -> None:
        core = QueueCore()
        self.assertEqual(core.confirm_timeout_ms, 5000)
        self.assertEqual(core.set_confirm_timeout_ms(2500), 2500)
        self.assertEqual(core.set_confirm_timeout_ms(1), 100)
        self.assertEqual(core.set_confirm_timeout_ms(999999), 60000)
        core.set_confirm_timeout_ms(3000)
        restored = QueueCore()
        restored.restore(core.storage_data())
        self.assertEqual(restored.confirm_timeout_ms, 3000)

    async def test_confirmation_timeout_retries_then_fails(self) -> None:
        core = QueueCore()
        core.set_max_retries(3)
        core.enqueue_specs(
            [{"entity_id": "light.a", "turn_on": True, "brightness_pct": 40}]
        )
        core.enqueue(["light.b"])
        attempts = []

        async def executor(entry: queue_core.QueueEntry):
            attempts.append((entry.entity_id, entry.retry))
            if entry.entity_id == "light.a":
                raise queue_core.ConfirmationTimeout("did not reach on")
            return None

        await core.drain(executor)
        # Retry goes to the end of the queue, so light.b runs between
        # the first attempt and retry 1.  Initial retry count is 0.
        self.assertEqual(
            attempts,
            [("light.a", 0), ("light.b", 0), ("light.a", 1),
             ("light.a", 2), ("light.a", 3)],
        )
        outcomes = [(h["entity_id"], h["retry"], h["outcome"]) for h in core.history]
        self.assertEqual(
            outcomes,
            [("light.a", 0, "retry"), ("light.b", 0, "completed"),
             ("light.a", 1, "retry"), ("light.a", 2, "retry"),
             ("light.a", 3, "failed")],
        )
        self.assertIn("requeued as retry 1 of 3", core.history[0]["error"])
        self.assertIn("no retries left", core.history[-1]["error"])
        self.assertEqual(core.pending_count, 0)

    def test_max_retries_clamp_and_storage(self) -> None:
        core = QueueCore()
        self.assertEqual(core.max_retries, 3)
        self.assertEqual(core.set_max_retries(1), 3)
        self.assertEqual(core.set_max_retries(99), 7)
        self.assertEqual(core.set_max_retries(5), 5)
        restored = QueueCore()
        restored.restore(core.storage_data())
        self.assertEqual(restored.max_retries, 5)
        entry = queue_core.QueueEntry("light.a", retry=2)
        self.assertEqual(entry.as_dict()["retry"], 2)
        self.assertEqual(
            queue_core.QueueEntry.from_dict(entry.as_dict()).retry, 2
        )

    async def test_clear_suppresses_retry_requeue(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b"])

        async def executor(entry):
            core.clear()  # user clears while light.a is running
            raise queue_core.ConfirmationTimeout("did not reach on")

        await core.drain(executor)
        self.assertEqual(core.pending_count, 0)
        self.assertEqual(len(core.history), 1)
        self.assertEqual(core.history[0]["outcome"], "failed")
        self.assertIn("queue was cleared", core.history[0]["error"])

    def test_clear_history(self) -> None:
        core = QueueCore()
        core.history = [{"entity_id": "light.a"}, {"entity_id": "light.b"}]
        core.last_completed = {"entity_id": "light.a"}
        core.last_error = {"entity_id": "light.b"}
        self.assertEqual(core.clear_history(), 2)
        self.assertEqual(core.history, [])
        self.assertIsNone(core.last_completed)
        self.assertIsNone(core.last_error)

    def test_interrupted_active_entry_restored(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b"])
        active = core._pending.pop(0)
        core.active = active
        # Storage includes the active entry first.
        data = core.storage_data()
        self.assertEqual(
            [e["entity_id"] for e in data["entries"]],
            ["light.a", "light.b"],
        )
        # Unload path: cancelled worker clears active; restore it.
        core.active = None
        self.assertTrue(core.restore_interrupted(active))
        self.assertEqual(
            [e.entity_id for e in core.pending], ["light.a", "light.b"]
        )
        self.assertFalse(core.restore_interrupted(active))
        restored = QueueCore()
        restored.restore(data)
        self.assertEqual(
            [e.entity_id for e in restored.pending],
            ["light.a", "light.b"],
        )
        self.assertTrue(
            all(e.started_at is None for e in restored.pending)
        )

    async def test_retry_never_after_later_same_entity_command(self) -> None:
        core = QueueCore()
        # Separate calls: one call dedupes an entity, later calls
        # may queue another command for it.
        core.enqueue_specs([{"entity_id": "light.a", "turn_on": True}])
        core.enqueue_specs([
            {"entity_id": "light.b", "turn_on": True},
            {"entity_id": "light.a", "turn_on": False},
        ])
        order = []

        async def executor(entry):
            order.append((entry.entity_id, entry.turn_on, entry.retry))
            if entry.entity_id == "light.a" and entry.turn_on and entry.retry == 0:
                raise queue_core.ConfirmationTimeout("did not reach on")

        await core.drain(executor)
        # The retry of "a on" runs before the later "a off", never
        # after it; other entities still run in between.
        self.assertEqual(order, [
            ("light.a", True, 0),
            ("light.b", True, 0),
            ("light.a", True, 1),
            ("light.a", False, 0),
        ])

    async def test_clear_then_enqueue_still_suppresses_retry(self) -> None:
        core = QueueCore()
        core.enqueue(["light.a", "light.b"])
        order = []

        async def executor(entry):
            order.append(entry.entity_id)
            if entry.entity_id == "light.a":
                core.clear()
                core.enqueue(["light.c"])  # must not reset the clear
                raise queue_core.ConfirmationTimeout("did not reach on")

        await core.drain(executor)
        self.assertEqual(order, ["light.a", "light.c"])
        self.assertEqual(core.history[0]["outcome"], "failed")
        self.assertIn("queue was cleared", core.history[0]["error"])

    def test_history_keeps_latest_100(self) -> None:
        core = QueueCore()
        for i in range(120):
            core._record_history(
                queue_core.QueueEntry(f"light.e{i}"), "completed"
            )
        self.assertEqual(len(core.history), 100)
        self.assertEqual(core.history[0]["entity_id"], "light.e20")
        self.assertEqual(core.history[-1]["entity_id"], "light.e119")

    def test_device_settings_clamp_and_persist(self) -> None:
        core = QueueCore()
        self.assertEqual(core.set_delay_ms(750), 750)
        self.assertEqual(core.set_delay_ms(-5), 0)
        self.assertEqual(core.set_delay_ms(999999), 60000)
        self.assertEqual(core.set_refresh_attempts(5), 10)
        self.assertEqual(core.set_refresh_attempts(99), 50)
        self.assertEqual(core.set_refresh_attempts(30), 30)
        core.set_bypass_zwave_refresh(True)
        self.assertEqual(core.set_notify_service("pushover"), "pushover")
        restored = QueueCore()
        restored.restore(core.storage_data())
        self.assertEqual(restored.delay_ms, 60000)
        self.assertEqual(restored.refresh_attempts, 30)
        self.assertTrue(restored.bypass_zwave_refresh)
        self.assertEqual(restored.notify_service, "pushover")
        self.assertIsNone(core.set_notify_service("None"))

    async def test_failed_listener_only_on_failed(self) -> None:
        core = QueueCore()
        seen = []
        core.failed_listener = seen.append
        core.enqueue(["light.a", "light.b"])

        async def executor(entry):
            if entry.entity_id == "light.a":
                raise RuntimeError("boom")

        await core.drain(executor)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["entity_id"], "light.a")
        self.assertEqual(seen[0]["outcome"], "failed")


if __name__ == "__main__":
    unittest.main()
