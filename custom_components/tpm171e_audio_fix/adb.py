"""Minimal asyncio client for an existing Android Platform-Tools ADB server."""

import asyncio
import re
import struct
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from typing import Protocol

TIMEOUT = 15
MAX_PACKET = 1024 * 1024
SERIAL = re.compile(r"[A-Za-z0-9_.:\[\]-]+\Z")
PACKET = struct.Struct("<BI")
LOGCAT = "logcat -T 1 -v threadtime -s MTK_KL:V PhilipsArcFix:V"


class AdbError(Exception):
    """The ADB server, transport or shell protocol failed."""


class AdbAuthorizationRequired(AdbError):
    """The TV needs to approve this RSA key."""


class AdbProtocolError(AdbError):
    """The peer does not provide the required ADB protocol."""


class AdbDisconnected(AdbError):
    """A pinned transport is no longer usable."""


@dataclass(frozen=True)
class ShellResult:
    stdout: str
    stderr: str
    exit_code: int


async def _request(reader, writer, service: str) -> None:
    request = service.encode("ascii")
    writer.write(f"{len(request):04x}".encode("ascii") + request)
    await writer.drain()
    response = await reader.readexactly(4)
    if response == b"FAIL":
        # Consume the message, but leave network IDs and server text out of logs.
        await _host_payload(reader)
        raise AdbError("ADB server rejected the request")
    if response != b"OKAY":
        raise AdbError("Invalid ADB server response")


async def _host_payload(reader) -> bytes:
    raw_length = await reader.readexactly(4)
    if not re.fullmatch(rb"[0-9a-fA-F]{4}", raw_length):
        raise AdbError("Invalid ADB payload length")
    return await reader.readexactly(int(raw_length, 16))


async def _packet(reader) -> tuple[int, bytes]:
    stream_id, length = PACKET.unpack(await reader.readexactly(PACKET.size))
    if length > MAX_PACKET:
        raise AdbError("Oversized ADB shell packet")
    return stream_id, await reader.readexactly(length)


async def read_shell_result(reader) -> ShellResult:
    output = {1: bytearray(), 2: bytearray()}
    while True:
        stream_id, data = await _packet(reader)
        if stream_id == 3 and len(data) == 1:
            return ShellResult(
                output[1].decode("utf-8", errors="replace").strip(),
                output[2].decode("utf-8", errors="replace").strip(),
                data[0],
            )
        if stream_id not in output:
            raise AdbError("Invalid ADB shell packet")
        output[stream_id].extend(data)
        if len(output[1]) + len(output[2]) > MAX_PACKET:
            raise AdbError("Oversized ADB shell response")


@dataclass(frozen=True)
class AdbServer:
    host: str
    port: int
    serial: str
    transport_id: int | None = None

    def __post_init__(self) -> None:
        if not SERIAL.fullmatch(self.serial) or len(self.serial) > 255:
            raise ValueError("Invalid ADB serial")

    @asynccontextmanager
    async def _open(self, service: str, *, transport: bool = False):
        writer = None
        try:
            async with asyncio.timeout(TIMEOUT):
                reader, writer = await asyncio.open_connection(self.host, self.port)
                if transport:
                    target = (
                        f"host:transport-id:{self.transport_id}"
                        if self.transport_id is not None
                        else f"host:transport:{self.serial}"
                    )
                    await _request(reader, writer, target)
                await _request(reader, writer, service)
            yield reader
        except (OSError, EOFError, TimeoutError) as err:
            raise AdbError("ADB connection was interrupted or timed out") from err
        finally:
            if writer is not None:
                writer.close()
                with suppress(OSError, TimeoutError):
                    async with asyncio.timeout(2):
                        await writer.wait_closed()

    @staticmethod
    def _devices(payload: bytes) -> dict[str, str]:
        rows = (
            line.split()
            for line in payload.decode("utf-8", errors="replace").splitlines()
        )
        return {row[0]: row[1] for row in rows if len(row) >= 2}

    async def device_state(self) -> str | None:
        async with asyncio.timeout(TIMEOUT), self._open("host:devices") as reader:
            return self._devices(await _host_payload(reader)).get(self.serial)

    async def bind(self):
        """Pin commands to one connection; never write across a reconnect."""
        async with asyncio.timeout(TIMEOUT), self._open("host:devices-l") as reader:
            for line in (
                (await _host_payload(reader))
                .decode("utf-8", errors="replace")
                .splitlines()
            ):
                row = line.split()
                if row[:2] == [self.serial, "device"]:
                    for field in row[2:]:
                        if field.startswith("transport_id:") and field[13:].isdecimal():
                            return replace(self, transport_id=int(field[13:]))
        raise AdbError("No authorized ADB transport ID for this TV")

    async def connect(self) -> None:
        """Request attachment only in standalone server mode."""
        async with (
            asyncio.timeout(TIMEOUT),
            self._open(f"host:connect:{self.serial}") as reader,
        ):
            response = await _host_payload(reader)
            if not response.startswith((b"connected to ", b"already connected to ")):
                raise AdbError("ADB server could not attach the TV")

    async def track(self) -> AsyncIterator[bool]:
        async with self._open("host:track-devices") as reader:
            while True:
                yield (
                    self._devices(await _host_payload(reader)).get(self.serial)
                    == "device"
                )

    async def shell(self, command: str) -> ShellResult:
        """Execute a fixed command with independent stderr and exit status."""
        async with (
            asyncio.timeout(TIMEOUT),
            self._open(f"shell,v2,raw:{command}", transport=True) as reader,
        ):
            return await read_shell_result(reader)

    @asynccontextmanager
    async def logcat(self):
        async with self._open(f"shell,v2,raw:{LOGCAT}", transport=True) as reader:
            yield LogLines(reader)


class ShellTransport(Protocol):
    async def shell(self, command: str) -> ShellResult: ...

    def logcat(self): ...


class BindableAdb(Protocol):
    async def bind(self) -> ShellTransport: ...


class LogLines:
    def __init__(self, reader):
        self._reader = reader
        self._buffer = bytearray()

    async def readline(self) -> str:
        while (end := self._buffer.find(b"\n")) < 0:
            try:
                stream_id, data = await _packet(self._reader)
            except EOFError as err:
                raise AdbError("Logcat closed unexpectedly") from err
            if stream_id == 2 and not data.strip():
                continue
            if stream_id != 1:
                raise AdbError("Logcat closed or reported an error")
            self._buffer.extend(data)
            if len(self._buffer) > MAX_PACKET:
                raise AdbError("Oversized logcat response")
        line = bytes(self._buffer[:end]).decode("utf-8", errors="replace").rstrip("\r")
        del self._buffer[: end + 1]
        return line
