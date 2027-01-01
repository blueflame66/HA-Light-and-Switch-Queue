# Changelog

## v0.4.0 — 2027-01-01

- **Delay between operations** moved from the integration
  configuration screen to a device number (milliseconds, default
  500). A previously configured value is carried over.
- New **Notification platform** select on the device: choose a
  `notify.*` service (e.g. pushover) and every entry whose
  outcome is failed sends it a message titled with the entity's
  friendly name, with the History Detail as the message.
  "None" (default) sends nothing.
- **Z-Wave refresh attempts** is now a device number, 10–50
  (default 25), instead of hard-coded.
- New **Bypass Z-Wave refresh** toggle on the device: while on,
  Z-Wave commands queue without a refresh entry, and refresh
  entries already queued complete as bypassed.

## v0.3.7 — 2026-12-31

- History can be filtered by entity: a dropdown above the History
  table lists every entity in the history (plus All entities),
  with a "Showing X of Y" count. The selection survives the
  panel's one-second refresh.
- History now keeps the latest 100 entries, double the previous
  50. Existing history is kept; it just grows further before the
  oldest entries drop off.

## v0.3.6 — 2026-12-31

- Added a brand icon (switch with queue dots), shown in HACS and
  Settings → Devices & Services.

## v0.3.5 — 2026-12-31

- A retry is requeued ahead of the first pending entry for the same
  entity, so it can never run after a later command for that entity
  and leave it in the wrong state. Other entities' entries still
  run in between.
- Enqueueing no longer resets the clear generation: clearing while
  a command runs suppresses its retry even if new entries are
  enqueued before it times out.
- An in-progress command is saved the moment it starts and again
  on Home Assistant shutdown, so a full HA restart (not just an
  integration reload) restores and reruns it.
- The configuration screen's **Delay between operations** is now
  in milliseconds (default 500, step 50). An existing seconds
  value is carried over (0.5 s becomes 500 ms) until edited.

## v0.3.4 — 2026-12-28

- Cache-bust the panel/card JavaScript URL with the version, so
  browsers stop serving the previous release's cached file (which
  hid the v0.3.3 Clear history button).

## v0.3.3 — 2026-12-28

- **Clear history** button in the Light Queue panel/card History
  section, plus a `light_and_switch_queue.clear_history` service.
- Clear now fully clears: an entry executing when Clear is pressed
  is no longer requeued as a retry if it then times out.
- A command interrupted by a reload/restart is put back at the
  front of the queue and saved, so it runs again instead of being
  lost.
- Restored entries wait until Home Assistant has fully started
  before processing, so devices that have not loaded yet are not
  dropped as nonexistent.
- Service calls have a timeout (confirmation timeout + 10 s,
  minimum 15 s; the Z-Wave refresh call likewise), so a hung call
  cannot stall the queue. A call that raises or times out retries
  like a confirmation timeout, bounded by Number of retries.
- The Z-Wave refresh answer must be an update of the entity's
  primary value; other node updates (power meter reports, say) no
  longer count.
- The Lovelace card JavaScript registers independent of the
  sidebar panel, so the card loads on dashboards even if the panel
  is turned off or was never opened.

## v0.3.2 — 2026-12-27

- History **Action** column shows the brightness for lights, e.g.
  "Turn on (50%)" (the queue view already has a Brightness column).

## v0.3.1 — 2026-12-27

- **Number of retries** device number (3–7, default 3, persisted).
  When the state-confirmation watch times out, the action entry is
  recreated at the end of the queue with its retry count
  incremented — no new Z-Wave refresh entry, since it already
  passed — and the timed-out attempt's History outcome is **retry**.
  When retries run out, the entry is **failed**.
- Queue view and History gain a **Retry** column; the initial
  attempt is retry 0.

## v0.3.0 — 2026-12-27

- Switches ignore requested brightness entirely (dropped at
  enqueue); only the on/off toggle counts.
