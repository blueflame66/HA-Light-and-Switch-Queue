"""Stubbed-HA end-to-end run (not part of the unit suite).

Run: python3 tests/stub_end_to_end.py
"""
import asyncio, datetime, enum, pathlib, sys, types
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "custom_components"))

def mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items(): setattr(m, k, v)
    sys.modules[name] = m
    return m

class Dummy:
    def __init__(self, *a, **k): pass
    def __init_subclass__(cls, **k): pass

mod("voluptuous", Schema=Dummy, Required=lambda *a, **k: a[0], Optional=lambda *a, **k: a[0],
    All=lambda *a, **k: a, Coerce=lambda *a, **k: a, Range=Dummy)

class Platform(enum.Enum): SENSOR="sensor"; BUTTON="button"; SWITCH="switch"; NUMBER="number"; SELECT="select"
class SupportsResponse(enum.Enum): OPTIONAL="optional"; ONLY="only"; NONE="none"
class SensorStateClass(enum.Enum): MEASUREMENT="measurement"
class EntityCategory(enum.Enum): CONFIG="config"
class UnitOfTime(enum.Enum): MILLISECONDS="ms"
def callback(fn): return fn

mod("homeassistant")
mod("homeassistant.config_entries", ConfigEntry=Dummy, ConfigFlow=Dummy, OptionsFlow=Dummy)
mod("homeassistant.const", Platform=Platform, EntityCategory=EntityCategory, UnitOfTime=UnitOfTime,
    EVENT_HOMEASSISTANT_STARTED="homeassistant_started",
    EVENT_HOMEASSISTANT_STOP="homeassistant_stop")
mod("homeassistant.core", HomeAssistant=Dummy, ServiceCall=Dummy, SupportsResponse=SupportsResponse, callback=callback)
mod("homeassistant.exceptions", HomeAssistantError=type("HomeAssistantError", (Exception,), {}))
mod("homeassistant.helpers")
mod("homeassistant.helpers.config_validation", entity_ids=lambda v: v, entity_id=lambda v: v,
    boolean=bool, ensure_list=lambda v: v if isinstance(v, list) else [v])
class Store:
    def __init__(self, *a): self.data=None
    async def async_load(self): return self.data
    async def async_save(self, data): self.data=data
    def async_delay_save(self, fn, delay): self.data=fn()
mod("homeassistant.helpers.storage", Store=Store)
class FakeRegistryEntry:
    def __init__(self, platform):
        self.platform = platform
        self.unique_id = "123456-37-0-currentValue" 
class FakeRegistry:
    def async_get(self, entity_id):
        return FakeRegistryEntry("zwave_js" if entity_id == "switch.garage" else "demo")
mod("homeassistant.helpers.entity_registry", async_get=lambda hass: FakeRegistry())
class NumberSelectorMode(enum.Enum): BOX="box"; SLIDER="slider"
mod("homeassistant.helpers.selector", NumberSelector=Dummy, NumberSelectorConfig=Dummy,
    NumberSelectorMode=NumberSelectorMode, BooleanSelector=Dummy, EntitySelector=Dummy, EntitySelectorConfig=Dummy)
mod("homeassistant.helpers.device_registry", DeviceInfo=lambda **k: k)
class Entity:
    def async_on_remove(self, fn): pass
    def async_write_ha_state(self): pass
