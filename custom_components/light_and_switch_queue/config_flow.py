"""Config flow for Light and Switch Queue."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_DELAY_MS,
    CONF_DELAY_SECONDS,
    CONF_PERSIST_QUEUE,
    CONF_SHOW_SIDEBAR,
    DEFAULT_DELAY_MS,
    DEFAULT_PERSIST_QUEUE,
    DEFAULT_SHOW_SIDEBAR,
    DOMAIN,
)


def _delay_default_ms(defaults: dict[str, Any]) -> float:
    """Current delay in ms, migrating a pre-v0.3.5 seconds value."""
    try:
        if CONF_DELAY_MS in defaults:
            return float(defaults[CONF_DELAY_MS])
        if CONF_DELAY_SECONDS in defaults:
            return float(defaults[CONF_DELAY_SECONDS]) * 1000
    except (TypeError, ValueError):
        pass
    return float(DEFAULT_DELAY_MS)


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_DELAY_MS,
                default=_delay_default_ms(defaults),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0,
                    max=60000,
                    step=50,
                    mode=selector.NumberSelectorMode.BOX,
                    unit_of_measurement="ms",
                )
            ),
            vol.Required(
                CONF_PERSIST_QUEUE,
                default=defaults.get(CONF_PERSIST_QUEUE, DEFAULT_PERSIST_QUEUE),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_SHOW_SIDEBAR,
                default=defaults.get(CONF_SHOW_SIDEBAR, DEFAULT_SHOW_SIDEBAR),
            ): selector.BooleanSelector(),
        }
    )


class LightSwitchQueueConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up Light and Switch Queue (a single queue)."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            return self.async_create_entry(
                title="Light and Switch Queue", data=user_input
            )
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LightSwitchQueueOptionsFlow(config_entry)


class LightSwitchQueueOptionsFlow(OptionsFlow):
    """Change the inter-command delay and queue persistence."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        defaults = {**self._config_entry.data, **self._config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(defaults))
