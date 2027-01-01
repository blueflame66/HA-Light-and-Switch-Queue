"""Light and Switch Queue: run light/switch operations one at a time.

Operations are added with the ``light_and_switch_queue.enqueue``
service and executed strictly in order, each entry being removed from
the queue once it has run, instead of Home Assistant firing a whole
batch of light/switch calls at once.
"""

from __future__ import annotations

import os

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_SHOW_SIDEBAR,
    DEFAULT_SHOW_SIDEBAR,
    DOMAIN,
    SERVICE_CLEAR_HISTORY,
    SERVICE_CLEAR_QUEUE,
    SERVICE_ENQUEUE,
    SERVICE_GET_QUEUE,
    SERVICE_PAUSE_QUEUE,
    SERVICE_REFRESH_QUEUE,
    SERVICE_RESUME_QUEUE,
)
from .manager import LightSwitchQueueManager

PLATFORMS = [
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.SELECT,
]

PANEL_URL_PATH = "light-and-switch-queue"
PANEL_MODULE_URL = "/light_and_switch_queue/queue-panel.js"
# Cache-bust the panel/card JS on every release: browsers otherwise
# keep serving the previous version's file from cache (the Clear
# history button in v0.3.3 was invisible for exactly this reason).
PANEL_MODULE_URL_VERSIONED = f"{PANEL_MODULE_URL}?v=0.4.0"

_SERVICES = (
    SERVICE_ENQUEUE,
    SERVICE_CLEAR_HISTORY,
    SERVICE_CLEAR_QUEUE,
    SERVICE_GET_QUEUE,
    SERVICE_REFRESH_QUEUE,
    SERVICE_PAUSE_QUEUE,
    SERVICE_RESUME_QUEUE,
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager = LightSwitchQueueManager(hass, entry)
    await manager.async_setup()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = manager
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_register_services(hass)
    # The card JS registers whether or not the sidebar panel is on,
    # so the Lovelace card loads on dashboards without the panel
    # ever having been opened.
    await _async_register_card_js(hass)
    options = {**entry.data, **entry.options}
    if options.get(CONF_SHOW_SIDEBAR, DEFAULT_SHOW_SIDEBAR):
        await _async_register_panel(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager: LightSwitchQueueManager = hass.data[DOMAIN][entry.entry_id]
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        from homeassistant.components import frontend

        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        await manager.async_unload()
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            for service in _SERVICES:
                hass.services.async_remove(DOMAIN, service)
    return unloaded


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _manager(hass: HomeAssistant) -> LightSwitchQueueManager:
    managers = hass.data.get(DOMAIN, {})
    if not managers:
        raise HomeAssistantError("Light and Switch Queue is not set up")
    return next(iter(managers.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_ENQUEUE):
        return

    async def _enqueue(call: ServiceCall) -> dict:
        return await _manager(hass).async_enqueue(
            call.data.get("entity_id"),
            turn_on=call.data.get("turn_on", True),
            brightness_pct=call.data.get("brightness_pct"),
            entries=call.data.get("entries"),
        )

    async def _clear_queue(call: ServiceCall) -> dict:
        return await _manager(hass).async_clear_queue()

    async def _clear_history(call: ServiceCall) -> dict:
        return await _manager(hass).async_clear_history()

    async def _get_queue(call: ServiceCall) -> dict:
        return _manager(hass).get_queue()

    async def _refresh_queue(call: ServiceCall) -> dict:
        return await _manager(hass).async_refresh_queue()

    async def _pause_queue(call: ServiceCall) -> dict:
        return await _manager(hass).async_set_paused(True)

    async def _resume_queue(call: ServiceCall) -> dict:
        return await _manager(hass).async_set_paused(False)

    hass.services.async_register(
        DOMAIN,
        SERVICE_ENQUEUE,
        _enqueue,
        schema=vol.Schema(
            {
                vol.Optional("entity_id"): cv.entity_ids,
                vol.Optional("turn_on", default=True): cv.boolean,
                vol.Optional("brightness_pct"): vol.All(
                    vol.Coerce(float), vol.Range(min=1, max=100)
                ),
                vol.Optional("entries"): vol.All(
                    cv.ensure_list,
                    [
                        vol.Schema(
                            {
                                vol.Required("entity_id"): cv.entity_id,
                                vol.Optional("turn_on", default=True): cv.boolean,
                                vol.Optional("brightness_pct"): vol.All(
                                    vol.Coerce(float), vol.Range(min=1, max=100)
                                ),
                            }
                        )
                    ],
                ),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    for service, handler in (
        (SERVICE_CLEAR_QUEUE, _clear_queue),
        (SERVICE_CLEAR_HISTORY, _clear_history),
        (SERVICE_GET_QUEUE, _get_queue),
        (SERVICE_REFRESH_QUEUE, _refresh_queue),
        (SERVICE_PAUSE_QUEUE, _pause_queue),
        (SERVICE_RESUME_QUEUE, _resume_queue),
    ):
        hass.services.async_register(
            DOMAIN,
            service,
            handler,
            schema=vol.Schema({}),
            supports_response=SupportsResponse.OPTIONAL,
        )


async def _async_register_card_js(hass: HomeAssistant) -> None:
    """Serve queue-panel.js and load it on every frontend page.

    This registers the Lovelace card element independent of the
    sidebar panel, which is optional.
    """
    from homeassistant.components import frontend
    from homeassistant.components.http import StaticPathConfig

    static_key = f"{DOMAIN}_static_registered"
    if not hass.data.get(static_key):
        panel_js = os.path.join(os.path.dirname(__file__), "queue-panel.js")
        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_MODULE_URL, panel_js, False)]
        )
        hass.data[static_key] = True
    frontend.add_extra_js_url(hass, PANEL_MODULE_URL_VERSIONED)


async def _async_register_panel(hass: HomeAssistant) -> None:
    """Sidebar panel for viewing the queue."""
    from homeassistant.components import panel_custom

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name="light-and-switch-queue-panel",
        sidebar_title="Light Queue",
        sidebar_icon="mdi:format-list-numbered",
        module_url=PANEL_MODULE_URL_VERSIONED,
        embed_iframe=False,
        require_admin=True,
    )