mod("homeassistant.helpers.entity", Entity=Entity)
mod("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
mod("homeassistant.components")
mod("homeassistant.components.sensor", SensorEntity=Entity, SensorStateClass=SensorStateClass)
mod("homeassistant.components.button", ButtonEntity=Entity)
mod("homeassistant.components.switch", SwitchEntity=Entity)
class NumberMode(enum.Enum): BOX="box"; SLIDER="slider"
mod("homeassistant.components.number", NumberEntity=Entity, NumberMode=NumberMode)
mod("homeassistant.components.select", SelectEntity=Entity)
registered = {}
class FakeHttp:
    async def async_register_static_paths(self, paths): registered["static"] = paths
async def fake_register_panel(hass, **kw): registered["panel"] = kw
mod("homeassistant.components.frontend", async_remove_panel=lambda hass, path: registered.setdefault("removed", path),
    add_extra_js_url=lambda hass, url: registered.setdefault("extra_js", url))
mod("homeassistant.components.panel_custom", async_register_panel=fake_register_panel)
mod("homeassistant.components.http", StaticPathConfig=lambda url, path, cache: (url, path, cache))
class FakeValue:
    def __init__(self, command_class=37, endpoint=0, property_="currentValue"):
        self.command_class = command_class
        self.endpoint = endpoint
        self.property_ = property_
        self.property_key = None
class FakeNode:
    def __init__(self): self.listeners = []
    def on(self, event, cb):
        self.listeners.append(cb)
        return lambda: self.listeners.remove(cb)
    def fire(self, value=None):
        for cb in list(self.listeners): cb({"value": value or FakeValue()})
FAKE_NODE = FakeNode()
mod("homeassistant.components.zwave_js")
mod("homeassistant.components.zwave_js.helpers",
    async_get_node_from_entity_id=lambda hass, eid: FAKE_NODE,
    get_value_id_from_unique_id=lambda uid: uid.split("-", 1)[1] if "-" in uid else None)

import light_and_switch_queue as pkg
from light_and_switch_queue import button, config_flow, number, sensor, switch
from light_and_switch_queue.manager import LightSwitchQueueManager

class FakeState:
    def __init__(self, attrs, state="off"):
        self.attributes = attrs
        self.state = state
        self.last_updated = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        self.last_reported = self.last_updated
class FakeStates:
    def __init__(self): self._s = {
        "light.kitchen": FakeState({"supported_color_modes": ["brightness"]}),
        "switch.pump": FakeState({}),
        "light.porch": FakeState({"supported_color_modes": ["onoff"]}),
        "switch.garage": FakeState({}, state="on")}
    def get(self, eid): return self._s.get(eid)
class FakeServices:
    def __init__(self, hass):
        self.calls = []; self.hass = hass
        self.refresh_works = True; self.apply_state = True; self.fail_next = False
    def async_services(self):
        return {"notify": {"pushover": {}, "mobile_app_phone": {},
                           "send_message": {}, "notify": {}}}
    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, dict(data), blocking))
        if self.fail_next and service in ("turn_on", "turn_off"):
            self.fail_next = False
            raise RuntimeError("device unreachable")
        if domain == "zwave_js" and service == "refresh_value" and self.refresh_works:
            FAKE_NODE.fire()
        if service in ("turn_on", "turn_off") and self.apply_state:
            st = self.hass.states.get(data["entity_id"])
            if st is not None:
                st.state = "on" if service == "turn_on" else "off"
                if "brightness_pct" in data:
                    st.attributes["brightness"] = round(data["brightness_pct"] * 255 / 100)
class FakeBus:
    def __init__(self): self.listeners = {}
    def async_listen_once(self, event, cb):
        self.listeners[event] = cb
        return lambda: self.listeners.pop(event, None)
class FakeHass:
    def __init__(self):
        self.states = FakeStates(); self.services = FakeServices(self)
        self.data = {}; self.http = FakeHttp()
        self.is_running = True; self.bus = FakeBus()
    def async_create_task(self, coro, name=None): return asyncio.create_task(coro)
class FakeEntry:
    entry_id = "test123"; data = {"delay_seconds": 0, "persist_queue": True}; options = {}

