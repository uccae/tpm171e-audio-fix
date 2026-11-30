"""TPM171E Audio Fix for Home Assistant."""

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.storage import Store

from .connection import connection_for
from .const import DOMAIN
from .controller import Controller

PLATFORMS = (Platform.SENSOR, Platform.SWITCH, Platform.NUMBER, Platform.BUTTON)


async def async_setup_entry(hass, entry):
    try:
        server = connection_for(hass, entry.data)
    except ValueError as err:
        raise ConfigEntryError(str(err)) from None
    controller = Controller(hass, entry, server)
    entry.runtime_data = controller
    await controller.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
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
