"""TPM171E Audio Fix for Home Assistant."""

from pathlib import Path

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from .adb_direct import AdbDirect
from .connection import connection_for
from .const import ADB_ENTITY, DIRECT, DOMAIN, MODE, SHARED, STANDALONE, TV_HOST, TV_PORT
from .controller import Controller
from .identity import async_identity, journal_path

PLATFORMS = (Platform.SENSOR, Platform.SWITCH, Platform.NUMBER, Platform.BUTTON)


async def async_migrate_entry(hass, entry):
    if entry.version == 1:
        mode = SHARED if entry.data.get(ADB_ENTITY) else STANDALONE
        hass.config_entries.async_update_entry(
            entry, version=2, data={**entry.data, MODE: mode}
        )
    return entry.version == 2


async def async_setup_entry(hass, entry):
    direct = entry.data.get(MODE) == DIRECT
    try:
        if direct:
            key = await async_identity(hass)
            server = AdbDirect(entry.data[TV_HOST], entry.data[TV_PORT], key)
        else:
            server = connection_for(hass, entry.data)
        controller = Controller(hass, entry, server)
        if direct:
            server.set_authorization_callback(controller.authorizing)
        entry.runtime_data = controller
        await controller.async_load()
    except (OSError, ValueError, WriteError) as err:
        message = (
            "Could not load the ADB identity or CLI recovery journal"
            if direct else str(err)
        )
        raise ConfigEntryError(message) from None
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await controller.async_stop()
        raise
    entry.async_on_unload(entry.add_update_listener(controller.async_options_updated))
    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, controller.async_shutdown)
    )
    controller.start()
    return True


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass, entry):
    await Store(hass, 1, f"{DOMAIN}_{entry.entry_id}").async_remove()
    path = Path(journal_path(hass, entry.entry_id))
    await hass.async_add_executor_job(lambda: path.unlink(missing_ok=True))
