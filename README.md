# Light and Switch Queue

A Home Assistant custom integration (installable via HACS as a custom
repository) that queues light and switch operations and runs them
**strictly one at a time, in the order they were queued**, instead of
Home Assistant firing a whole batch of light/switch calls at once.

Each entry is removed from the queue once it has been executed. The
queue keeps growing as more operations are enqueued while it drains.

## Install

1. HACS → ⋮ → Custom repositories → add
   `https://github.com/blueflame66/HA-Light-and-Switch-Queue`
   with category **Integration**.
2. Install **Light and Switch Queue**, then restart Home Assistant.
3. Settings → Devices & services → Add integration →
   **Light and Switch Queue**. Set whether pending operations
   survive a restart (default: yes) and whether the **Light Queue**
   panel shows in the sidebar (default: yes). Both can be changed
   later under Configure. Everything else — delay between
   operations, retries, timeouts, Z-Wave refresh behaviour, failure
   notifications — is set on the device page.

## Queueing operations

Call the **`light_and_switch_queue.enqueue`** service (Developer tools
→ Actions, or as a step in a script/automation). There are two ways to
name operations in one call, and they can be combined:

**Entries** — one row per operation, each with its own settings. In the
UI each row has a light/switch picker, a turn on/off toggle, and a
brightness slider/input. Rows run in the order listed:

```yaml
action: light_and_switch_queue.enqueue
data:
  entries:
    - entity_id: light.kitchen
      turn_on: true
      brightness_pct: 60
    - entity_id: switch.water_pump
      turn_on: false
    - entity_id: light.hallway
      turn_on: true
      brightness_pct: 25
```

**Shared group** — several entities sharing one toggle/brightness,
queued before any Entries rows:

```yaml
action: light_and_switch_queue.enqueue
data:
  entity_id:
    - light.kitchen
    - light.hallway
  turn_on: true
  brightness_pct: 60
```

Rules either way: only `light` / `switch` entities; an entity may be
named only once in a single call (repeats are skipped and reported in
the response as `skipped_duplicates`); brightness (1–100%) applies only
to dimmable lights being turned on and is ignored for switches,
non-dimmable lights, and turn-off entries — leave it out to keep the
previous brightness. The same entity can be queued again by a later
call — for example turn on now, turn off later in the same queue.

The service returns response data (when requested) listing the entries
queued and the resulting queue.

## Seeing and clearing the queue

**Light Queue** in the Home Assistant sidebar is the easy view: the
queue in execution order (entity, action, brightness, queued time,
and **age in seconds**), the entry executing now, a **History** table
of recent completed / failed / skipped entries (with **queue wait**
and run time in milliseconds), and Refresh /
Pause (test mode) / Resume / Clear queue buttons, and a
**Clear history** button in the History section. It refreshes itself
every second. The same view is available as a Lovelace card,
`type: custom:light-and-switch-queue-card`. The sidebar panel can be
turned off under Configure; the card works either way.

The integration also creates one device, **Light and Switch Queue**,
with:

- **Pending operations** sensor — state is the number of operations
  still to run (including the one executing now). Attributes list the
  pending `queue` in execution order, the `active` entry, and the
  `last_completed` / `last_error` entries. It updates on every queue
  change.
- **Clear queue** button — removes every pending entry. An entry
  already executing is allowed to finish.
- **Refresh queue** button — forces the sensor to re-publish the
  current queue.
- **Number of retries** number — retries after a confirmation
  timeout (3–7, default 3). Editable on the device page; persists
  across restarts.
- **State confirmation timeout** number — how long to watch for the
  desired state after a command is sent, in milliseconds (default
  5000, range 100–60000). Editable on the device page; persists
  across restarts.
- **Z-Wave refresh poll delay** number — delay between answer
  checks in the Z-Wave refresh step, in milliseconds (default 200,
  range 10–5000). Editable on the device page; persists across
  restarts.
- **Delay between operations** number — delay between entries, in
  milliseconds (default 500, range 0–60000). Editable on the device
  page; persists across restarts.
