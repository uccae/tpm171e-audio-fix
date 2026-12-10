"""Home Assistant flow, platform and controller smoke tests."""

import asyncio
import json
from types import MappingProxyType
from unittest.mock import AsyncMock

import pytest
from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.data_entry_flow import FlowManagerIndexView

from custom_components.tpm171e_audio_fix import (
    button,
    config_flow,
    controller,
    number,
    sensor,
    switch,
)
from custom_components.tpm171e_audio_fix.audio import Action, Reading, Result
from custom_components.tpm171e_audio_fix.const import (
    AUTO,
    DOMAIN,
    INTERVAL,
    POWER_ENTITY,
    SERVER,
    SERVER_PORT,
    TV_HOST,
    TV_PORT,
)

POWER = "binary_sensor.television_power"
DATA = {
    SERVER: "localhost",
    SERVER_PORT: 5037,
    TV_HOST: "tv",
    TV_PORT: 5555,
    POWER_ENTITY: POWER,
}


def make_entry(domain=DOMAIN, data=None, options=None, *, version=1):
    return ConfigEntry(
        data=data or DATA,
        discovery_keys=MappingProxyType({}),
        domain=domain,
        minor_version=1,
        options=options,
        source="user",
        subentries_data=None,
        title="ARC",
        unique_id="tv:5555",
        version=version,
    )


def make_hass(path):
    hass = HomeAssistant(str(path))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    return hass


@pytest.mark.asyncio
async def test_config_forms_render_and_standalone_verifies(tmp_path, monkeypatch):
    hass = make_hass(tmp_path)
    flow = config_flow.AudioFixConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "test-flow"
    flow.context = {"source": "user"}
    fake = AsyncMock()
    fake.serial = "tv:5555"
    fake.device_state.return_value = "device"
    fake.bind.return_value = fake
    probe = AsyncMock()
    monkeypatch.setattr(config_flow, "connection_for", lambda *args: fake)
    monkeypatch.setattr(config_flow, "verify_device", probe)
    assert (await flow.async_step_user())["type"] == "menu"
    for step in (flow.async_step_shared, flow.async_step_standalone):
        form = await step()
        assert FlowManagerIndexView(hass.config_entries.flow)._prepare_result_json(
            form
        )["data_schema"]
    invalid = await flow.async_step_standalone({**DATA, TV_HOST: "https://tv"})
    assert invalid["errors"] == {TV_HOST: "invalid_host"}
    entry = await flow.async_step_standalone(DATA)
    assert entry["type"] == "create_entry"
    fake.connect.assert_not_awaited()
    probe.assert_awaited_once_with(fake)


@pytest.mark.asyncio
async def test_controller_and_all_platforms(tmp_path, monkeypatch):
    hass = make_hass(tmp_path)
    entry = make_entry()
    server = controller.connection_for(hass, DATA)
    runtime = controller.Controller(hass, entry, server)
    entry.runtime_data = runtime
    runtime._online = True
    entities = []
    for module in (sensor, button, switch, number):
        await module.async_setup_entry(hass, entry, entities.extend)
    assert len(entities) == 9
    assert {entity.translation_key for entity in entities} == {
        "patch_status",
        "register",
        "last_fixed",
        "restorations",
        "check",
        "apply",
        "rollback",
        "check_interval",
        "auto_restore",
    }

    def update(_entry, *, options):
        object.__setattr__(entry, "options", MappingProxyType(options))

    monkeypatch.setattr(hass.config_entries, "async_update_entry", update)
    fake_run = AsyncMock(return_value=Result(Reading(0, 0), wrote=True))
    monkeypatch.setattr(runtime.fix, "run", fake_run)
    with pytest.raises(HomeAssistantError) as error:
        await runtime.async_run(Action.CHECK)
    assert error.value.translation_key == "tv_asleep"
    fake_run.assert_not_awaited()

    hass.states.async_set(POWER, "on")
    runtime.update_options(**{AUTO: True, INTERVAL: 15})
    assert runtime.interval == 15
    await runtime._start_operation(Action.APPLY, automatic=True)
    assert runtime.restorations == 1 and runtime.last_fixed is not None
    restored = controller.Controller(hass, entry, server)
    await restored.async_load()
    assert restored.restorations == 1 and restored.last_fixed == runtime.last_fixed

    fake_run.return_value = Result(Reading(0x100, 0), wrote=True)
    await runtime.async_run(Action.ROLLBACK)
    assert not runtime.auto
    assert entry.options[AUTO] is False
    assert runtime.status == "reset"
    assert runtime.restorations == 1
    await runtime.async_stop()


