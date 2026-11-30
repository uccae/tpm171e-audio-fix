"""Control automatic restoration."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .const import AUTO
from .entity import FixEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([AutoRestore(entry.runtime_data, "auto_restore")])


class AutoRestore(FixEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self):
        return self.controller.auto

    async def async_turn_on(self, **kwargs):
        self.controller.update_options(**{AUTO: True})
        self.controller.schedule()

    async def async_turn_off(self, **kwargs):
        self.controller.update_options(**{AUTO: False})