- If an entity is already at the desired state (on/off, plus
  brightness for a dimmable light being turned on, ±1 percentage
  point), the command is not sent: the entry is skipped and History
  says it was already at that state.
- After a command is sent, the entity is watched until it reaches
  the desired state, for up to the new **State confirmation
  timeout** device number (default **5000 ms**, range
  100–60000 ms, persisted). Reaching it records the time taken in
  History; not reaching it in time marks the entry **failed** with
  the desired state, timeout, and last seen state.

## v0.2.3 — 2026-12-27

- Fix: every Z-Wave refresh step failed when the refreshed value was
  unchanged, because Home Assistant does not rewrite an identical
  state, so `last_updated` (and `last_reported`) never move. The
  refresh step now listens for the node's **value updated** event —
  which fires even for an unchanged value — as the primary "device
  answered" signal, with the timestamp change kept as a fallback.
  Still up to 25 checks at the editable poll delay; no answer still
  fails the step and blocks the entity until the queue completes.

## v0.2.2 — 2026-12-27

- History gains **Queue wait (ms)** — how long each entry sat in the
  queue before it started (skipped entries: until the skip decision)
  — and **Run (ms)** columns in the panel; history records carry
  `queue_wait_ms` and `run_ms`.
- The Z-Wave refresh timestamp-check delay is no longer hard-coded:
  **Z-Wave refresh poll delay** number on the device page (default
  **200 ms**, range 10–5000 ms, persisted across restarts). The
  refresh step still checks up to 25 times, now this far apart.

## v0.2.1 — 2026-12-27

- Queue view gains an **Age** column (seconds since the entry was
  queued, ticking every second); entries in service responses and
  sensor attributes carry `age_seconds`.
- Z-Wave entities get a **refresh entry** inserted immediately before
  their action entry. It calls `zwave_js.refresh_value`, then checks
  the entity's `last_updated` timestamp up to 25 times, 50 ms apart,
  for a change from the timestamp captured immediately before the
  refresh. No change = the refresh step fails.
- A failed refresh **blocks that entity until the queue completes**:
  its action entry and every later entry for the same entity are
  skipped; other entities keep running. The block clears when the
  queue drains.
- **History**: the panel (and sensor `history` attribute) shows recent
  completed, failed, and skipped entries with the reason/detail —
  including refresh failures and blocked skips. History persists
  across restarts (last 50).
- No entry runs until the previous one has finished, failed, or been
  skipped (unchanged, now stated explicitly).

## v0.2.0 — 2026-12-27

- Per-entry enqueue: `entries` list in one call/step, each row with its
  own entity, turn on/off toggle, and brightness (object-selector rows
  in the UI). The shared-group fields still work and can be combined;
  an entity named more than once in a call is queued once, repeats
  reported as `skipped_duplicates`.
- Test mode: **Test mode (pause processing)** switch on the device
  (plus `pause_queue` / `resume_queue` services) holds entries in the
  queue without processing them; resume to run them in order. Paused
  state persists across restarts.
- **Light Queue** sidebar panel (and `custom:light-and-switch-queue-card`
  Lovelace card) showing the queue in execution order with
  Refresh / Pause / Resume / Clear buttons, auto-refreshing every
  2 seconds. Sidebar visibility is a Configure option (default on).

## v0.1.0 — 2026-12-27

First release.

- `light_and_switch_queue.enqueue` service: queue one entry per light
  or switch entity (each entity once per call), with a turn on/off
  toggle and an optional brightness slider/input (1–100%) that applies
  only to dimmable lights being turned on.
- FIFO processing, strictly one operation at a time, each entry
  removed after execution; failed entries are recorded and dropped so
  the queue cannot wedge.
- Pending operations sensor (queue, active entry, last completed/error
  in attributes), Clear queue and Refresh queue buttons, and matching
  `clear_queue` / `get_queue` / `refresh_queue` services.
- Configure options: delay between operations (default 0.5 s) and
  whether pending operations survive a restart (default: yes,
  at-least-once execution).