- **Z-Wave refresh attempts** number — answer checks in the Z-Wave
  refresh step before it fails (10–50, default 25).
- **Bypass Z-Wave refresh** switch — while on, Z-Wave commands
  queue without a refresh entry.
- **Notification platform** select — a `notify.*` service (e.g.
  pushover) that receives a message for every failed outcome,
  titled with the entity's friendly name, message = the History
  Detail. `None` (default) sends nothing.
- **Test mode (pause processing)** switch — while on, entries
  accumulate in the queue and nothing executes, so you can inspect
  what a script queued before letting it run. An entry already
  executing finishes first. Turn it off to resume processing in
  order. The paused state survives a restart.

Matching services: `light_and_switch_queue.clear_queue`,
`light_and_switch_queue.get_queue` (returns the queue as response
data), `light_and_switch_queue.refresh_queue`,
`light_and_switch_queue.pause_queue`,
`light_and_switch_queue.resume_queue`, and
`light_and_switch_queue.clear_history`.

## Processing rules

- FIFO, one operation at a time; no entry runs until the previous one
  has finished, failed, or been skipped. Each service call is awaited
  (`blocking=True`) before the next entry starts, with the configured
  delay between entries (not after the last one).
- **Z-Wave entities** (platform `zwave_js`) get a refresh entry
  inserted immediately before their action entry. The refresh step
  listens for the node's *value updated* event, calls
  `zwave_js.refresh_value`, then checks up to the configured **Z-Wave refresh attempts**
  (10–50, default 25) times, with the
  device's **Z-Wave refresh poll delay** (default 200 ms) between
  checks, for the device to answer: a *value updated* event for
  the entity's primary value (fires even when the value is
  unchanged — entity timestamps do not move in that case; other
  node updates such as power reports do not count), or an entity
  timestamp change. If the device never answers, the refresh step
  fails (shown in History) and that entity is blocked: its action
  entry and every later entry for the same entity are skipped (also
  shown in History) until the queue is completely drained, at which
  point the block clears. Other entities are unaffected.
- Switches ignore brightness entirely; only the on/off toggle counts.
- If an entity is already at the desired state (on/off, plus
  brightness for a dimmable light being turned on, ±1 percentage
  point), the command is not sent and the entry is skipped, with
  History noting it was already at that state.
- After a command is sent, the entity is watched (checked every
  100 ms) until it reaches the desired state, for up to the **State
  confirmation timeout**. Reaching it records the time in History.
  Timing out recreates the action entry with its retry count
  incremented, ahead of the first pending entry for the same
  entity (otherwise at the end of the queue), so a retry never
  runs after a later command for that entity (no new Z-Wave refresh entry —
  it already passed), and that attempt's History outcome is
  **retry**; once the **Number of retries** is used up, the entry
  is marked failed, with the desired state, the timeout, and the
  last seen state. The queue view's **Retry** column starts at 0
  for the initial attempt. A service call that raises or does not
  return within the confirmation timeout plus 10 seconds (minimum
  15) retries the same way. Clearing the queue while an entry runs
  suppresses its retry.
- An entry is removed from the queue after it executes.
- If an entry fails (for example the entity no longer exists), the
  failure is recorded in History and the sensor's `last_error`
  attribute, the entry is dropped, and processing continues — one bad
  entity cannot wedge the queue. History (last 100 outcomes) persists
  across restarts.
- Pending entries are persisted (unless turned off in Configure) and
  resume after a Home Assistant restart, once HA has fully started.
  Execution is at-least-once: an operation is saved the moment it
  starts and again on shutdown, so one interrupted mid-flight by
  a full restart or a reload runs again.
- Only the `light` and `switch` domains are accepted; anything else is
  rejected at enqueue time.

Further processing rules are planned; the queue logic lives in
`custom_components/light_and_switch_queue/queue_core.py`, deliberately
free of Home Assistant imports so it can be unit tested on its own:

```bash
python3 -m unittest discover -s tests -v
```

## Licence

MIT — see [LICENSE](LICENSE).
