"""Guarded translation of the PowerShell APROC transaction."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from uuid import uuid4

from .adb import TIMEOUT, AdbError, BindableAdb, ShellTransport

COMPATIBILITY = {
    "persist.sys.set_type": "50PUS7303/RU",
    "ro.product.model": "TPM171E",
    "ro.board.platform": "mt5891",
    "ro.tpvision.product.swversion": "TPM171E_R.107.001.143.000",
}
PRINTK_WARNING = "sh: can't create /proc/sys/kernel/printk: Permission denied"
ROW = re.compile(
    r"(?<!\w)MTK_KL\s*:.*?\(0x028a\)\s*\|\s*([0-9a-fA-F]{8}(?:[ \t]+[0-9a-fA-F]{8})*)(?=[ \t]*(?:DTV>|$))"
)
TOKEN = re.compile(
    r"\(0x028a\)\s*\||current u4Sel:\s*(\d+)\s*$|CLI Command Return Value \((-?\d+)\)"
)
TAG = re.compile(r"(?<!\w)MTK_KL\s*:")


class Action(StrEnum):
    CHECK = "check"
    APPLY = "apply"
    ROLLBACK = "rollback"


class AudioError(Exception):
    """A safe transaction cannot be completed."""


class Unsupported(AudioError):
    """The device is outside the compatibility list."""


class Ambiguous(AudioError):
    """A logcat response was missing, ambiguous or out of order."""


class Inactive(AudioError):
    """The TV went to sleep before entering the vendor CLI."""


class RecoveryRequired(AudioError):
    """Restoration to guest mode was not confirmed."""


@dataclass(frozen=True)
class Reading:
    register: int
    selector: int

    @property
    def status(self) -> str:
        if self.register not in (0, 0x100):
            return "unknown"
        if self.selector != 0:
            return "other_path"
        return "active" if self.register == 0 else "reset"


@dataclass(frozen=True)
class Result:
    reading: Reading
    wrote: bool = False


async def _shell(server: ShellTransport, command: str) -> str:
    result = await server.shell(command)
    diagnostics = [line.strip() for line in result.stderr.splitlines() if line.strip()]
    if command.startswith("cli_shell "):
        diagnostics = [line for line in diagnostics if line != PRINTK_WARNING]
    if result.exit_code or diagnostics:
        raise AdbError("ADB shell command failed")
    return result.stdout


async def verify_device(server: ShellTransport) -> None:
    for property_name, expected in COMPATIBILITY.items():
        if await _shell(server, f"getprop {property_name}") != expected:
            raise Unsupported("TV model, platform or firmware is outside the allowlist")


async def _match(lines, pattern: re.Pattern):
    try:
        async with asyncio.timeout(TIMEOUT):
            while True:
                if match := pattern.search(await lines.readline()):
                    return match
    except TimeoutError as err:
        raise Ambiguous("Expected logcat response not received") from err


async def _boundary(server, lines) -> None:
    marker = uuid4().hex
    await _shell(server, f"log -t PhilipsArcFix {marker}")
    await _match(lines, re.compile(rf"(?<!\w)PhilipsArcFix\s*:\s*{marker}\s*$"))


async def _mode(lines, mode: int) -> None:
    await _match(
        lines, re.compile(rf"(?<!\w)MTK_KL\s*:.*Set system cli mode\s*:\s*{mode}\s*$")
    )


async def _sample(server, lines, width: int) -> Reading:
    await _boundary(server, lines)
    await _shell(server, f"cli_shell aud.aproc.rr 0x28a {width}")
    await _shell(server, "cli_shell aud.uop.ms12.outsel")
    # The CLI may flush the row and outsel usage on one logcat line.
    try:
        async with asyncio.timeout(TIMEOUT):
            register = selector = None
            while True:
                line = await lines.readline()
                if not TAG.search(line):
                    continue
                for token in TOKEN.finditer(line):
                    if token.group(1) is not None:
                        if register is None or selector is not None:
                            raise Ambiguous("Unexpected outsel response")
                        selector = int(token.group(1))
                    elif token.group(2) is not None:
                        if selector is None or token.group(2) != "-1":
                            raise Ambiguous("Unexpected outsel completion")
                        return Reading(register, selector)
                    else:
                        row = ROW.search(line)
                        if register is not None or row is None:
                            raise Ambiguous("Duplicate or invalid register response")
                        words = row.group(1).split()
                        if len(words) != width:
                            raise Ambiguous("Register response has the wrong width")
                        register = int(words[0], 16)
    except TimeoutError as err:
        raise Ambiguous("Incomplete register and outsel response") from err


async def _read(server, lines) -> Reading:
    first = await _sample(server, lines, 1)
    second = await _sample(server, lines, 3)
    if first != second:
        raise Ambiguous("The two register and outsel samples disagree")
    return first


class AudioFix:
    """Serialize complete CLI transactions for one TV."""

    def __init__(self, server: BindableAdb) -> None:
        self.server = server
        self.lock = asyncio.Lock()
        self.recovery_required = False

    async def _restore(self, server, lines) -> None:
        self.recovery_required = True
        try:
            try:
                async with asyncio.timeout(3):
                    await _boundary(server, lines)
            except (AdbError, AudioError, TimeoutError) as err:
                # Even a dead logcat cannot prevent the guest command attempt.
                await _shell(server, "cli_shell b.scm 2")
                raise RecoveryRequired("Guest CLI mode was not confirmed") from err
            await _shell(server, "cli_shell b.scm 2")
            await _mode(lines, 2)
        except (AdbError, AudioError, TimeoutError) as err:
            raise RecoveryRequired("Guest CLI mode was not confirmed") from err
        self.recovery_required = False

    async def _finish(self, server, lines) -> None:
        task = asyncio.create_task(self._restore(server, lines))
        cancelled = False
        # Keep the transaction lock until the bounded cleanup finishes, even
        # if shutdown or a caller cancels more than once.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            if not task.cancelled():
                task.exception()
            raise asyncio.CancelledError
        task.result()

    async def run(
        self,
        action: Action,
        *,
        may_write: Callable[[], bool],
        may_check: Callable[[], bool] | None = None,
        confirm_awake: Callable[[ShellTransport], Awaitable[bool]] | None = None,
        journal: Callable[[bool], Awaitable[None]] | None = None,
    ) -> Result:
        async with self.lock:
            server = await self.server.bind()
            await verify_device(server)
            if (may_check is not None and not may_check()) or (
                confirm_awake is not None and not await confirm_awake(server)
            ):
                raise Inactive("TV is asleep")
            async with server.logcat() as lines:
                await _boundary(server, lines)
                if self.recovery_required:
                    if action != Action.CHECK:
                        raise RecoveryRequired(
                            "Run a manual Check to recover guest mode"
                        )
                    await self._finish(server, lines)
                    await _boundary(server, lines)
                if may_check is not None and not may_check():
                    raise Inactive("TV is asleep")
                if journal is not None:
                    await journal(True)
                try:
                    await _shell(server, "cli_shell b.scm 0")
                    await _mode(lines, 0)
                    before = await _read(server, lines)
                    if (
                        action == Action.CHECK
                        or before.status not in ("active", "reset")
                        or not may_write()
                    ):
                        return Result(before)
                    target = 0x100 if action == Action.ROLLBACK else 0
                    if before.register == target:
                        return Result(before)
                    if confirm_awake is not None and (
                        not await confirm_awake(server) or not may_write()
                    ):
                        return Result(before)
                    await _shell(server, f"cli_shell aud.aproc.rw 0x28a 0x{target:x}")
                    after = await _read(server, lines)
                    if after != Reading(target, 0):
                        raise Ambiguous("The register write was not verified")
                    return Result(after, wrote=True)
                finally:
                    await self._finish(server, lines)
                    if journal is not None:
                        await journal(False)
