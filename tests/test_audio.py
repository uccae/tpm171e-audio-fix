"""Exercise the original safeguard sequence against simulated firmware."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from custom_components.tpm171e_audio_fix.adb import AdbError, ShellResult
from custom_components.tpm171e_audio_fix.audio import (
    COMPATIBILITY,
    PRINTK_WARNING,
    Action,
    Ambiguous,
    AudioFix,
    Inactive,
    RecoveryRequired,
    Unsupported,
)


class Firmware:
    def __init__(self, value=0x100, *, sample_fault=None, selector=0):
        self.value = value
        self.selector = selector
        self.sample_fault = sample_fault
        self.commands = []
        self.width = 0
        self.queries = 0
        self.queue = asyncio.Queue()
        self.entered = asyncio.Event()
        self.restore_started = asyncio.Event()
        self.release_restore = asyncio.Event()
        self.release_restore.set()
        self.writes = []
        self.unsupported = False
        self.block_entry = False
        self.deny_restore = False
        self.warning = ""
        self.exit_code = 0

    async def bind(self):
        return self

    async def readline(self):
        return await self.queue.get()

    def push(self, line):
        self.queue.put_nowait(line)

    @asynccontextmanager
    async def logcat(self):
        self.push("MTK_KL : (0x028a) | 00000000 DTV>")
        self.push("MTK_KL : current u4Sel: 0")
        self.push("MTK_KL : CLI Command Return Value (-1)")
        yield self

    async def shell(self, command):
        self.commands.append(command)
        if command.startswith("getprop "):
            value = COMPATIBILITY[command.split()[-1]]
            return ShellResult("incompatible" if self.unsupported else value, "", 0)
        if command.startswith("log "):
            self.push(f"PhilipsArcFix : {command.split()[-1]}")
        elif command == "cli_shell b.scm 0":
            self.entered.set()
            if self.block_entry:
                await asyncio.Future()
            self.push("MTK_KL : DTV>Set system cli mode : 0")
            return ShellResult("", self.warning, self.exit_code)
        elif command == "cli_shell b.scm 2":
            self.restore_started.set()
            await self.release_restore.wait()
            if self.deny_restore:
                raise AdbError("transport lost")
            self.push("MTK_KL : Set system cli mode: 2")
        elif command.startswith("cli_shell aud.aproc.rr"):
            self.width = int(command.split()[-1])
        elif command == "cli_shell aud.uop.ms12.outsel":
            self.queries += 1
            fault = self.sample_fault
            row = f"{self.value:08x}"
            if fault == "different" and self.queries == 2:
                row = "00000000"
            width = self.width if fault != "wrong_width" else 4
            row += " 00000100" * (width - 1)
            row = f"MTK_KL : (0x028a) | {row} DTV>Usage: outsel [u4Sel]"
            self.push(row)
            if fault == "duplicate":
                self.push(row)
            if fault != "missing_selector":
                self.push(f"MTK_KL : current u4Sel: {self.selector}")
            self.push("MTK_KL : CLI Command Return Value (-1)")
        elif command.startswith("cli_shell aud.aproc.rw"):
            self.writes.append(command)
            if self.sample_fault != "unchanged":
                self.value = int(command.split()[-1], 16)
        else:
            raise AssertionError(f"Unexpected command: {command}")
        return ShellResult("", "", 0)


def allow():
    return True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "value", "result", "wrote"),
    [
        (Action.CHECK, 0x100, 0x100, False),
        (Action.APPLY, 0x100, 0, True),
        (Action.APPLY, 0, 0, False),
        (Action.ROLLBACK, 0, 0x100, True),
        (Action.ROLLBACK, 0x100, 0x100, False),
        (Action.APPLY, 0x101, 0x101, False),
        (Action.ROLLBACK, 0x101, 0x101, False),
    ],
)
async def test_actions(action, value, result, wrote):
    tv = Firmware(value)
    reading = await AudioFix(tv).run(action, may_write=allow)
    assert reading.reading.register == result
    assert reading.wrote is wrote
    assert len(tv.writes) == wrote
    assert tv.queries == (4 if wrote else 2)
    assert tv.commands[-1] == "cli_shell b.scm 2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault", ["wrong_width", "duplicate", "different", "missing_selector"]
)
async def test_ambiguous_never_writes(fault):
    tv = Firmware(sample_fault=fault)
    with pytest.raises(Ambiguous):
        await AudioFix(tv).run(Action.APPLY, may_write=allow)
    assert not tv.writes
    assert tv.commands[-1] == "cli_shell b.scm 2"


@pytest.mark.asyncio
async def test_unverified_write_is_not_retried():
    tv = Firmware(sample_fault="unchanged")
    with pytest.raises(Ambiguous):
        await AudioFix(tv).run(Action.APPLY, may_write=allow)
    assert len(tv.writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("warning", "code", "succeeds"),
    [
        (PRINTK_WARNING, 0, True),
        (PRINTK_WARNING, 1, False),
        (f"{PRINTK_WARNING}\nother stderr", 0, False),
    ],
)
async def test_known_warning(warning, code, succeeds):
    tv = Firmware()
    tv.warning, tv.exit_code = warning, code
    fix = AudioFix(tv)
    if succeeds:
        assert (await fix.run(Action.APPLY, may_write=allow)).wrote
    else:
        with pytest.raises(AdbError):
            await fix.run(Action.APPLY, may_write=allow)
        assert not tv.writes
    assert tv.commands[-1] == "cli_shell b.scm 2"


@pytest.mark.asyncio
async def test_unsupported_firmware_never_opens_supervisor():
    tv = Firmware()
    tv.unsupported = True
    with pytest.raises(Unsupported):
        await AudioFix(tv).run(Action.APPLY, may_write=allow)
    assert all(command.startswith("getprop ") for command in tv.commands)


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", [0, 1])
async def test_write_permission_checked_after_sampling(selector):
    tv = Firmware(selector=selector)
    result = await AudioFix(tv).run(Action.APPLY, may_write=lambda: False)
    assert not result.wrote
    assert not tv.writes


@pytest.mark.asyncio
async def test_nonzero_selector_refuses_write():
    tv = Firmware(selector=1)
    assert not (await AudioFix(tv).run(Action.APPLY, may_write=allow)).wrote
    assert not tv.writes


@pytest.mark.asyncio
async def test_restores_mode_under_repeated_cancellation_and_holds_lock():
    tv = Firmware()
    tv.block_entry = True
    tv.release_restore.clear()
    fix = AudioFix(tv)
    task = asyncio.create_task(fix.run(Action.APPLY, may_write=allow))
    await tv.entered.wait()
    task.cancel()
    await tv.restore_started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert fix.lock.locked()
    assert not task.done()
    tv.release_restore.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not fix.lock.locked()
    assert not fix.recovery_required
    assert not tv.writes


@pytest.mark.asyncio
async def test_unconfirmed_guest_mode_blocks_writes_until_manual_check():
    tv = Firmware()
    fix = AudioFix(tv)
    tv.deny_restore = True
    with pytest.raises(RecoveryRequired):
        await fix.run(Action.APPLY, may_write=allow)
    assert fix.recovery_required
    writes = len(tv.writes)
    tv.deny_restore = False
    with pytest.raises(RecoveryRequired):
        await fix.run(Action.ROLLBACK, may_write=allow)
    assert len(tv.writes) == writes
    assert (await fix.run(Action.CHECK, may_write=allow)).reading.register == 0
    assert not fix.recovery_required


@pytest.mark.asyncio
async def test_tv_sleeps_before_entering_cli():
    tv = Firmware()
    states = iter((True, False))
    with pytest.raises(Inactive):
        await AudioFix(tv).run(
            Action.APPLY, may_write=allow, may_check=lambda: next(states)
        )
    assert not any(command.startswith("cli_shell ") for command in tv.commands)


@pytest.mark.asyncio
async def test_dead_logcat_marker_does_not_prevent_guest_attempt(monkeypatch):
    tv = Firmware()
    shell = tv.shell

    async def drop_marker(command):
        if tv.queries == 2 and command.startswith("log "):
            raise AdbError("Log marker failed")
        return await shell(command)

    monkeypatch.setattr(tv, "shell", drop_marker)
    fix = AudioFix(tv)
    with pytest.raises(RecoveryRequired):
        await fix.run(Action.CHECK, may_write=allow)
    assert tv.commands[-1] == "cli_shell b.scm 2"
    assert not tv.writes and fix.recovery_required
