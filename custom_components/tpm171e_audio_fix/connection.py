"""Resolve the selected Android Debug Bridge connection using config entries."""

from ipaddress import ip_address

from homeassistant.helpers import entity_registry as er

from .adb import AdbServer
from .const import ADB_ENTITY, DIRECT, MODE, SERVER, SERVER_PORT, TV_HOST, TV_PORT


def normalize_host(value: str) -> str:
    value = value.strip().removeprefix("[").removesuffix("]")
    try:
        return str(ip_address(value))
    except ValueError:
        return value.rstrip(".").lower()


def serial_for(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def android_entry(hass, entity_id):
    entity = er.async_get(hass).async_get(entity_id)
    if entity and entity.config_entry_id:
        entry = hass.config_entries.async_get_entry(entity.config_entry_id)
        if entry and entry.domain == "androidtv":
            return entry
    return None


def connection_for(hass, data) -> AdbServer:
    """Use the same ADB server or reject a conflicting direct connection."""
    if data.get(MODE) == DIRECT:
        raise ValueError("Direct ADB must be initialized with its stored identity")
    if source := data.get(ADB_ENTITY):
        entry = android_entry(hass, source)
        if not entry or entry.disabled_by is not None:
            raise ValueError("adb_entry_missing")
        details = entry.data
        if not details.get("adb_server_ip"):
            raise ValueError("direct_adb")
        tv_host = normalize_host(details["host"])
        return AdbServer(
            normalize_host(details["adb_server_ip"]),
            details.get("adb_server_port", 5037),
            serial_for(tv_host, details.get("port", 5555)),
        )

    tv_host = normalize_host(data[TV_HOST])
    tv_port = data[TV_PORT]
    for entry in hass.config_entries.async_entries("androidtv"):
        if (
            entry.disabled_by is None
            and normalize_host(entry.data.get("host", "")) == tv_host
            and entry.data.get("port", 5555) == tv_port
        ):
            raise ValueError("use_shared")
    return AdbServer(
        normalize_host(data[SERVER]), data[SERVER_PORT], serial_for(tv_host, tv_port)
    )
