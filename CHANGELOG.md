# Changelog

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
