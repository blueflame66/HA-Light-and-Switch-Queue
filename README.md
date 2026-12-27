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
   **Light and Switch Queue**. Set the delay between operations
   (default 0.5 s) and whether pending operations survive a restart
   (default: yes). Both can be changed later under Configure.

## Queueing operations

Call the **`light_and_switch_queue.enqueue`** service (Developer tools
→ Actions, or from an automation/script):

| Field | Meaning |
|---|---|
| Lights and switches | One or more `light` / `switch` entities. Each entity may be named only once in a single call; repeats are dropped. Entries run in the order listed. |
| Turn on | Toggle: on = turn on, off = turn off. Applies to every entity in the call. |
| Brightness | Optional slider/input, 1–100%. Applied only to dimmable lights being turned on; ignored for switches, non-dimmable lights, and turn-off entries. Leave empty to keep the previous brightness. |

The toggle and brightness apply to the whole call, so use one call per
entity (or per group sharing the same settings) when entities need
different treatment. The same entity can be queued again by a later
call — for example turn on now, turn off later in the same queue.

```yaml
action: light_and_switch_queue.enqueue
data:
  entity_id:
    - light.kitchen
    - light.hallway
  turn_on: true
  brightness_pct: 60
```

```yaml
action: light_and_switch_queue.enqueue
data:
  entity_id: switch.water_pump
  turn_on: false
```

The service returns response data (when requested) listing the entries
queued and the resulting queue.

## Seeing and clearing the queue

The integration creates one device, **Light and Switch Queue**, with:

- **Pending operations** sensor — state is the number of operations
  still to run (including the one executing now). Attributes list the
  pending `queue` in execution order, the `active` entry, and the
  `last_completed` / `last_error` entries. It updates on every queue
  change.
- **Clear queue** button — removes every pending entry. An entry
  already executing is allowed to finish.
- **Refresh queue** button — forces the sensor to re-publish the
  current queue.

Matching services: `light_and_switch_queue.clear_queue`,
`light_and_switch_queue.get_queue` (returns the queue as response
data), and `light_and_switch_queue.refresh_queue`.

## Processing rules (v0.1.0)

- FIFO, one operation at a time; each service call is awaited
  (`blocking=True`) before the next entry starts, with the configured
  delay between entries (not after the last one).
- An entry is removed from the queue after it executes.
- If an entry fails (for example the entity no longer exists), the
  failure is recorded in the sensor's `last_error` attribute, the entry
  is dropped, and processing continues — one bad entity cannot wedge
  the queue.
- Pending entries are persisted (unless turned off in Configure) and
  resume after a Home Assistant restart. Execution is at-least-once:
  an operation interrupted mid-flight by a restart runs again.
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
