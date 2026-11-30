"""UI configuration for TPM171E Audio Fix."""

import re
from ipaddress import ip_address

try:
    import probatio as forms
except ImportError:  # Home Assistant 2025 releases use Voluptuous forms.
    import voluptuous as forms
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .adb import AdbError
from .audio import Unsupported, verify_device
from .connection import connection_for, normalize_host
from .const import (
    ADB_ENTITY,
    AUTO,
    DEFAULT_INTERVAL,
    DOMAIN,
    INTERVAL,
    MAX_INTERVAL,
    MIN_INTERVAL,
    POWER_ENTITY,
    SERVER,
    SERVER_PORT,
    TV_HOST,
    TV_PORT,
)

POWER = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["media_player", "binary_sensor"])
)
ADB_PLAYER = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="media_player", integration="androidtv")
)


def _host(value):
    host = normalize_host(value)
    try:
        ip_address(host)
        if "%" not in host:
            return host
    except ValueError:
        if re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,252}", host):
            return host
    raise forms.Invalid("Invalid hostname or IP address")


PORT = forms.All(forms.Coerce(int), forms.Range(min=1, max=65535))
INTERVAL_VALUE = forms.All(
    forms.Coerce(int), forms.Range(min=MIN_INTERVAL, max=MAX_INTERVAL)
)


class AudioFixConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(
            step_id="user", menu_options=["shared", "standalone"]
        )

    async def _validate(self, data, *, standalone):
        if not data.get(POWER_ENTITY):
            data[POWER_ENTITY] = data[ADB_ENTITY]
        try:
            server = connection_for(self.hass, data)
        except ValueError as err:
            return str(err)
        await self.async_set_unique_id(server.serial)
        self._abort_if_unique_id_configured()
        try:
            if standalone and (await server.device_state()) is None:
                await server.connect()
            await verify_device(await server.bind())
        except Unsupported:
            return "unsupported"
        except (AdbError, TimeoutError):
            return "cannot_connect"
        return None

    async def async_step_shared(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = dict(user_input)
            if error := await self._validate(data, standalone=False):
                errors["base"] = error
            else:
                return self.async_create_entry(title="TPM171E Audio Fix", data=data)
        return self.async_show_form(
            step_id="shared",
            data_schema=forms.Schema(
                {
                    forms.Required(ADB_ENTITY): ADB_PLAYER,
                    forms.Optional(POWER_ENTITY): POWER,
                }
            ),
            errors=errors,
        )

    async def async_step_standalone(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = dict(user_input)
            for key in (SERVER, TV_HOST):
                try:
                    data[key] = _host(data[key])
                except forms.Invalid:
                    errors[key] = "invalid_host"
            if not errors:
                if error := await self._validate(data, standalone=True):
                    errors["base"] = error
                else:
                    return self.async_create_entry(title="TPM171E Audio Fix", data=data)
        return self.async_show_form(
            step_id="standalone",
            data_schema=forms.Schema(
                {
                    forms.Required(SERVER): str,
                    forms.Required(SERVER_PORT, default=5037): PORT,
                    forms.Required(TV_HOST): str,
                    forms.Required(TV_PORT, default=5555): PORT,
                    forms.Required(POWER_ENTITY): POWER,
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return AudioFixOptionsFlow()


class AudioFixOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=forms.Schema(
                {
                    forms.Required(AUTO, default=options.get(AUTO, False)): bool,
                    forms.Required(
                        INTERVAL, default=options.get(INTERVAL, DEFAULT_INTERVAL)
                    ): INTERVAL_VALUE,
                }
            ),
        )