async def main():
    hass, entry = FakeHass(), FakeEntry()
    mgr = LightSwitchQueueManager(hass, entry)
    await mgr.async_setup()

    result = await mgr.async_enqueue(
        ["light.kitchen", "switch.pump", "light.kitchen", "light.porch"],
        turn_on=True, brightness_pct=60)
    assert [q["entity_id"] for q in result["queued"]] == ["light.kitchen", "switch.pump", "light.porch"]
    assert result["queued"][1]["brightness_pct"] is None  # switch ignores brightness
    assert result["queued"][0]["retry"] == 0
    await mgr._worker
    assert hass.services.calls == [
        ("light", "turn_on", {"entity_id": "light.kitchen", "brightness_pct": 60}, True),
        ("switch", "turn_on", {"entity_id": "switch.pump"}, True),
        ("light", "turn_on", {"entity_id": "light.porch"}, True)], hass.services.calls

    # test-mode pause holds per-entry queue
    sw = switch.PauseProcessingSwitch(mgr, entry)
    await sw.async_turn_on()
    r = await mgr.async_enqueue(entries=[
        {"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 30},
        {"entity_id": "switch.pump", "turn_on": False},
        {"entity_id": "light.kitchen", "turn_on": False}])
    assert r["skipped_duplicates"] == ["light.kitchen"] and r["paused"] is True
    await asyncio.sleep(0.05)
    assert len(hass.services.calls) == 3
    await sw.async_turn_off()
    await mgr._worker

    await pkg._async_register_panel(hass)
    assert registered["panel"]["sidebar_title"] == "Light Queue"

    # Z-Wave refresh success via value-updated event
    r = await mgr.async_enqueue(entries=[{"entity_id": "switch.garage", "turn_on": False}])
    assert [(q["kind"], q["action"]) for q in r["queued"]] == [("refresh", "refresh"), ("action", "turn_off")]
    await mgr._worker
    assert "device answered" in mgr.core.history[-2]["detail"]
    assert FAKE_NODE.listeners == []

    # Z-Wave refresh failure blocks downstream same-entity
    hass.services.refresh_works = False
    poll = number.RefreshPollDelayNumber(mgr, entry)
    assert poll.native_value == 200
    await poll.async_set_native_value(10)
    await mgr.async_enqueue(entries=[{"entity_id": "switch.garage", "turn_on": True}])
    await mgr.async_enqueue(entries=[{"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 80}])
    await mgr._worker
    outcomes = [(h["entity_id"], h["kind"], h["outcome"]) for h in mgr.core.history[-3:]]
    assert outcomes == [
        ("switch.garage", "refresh", "failed"),
        ("switch.garage", "action", "skipped"),
        ("light.kitchen", "action", "completed")], outcomes
    assert mgr.core.blocked_entities == set()

    # already at desired state -> skipped, no service call
    calls_before = len(hass.services.calls)
    await mgr.async_enqueue(entries=[{"entity_id": "light.kitchen", "turn_on": True, "brightness_pct": 80}])
    await mgr._worker
    assert len(hass.services.calls) == calls_before
    assert mgr.core.history[-1]["outcome"] == "skipped"
    assert "already at the desired state" in mgr.core.history[-1]["reason"]

    # confirmation timeout -> retry outcome, requeued at end, then failed
    confirm = number.ConfirmTimeoutNumber(mgr, entry)
    assert confirm.native_value == 5000
    await confirm.async_set_native_value(300)
    retries = number.MaxRetriesNumber(mgr, entry)
    assert retries.native_value == 3
    hass.services.apply_state = False
    await mgr.async_enqueue(entries=[{"entity_id": "light.porch", "turn_on": False}])
    await mgr._worker
    hass.services.apply_state = True
    porch = [h for h in mgr.core.history if h["entity_id"] == "light.porch"][-4:]
    assert [(h["retry"], h["outcome"]) for h in porch] == [
        (0, "retry"), (1, "retry"), (2, "retry"), (3, "failed")], porch
    assert "did not reach the desired state (off) within 300 ms" in porch[-1]["error"]
    assert "requeued as retry 1 of 3" in porch[0]["error"]

    # value matching: power-meter report does not count, primary does
    assert not LightSwitchQueueManager._value_matches(
        {"value": FakeValue(command_class=50, property_="value")},
        "37-0-currentValue")
    assert LightSwitchQueueManager._value_matches(
        {"value": FakeValue()}, "37-0-currentValue")

    # clear history
    assert mgr.core.history
    r = await mgr.async_clear_history()
    assert r["cleared_history"] > 0 and mgr.core.history == []

    # failed service call retries, then completes
    hass.services.fail_next = True
    await mgr.async_enqueue(entries=[{"entity_id": "light.porch", "turn_on": False}])
    await mgr._worker
    outcomes = [h["outcome"] for h in mgr.core.history]
    assert outcomes == ["retry", "completed"], outcomes
    assert "device unreachable" in mgr.core.history[0]["error"]

    # card JS registers without the panel
    await pkg._async_register_card_js(hass)
    assert registered["extra_js"] == pkg.PANEL_MODULE_URL_VERSIONED

    # delay: device number now; old config option migrates at setup
    assert mgr.delay_ms == 0  # FakeEntry delay_seconds: 0 migrated
    hass_d, entry_d = FakeHass(), FakeEntry()
    entry_d.data = {"delay_ms": 250, "persist_queue": True}
    mgr_d = LightSwitchQueueManager(hass_d, entry_d)
    await mgr_d.async_setup()
    assert mgr_d.delay_ms == 250 and mgr_d.delay_seconds == 0.25
    await mgr_d.async_set_delay_ms(750)
    assert mgr_d.core.delay_ms == 750

    # notification platform: options, failed outcome sends title/detail
    assert mgr.notify_service_options() == [
        "None", "mobile_app_phone", "pushover"]
    await mgr.async_set_notify_service("pushover")
    hass.states._s["light.kitchen"].attributes["friendly_name"] = "Kitchen"
    hass.services.fail_next = True
    hass.services.apply_state = False
    mgr.core.set_max_retries(3)
    before = len(hass.services.calls)
    await mgr.async_enqueue(entries=[
        {"entity_id": "light.kitchen", "turn_on": True}])
    await asyncio.sleep(0.05)
    # first attempt fails -> retry outcome, no notification yet;
    # exhaust retries by failing confirmation repeatedly is slow,
    # so drive the failed path directly:
    mgr._on_entry_failed({
        "entity_id": "light.kitchen", "outcome": "failed",
        "error": "Kitchen did not reach the desired state (on)"})
    await asyncio.sleep(0.01)
    notify_calls = [c for c in hass.services.calls[before:]
                    if c[0] == "notify"]
    assert notify_calls == [("notify", "pushover",
        {"title": "Kitchen",
         "message": "Kitchen did not reach the desired state (on)"},
        True)], notify_calls
    await mgr.async_set_notify_service("None")
    assert mgr.core.notify_service is None
    hass.services.apply_state = True

    # bypass: no refresh entry for a Z-Wave entity while bypassed
    await mgr.async_set_bypass_zwave_refresh(True)
    result = await mgr.async_enqueue(entries=[
        {"entity_id": "switch.garage", "turn_on": True}])
    assert [e["kind"] for e in result["queued"]] == ["action"], result
    await mgr.async_set_bypass_zwave_refresh(False)
    await mgr.async_set_refresh_attempts(10)
    assert mgr.core.refresh_attempts == 10

    # full HA restart: in-progress command is saved on stop, and
    # was already saved the moment it started
    hass3, entry3 = FakeHass(), FakeEntry()
    mgr3 = LightSwitchQueueManager(hass3, entry3)
    await mgr3.async_setup()
    mgr3.core.paused = True  # keep the worker out of this test
    mgr3.core.enqueue(["light.kitchen", "light.porch"])
    active = mgr3.core._pending.pop(0)
    mgr3.core.active = active
    mgr3._notify()  # entry started -> immediate save
    await asyncio.sleep(0.01)
    saved = [e["entity_id"] for e in mgr3._store.data["entries"]]
    assert saved == ["light.kitchen", "light.porch"], saved
    mgr3._store.data = None
    hass3.bus.listeners["homeassistant_stop"](None)
    await asyncio.sleep(0.01)
    saved = [e["entity_id"] for e in mgr3._store.data["entries"]]
    assert saved == ["light.kitchen", "light.porch"], saved

    # startup gate: nothing runs until HA started
    hass2, entry2 = FakeHass(), FakeEntry()
    hass2.is_running = False
    mgr2 = LightSwitchQueueManager(hass2, entry2)
    await mgr2.async_setup()
    await mgr2.async_enqueue(entries=[{"entity_id": "light.kitchen", "turn_on": True}])
    await asyncio.sleep(0.05)
    assert hass2.services.calls == []
    hass2.bus.listeners["homeassistant_started"](None)
    await mgr2._worker
    assert len(hass2.services.calls) == 1
    await mgr2.async_unload()

    await mgr.async_unload()
    print("stub end-to-end OK; service calls:", len(hass.services.calls))

if __name__ == "__main__":
    asyncio.run(main())
