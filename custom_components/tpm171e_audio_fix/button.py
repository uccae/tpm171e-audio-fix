"""Manual controls for the patch."""

from homeassistant.components.button import ButtonEntity

from .audio import Action
from .entity import FixEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([FixButton(entry.runtime_data, action) for action in Action])


class FixButton(FixEntity, ButtonEntity):
    def __init__(self, controller, action):
        super().__init__(controller, action.value)
        self.action = action

    async def async_press(self):
        await self.controller.async_run(self.action)
