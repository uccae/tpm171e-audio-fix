"""Patch state, live register and restoration statistics."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory

from .entity import FixEntity

STATES = [
    "waiting",
    "active",
    "reset",
    "other_path",
    "unknown",
    "offline",
    "sleeping",
    "unsupported",
    "recovery_required",
    "connection_changed",
    "authorization_required",
    "connection_error",
]


async def async_setup_entry(hass, entry, async_add_entities):
    controller = entry.runtime_data
    entities = [
        PatchStatus(controller, "patch_status"),
        Register(controller, "register"),
        LastFixed(controller, "last_fixed"),
        Restorations(controller, "restorations"),
    ]
    if controller.direct:
        entities.append(ConnectionStatus(controller, "connection_status"))
    async_add_entities(entities)


class PatchStatus(FixEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES

    @property
    def native_value(self):
        return self.controller.status


class Register(FixEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        if reading := self.controller.reading:
            return f"0x{reading.register:08X}"
        return None


class LastFixed(FixEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.controller.last_fixed


class Restorations(FixEntity, SensorEntity):
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.controller.restorations



class ConnectionStatus(FixEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = [
        "waiting",
        "connecting",
        "authorizing",
        "connected",
        "authorization_required",
        "offline",
        "connection_error",
    ]

    @property
    def native_value(self):
        return self.controller.connection_status
