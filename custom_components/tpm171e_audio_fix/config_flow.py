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
from homeassistant.util.file import WriteError

from .adb import AdbAuthorizationRequired, AdbError, AdbProtocolError
from .adb_direct import AdbDirect
from .audio import Unsupported, verify_device
from .connection import connection_for, normalize_host, serial_for
from .const import (
    ADB_ENTITY,
    AUTO,
    DEFAULT_INTERVAL,
    DIRECT,
    DOMAIN,
    INTERVAL,
    MAX_INTERVAL,
    MIN_INTERVAL,
    MODE,
    POWER_ENTITY,
    SERVER,
    SERVER_PORT,
    SHARED,
    STANDALONE,
    TV_HOST,
    TV_PORT,
)

from .identity import async_identity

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
    VERSION = 2

    _direct_data = None
    _direct_task = None

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(
            step_id="user", menu_options=[DIRECT, SHARED, STANDALONE]
        )

    async def async_step_reconfigure(self, user_input=None):
        return self.async_show_menu(
            step_id="reconfigure", menu_options=[DIRECT, SHARED, STANDALONE]
        )

    def _existing(self):
        if self.source == config_entries.SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    async def _identify(self, serial):
        await self.async_set_unique_id(serial)
        existing = self._existing()
        if existing is None:
            self._abort_if_unique_id_configured()
        elif any(
            entry.entry_id != existing.entry_id and entry.unique_id == serial
            for entry in self._async_current_entries()
        ):
            return "duplicate_target"
        return None

    def _finish(self, data):
        if (existing := self._existing()) is not None:
            return self.async_update_reload_and_abort(
                existing, data=data, unique_id=self.unique_id
            )
        return self.async_create_entry(title="TPM171E Audio Fix", data=data)

    async def async_step_direct(self, user_input=None):
        if user_input is None:
            return self._direct_form({})
        data = {**user_input, MODE: DIRECT}
        try:
            address = ip_address(data[TV_HOST].strip().removeprefix("[").removesuffix("]"))
            if "%" in str(address):
                raise ValueError
        except ValueError:
            return self._direct_form({TV_HOST: "invalid_ip"})
        data[TV_HOST] = str(address)
        if error := await self._identify(serial_for(data[TV_HOST], data[TV_PORT])):
            return self._direct_form({"base": error})
        self._direct_data = data
        return await self.async_step_direct_authorize()

    def _direct_form(self, errors):
        data = self._direct_data or {}
        schema = {
            forms.Required(TV_HOST): str,
            forms.Required(TV_PORT, default=5555): PORT,
        }
        if (existing := self._existing()) is not None:
            schema[forms.Optional(POWER_ENTITY)] = POWER
            data = {**existing.data, **data}
            if TV_HOST not in data and existing.unique_id:
                host, _, port = existing.unique_id.rpartition(":")
                if port.isdecimal():
                    data = {**data, TV_HOST: host.strip("[]"), TV_PORT: int(port)}
        return self.async_show_form(
            step_id="direct",
            data_schema=self.add_suggested_values_to_schema(forms.Schema(schema), data),
            errors=errors,
        )

    async def async_step_direct_authorize(self, user_input=None):
        if self._direct_task is None:
            self._direct_task = self.hass.async_create_task(
                self._probe_direct(), "TPM171E direct ADB authorization", eager_start=False
            )
        if not self._direct_task.done():
            return self.async_show_progress(
                step_id="direct_authorize",
                progress_action="approve_rsa",
                progress_task=self._direct_task,
            )
        return self.async_show_progress_done(next_step_id="direct_result")

    async def async_step_direct_result(self, user_input=None):
        error = self._direct_task.result()
        self._direct_task = None
        if error:
            return self._direct_form({"base": error})
        return self._finish(self._direct_data)

    async def _probe_direct(self):
        data = self._direct_data
        runtime = getattr(self._existing(), "runtime_data", None)
        current = getattr(runtime, "server", None)
        if (
            isinstance(current, AdbDirect)
            and (current.host, current.port) == (data[TV_HOST], data[TV_PORT])
        ):
            async with runtime.fix.lock:
                return await self._verify_direct(current)
        try:
            key = await async_identity(self.hass)
        except (OSError, ValueError, WriteError):
            return "storage_error"
        client = AdbDirect(data[TV_HOST], data[TV_PORT], key)
        try:
            return await self._verify_direct(client)
        finally:
            await client.close()

    async def _verify_direct(self, client):
        try:
            await verify_device(await client.bind())
        except AdbAuthorizationRequired:
            return "authorization_required"
        except AdbProtocolError:
            return "connection_error"
        except Unsupported:
            return "unsupported"
        except (AdbError, TimeoutError):
            return "cannot_connect_direct"
        return None

    async def _validate(self, data, *, standalone):
        if not data.get(POWER_ENTITY):
            data[POWER_ENTITY] = data[ADB_ENTITY]
        try:
            server = connection_for(self.hass, data)
        except ValueError as err:
            return str(err)
        if error := await self._identify(server.serial):
            return error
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
            data = {**user_input, MODE: SHARED}
            if error := await self._validate(data, standalone=False):
                errors["base"] = error
            else:
                return self._finish(data)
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
            data = {**user_input, MODE: STANDALONE}
            for key in (SERVER, TV_HOST):
                try:
                    data[key] = _host(data[key])
                except forms.Invalid:
                    errors[key] = "invalid_host"
            if not errors:
                if error := await self._validate(data, standalone=True):
                    errors["base"] = error
                else:
                    return self._finish(data)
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
