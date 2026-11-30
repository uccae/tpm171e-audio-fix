"""Configure the periodic check interval."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime

from .const import INTERVAL, MAX_INTERVAL, MIN_INTERVAL
from .entity import FixEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([CheckInterval(entry.runtime_data, "check_interval")])


class CheckInterval(FixEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = MIN_INTERVAL
    _attr_native_max_value = MAX_INTERVAL
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    @property
    def native_value(self):
        return self.controller.interval

    async def async_set_native_value(self, value):
        self.controller.update_options(**{INTERVAL: int(value)})