@pytest.mark.asyncio
async def test_start_power_and_rollback_cancel_autowrite(tmp_path, monkeypatch):
    hass = make_hass(tmp_path)
    entry = make_entry(options={AUTO: True})
    runtime = controller.Controller(hass, entry, controller.connection_for(hass, DATA))
    monkeypatch.setattr(runtime, "_ensure_tracker", lambda: None)
    monkeypatch.setattr(controller, "SETTLE", 0)
    monkeypatch.setattr(controller, "MIN_GAP", 0)
    checked = asyncio.Event()

    async def fake_operation(action, *, automatic):
        checked.set()
        assert action == Action.APPLY and automatic

    monkeypatch.setattr(runtime, "_operate", fake_operation)
    runtime.start()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert not checked.is_set()

    hass.states.async_set(POWER, "on")
    await asyncio.wait_for(checked.wait(), timeout=2)
    hass.states.async_set(POWER, "off")
    await hass.async_block_till_done()
    assert runtime.status == "sleeping"
    await runtime.async_stop()


def test_strings_and_locales_match():
    from pathlib import Path

    component = Path(__file__).parents[1] / "custom_components" / DOMAIN
    en = json.loads((component / "translations/en.json").read_text(encoding="utf-8"))
    ru = json.loads((component / "translations/ru.json").read_text(encoding="utf-8"))
    assert en == json.loads((component / "strings.json").read_text(encoding="utf-8"))

    def keys(data):
        return (
            {key: keys(value) for key, value in data.items()}
            if isinstance(data, dict)
            else None
        )

    assert keys(en) == keys(ru)
    assert set(en["entity"]["sensor"]["patch_status"]["state"]) == set(sensor.STATES)


@pytest.mark.asyncio
async def test_home_assistant_loads_and_unloads_the_config_entry(tmp_path):
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.helpers import entity_registry

    hass = make_hass(tmp_path)
    await async_load_base_functionality(hass)
    entry = make_entry()
    await hass.config_entries.async_add(entry)
    try:
        assert entry.state == ConfigEntryState.LOADED
        assert entry.version == 2 and entry.data["connection_mode"] == "standalone"
        await hass.async_block_till_done()
        registered = entity_registry.async_entries_for_config_entry(
            entity_registry.async_get(hass), entry.entry_id
        )
        assert {item.domain for item in registered} == {
            "sensor",
            "number",
            "switch",
            "button",
        }
        assert len(registered) == 9
        assert not entry.runtime_data.auto
        assert entry.runtime_data.interval == 30
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert FlowManagerIndexView(hass.config_entries.options)._prepare_result_json(
            form
        )["data_schema"]
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {AUTO: True, INTERVAL: 45}
        )
        assert result["type"] == "create_entry"
        assert entry.runtime_data.auto and entry.runtime_data.interval == 45
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_shared_connection_rejects_direct_mode_and_reuses_server(
    tmp_path, monkeypatch
):
    from custom_components.tpm171e_audio_fix import connection
    from custom_components.tpm171e_audio_fix.const import ADB_ENTITY

    hass = make_hass(tmp_path)
    direct = make_entry(domain="androidtv", data={"host": "TV", "port": 5555})
    monkeypatch.setattr(connection, "android_entry", lambda *_: direct)
    shared = {
        ADB_ENTITY: "media_player.television",
        POWER_ENTITY: "media_player.television",
    }
    with pytest.raises(ValueError, match="direct_adb"):
        connection.connection_for(hass, shared)
    server_entry = make_entry(
        domain="androidtv",
        data={
            "host": "TV",
            "port": 5555,
            "adb_server_ip": "adb-host",
            "adb_server_port": 15037,
        },
    )
    monkeypatch.setattr(connection, "android_entry", lambda *_: server_entry)
    shared_server = connection.connection_for(hass, shared)
    assert (shared_server.host, shared_server.port, shared_server.serial) == (
        "adb-host",
        15037,
        "tv:5555",
    )
    monkeypatch.setattr(
        hass.config_entries, "async_entries", lambda _domain: [server_entry]
    )
    with pytest.raises(ValueError, match="use_shared"):
        connection.connection_for(hass, DATA)



@pytest.mark.asyncio
async def test_direct_config_flow_only_needs_ip_port_and_rsa(tmp_path, monkeypatch):
    from custom_components.tpm171e_audio_fix.const import DIRECT, MODE

    hass = make_hass(tmp_path)
    flow = config_flow.AudioFixConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "direct-flow"
    flow.context = {"source": "user"}
    form = await flow.async_step_direct()
    fields = FlowManagerIndexView(hass.config_entries.flow)._prepare_result_json(
        form
    )["data_schema"]
    assert {field["name"] for field in fields} == {TV_HOST, TV_PORT}
    assert (await flow.async_step_direct({TV_HOST: "tv", TV_PORT: 5555}))["errors"] == {
        TV_HOST: "invalid_ip"
    }
    probe = AsyncMock(side_effect=["authorization_required", None])
    monkeypatch.setattr(flow, "_probe_direct", probe)
    data = {TV_HOST: "192.0.2.10", TV_PORT: 5555}
    for expected in ("form", "create_entry"):
        result = await flow.async_step_direct(data)
        assert result["type"] == "progress"
        await result["progress_task"]
        assert (await flow.async_step_direct_authorize())["type"] == "progress_done"
        result = await flow.async_step_direct_result()
        assert result["type"] == expected
        if expected == "form":
            assert result["errors"] == {"base": "authorization_required"}
        else:
            assert result["data"] == {**data, MODE: DIRECT}


@pytest.mark.asyncio
async def test_identity_survives_restart_and_rejects_corruption(tmp_path):
    import stat

    from custom_components.tpm171e_audio_fix.identity import async_identity

    hass = make_hass(tmp_path)
    first, concurrent = await asyncio.gather(async_identity(hass), async_identity(hass))
    assert first is concurrent
    path = tmp_path / ".storage" / f"{DOMAIN}.adbkey"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    restarted = await async_identity(make_hass(tmp_path))
    assert restarted.public_key().public_numbers() == first.public_key().public_numbers()
    path.write_text("invalid identity")
    with pytest.raises(ValueError):
        await async_identity(make_hass(tmp_path))
    assert path.read_text() == "invalid identity"


@pytest.mark.asyncio
async def test_direct_monitor_observes_wake_network_loss_and_new_session(
    tmp_path, monkeypatch
):
    from custom_components.tpm171e_audio_fix.adb import AdbDisconnected, ShellResult
    from custom_components.tpm171e_audio_fix.adb_direct import AdbDirect
    from custom_components.tpm171e_audio_fix.const import DIRECT, MODE

    hass = make_hass(tmp_path)
    entry = make_entry(data={MODE: DIRECT, TV_HOST: "192.0.2.10", TV_PORT: 5555})
    client = AdbDirect("192.0.2.10", 5555, None)
    runtime = controller.Controller(hass, entry, client)
    monkeypatch.setattr(controller, "_DIRECT_POLL", 0)
    monkeypatch.setattr(controller, "_DIRECT_RETRY", (0,))
    states = []
    first, second = AsyncMock(), AsyncMock()
    first.shell.side_effect = [
        ShellResult("mWakefulness=Asleep\nDisplay Power: state=OFF", "", 0),
        ShellResult("mWakefulness=Awake\nDisplay Power: state=ON", "", 0),
    ]

    async def last_probe(_):
        runtime._stopped = True
        return ShellResult("mWakefulness=Awake\nDisplay Power: state=ON", "", 0)

    second.shell.side_effect = last_probe
    client.bind = AsyncMock(side_effect=[first, first, AdbDisconnected(), second])
    monkeypatch.setattr(runtime, "schedule", lambda: states.append(runtime.status))
    await asyncio.wait_for(runtime._track_direct(), 1)
    assert states == ["sleeping", "offline"]
    assert runtime.connection_status == "connected"


@pytest.mark.asyncio
async def test_direct_controller_loads_pending_transaction_journal(tmp_path):
    from custom_components.tpm171e_audio_fix.adb_direct import AdbDirect
    from custom_components.tpm171e_audio_fix.const import DIRECT, MODE
    from custom_components.tpm171e_audio_fix.identity import async_write_journal, journal_path

    hass = make_hass(tmp_path)
    entry = make_entry(data={MODE: DIRECT, TV_HOST: "192.0.2.10", TV_PORT: 5555})
    await async_write_journal(hass, journal_path(hass, entry.entry_id), True)
    client = AdbDirect("192.0.2.10", 5555, None)
    runtime = controller.Controller(hass, entry, client)
    await runtime.async_load()
    assert runtime.fix.recovery_required and runtime._retry_recovery
    assert runtime.status == "recovery_required"



@pytest.mark.asyncio
async def test_direct_entry_reloads_while_tv_is_offline(tmp_path, monkeypatch):
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.tpm171e_audio_fix.adb import AdbDisconnected
    from custom_components.tpm171e_audio_fix.adb_direct import AdbDirect
    from custom_components.tpm171e_audio_fix.const import DIRECT, MODE

    hass = make_hass(tmp_path)
    await async_load_base_functionality(hass)
    bind = AsyncMock(side_effect=AdbDisconnected())
    monkeypatch.setattr(AdbDirect, "bind", bind)
    entry = make_entry(
        data={MODE: DIRECT, TV_HOST: "192.0.2.10", TV_PORT: 5555}, version=2
    )
    await hass.config_entries.async_add(entry)
    try:
        assert entry.state == ConfigEntryState.LOADED
        first = entry.runtime_data
        path = tmp_path / ".storage" / f"{DOMAIN}.adbkey"
        pem = path.read_bytes()
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.runtime_data is not first
        assert first._stopped
        assert path.read_bytes() == pem
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
