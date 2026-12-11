"""RSA-authenticated TCP transport with multiplexed ADB shell-v2 streams."""

import asyncio
import base64
import struct
from collections import deque
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field

from .adb import (
    LOGCAT,
    TIMEOUT,
    AdbAuthorizationRequired,
    AdbDisconnected,
    AdbProtocolError,
    LogLines,
    ShellResult,
    read_shell_result,
)

_HEADER = struct.Struct("<4s5I")
_VERSION = 0x01000000
_PAYLOAD = 4096
_MAX_PENDING_PACKETS = 64
_CONNECT_TIMEOUT = 5
_AUTH_TIMEOUT = 40
_DISCONNECT_ERRORS = (OSError, EOFError, TimeoutError)


def public_key(key) -> bytes:
    """Encode the Android RSA public-key structure with a fixed device label."""
    numbers = key.public_key().public_numbers()
    modulus = numbers.n
    blob = struct.pack(
        "<II256s256sI", 64,
        -pow(modulus, -1, 1 << 32) % (1 << 32),
        modulus.to_bytes(256, "little"),
        pow(2, 4096, modulus).to_bytes(256, "little"),
        numbers.e,
    )
    return base64.b64encode(blob) + b" homeassistant@tpm171e\0"


def _sign(key, token: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, utils

    # adbd provides the digest. Hashing it again gives an invalid signature.
    return key.sign(token, padding.PKCS1v15(), utils.Prehashed(hashes.SHA1()))


def _wire_packet(command, arg0, arg1, data=b""):
    magic = int.from_bytes(command, "little") ^ 0xFFFFFFFF
    return _HEADER.pack(command, arg0, arg1, len(data), sum(data), magic) + data


async def _read_packet(reader):
    command, arg0, arg1, length, checksum, magic = _HEADER.unpack(
        await reader.readexactly(_HEADER.size)
    )
    if length > _PAYLOAD or magic != int.from_bytes(command, "little") ^ 0xFFFFFFFF:
        raise AdbProtocolError("Invalid ADB transport header")
    data = await reader.readexactly(length)
    if sum(data) != checksum:
        raise AdbProtocolError("Invalid ADB transport checksum")
    return command, arg0, arg1, data


@dataclass
class _Channel:
    session: "AdbSession"
    local_id: int
    opened: asyncio.Event = field(default_factory=asyncio.Event)
    remote_id: int | None = None
    closed: bool = False
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    pending: deque[bytes] = field(default_factory=deque)
    buffer: bytearray = field(default_factory=bytearray)

    async def readexactly(self, count):
        while len(self.buffer) < count:
            await self.ready.wait()
            self.session.require_online()
            if not self.pending:
                raise EOFError
            self.buffer.extend(self.pending.popleft())
            if not self.closed:
                if not self.pending:
                    self.ready.clear()
                await self.session.send(b"OKAY", self.local_id, self.remote_id)
        result = bytes(self.buffer[:count])
        del self.buffer[:count]
        return result


class AdbSession:
    """A pinned socket. It cannot reconnect itself."""

    def __init__(self, reader, writer, peer_payload):
        self._reader = reader
        self._writer = writer
        self._peer_payload = peer_payload
        self._channels = {}
        self._next_id = 0
        self._error = None
        self._shell_lock = asyncio.Lock()
        self._logcat_lock = asyncio.Lock()
        self._task = asyncio.create_task(self._receive(), name="TPM171E ADB packets")

    @property
    def online(self):
        return self._error is None and not self._writer.is_closing()

    def require_online(self):
        if not self.online:
            raise AdbDisconnected("Direct ADB socket closed") from self._error

    def _disconnect(self, error):
        if self._error is None:
            self._error = error
        self._writer.close()
        for channel in self._channels.values():
            channel.opened.set()
            channel.ready.set()

    async def close(self):
        self._disconnect(AdbDisconnected("Direct ADB socket closed"))
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        await _close_writer(self._writer)

    async def send(self, command, arg0, arg1, data=b""):
        self.require_online()
        try:
            self._writer.write(_wire_packet(command, arg0, arg1, data))
            async with asyncio.timeout(TIMEOUT):
                await self._writer.drain()
        except _DISCONNECT_ERRORS as err:
            self._disconnect(err)
            raise AdbDisconnected("Could not send an ADB packet") from err

    async def _receive(self):
        try:
            while True:
                command, remote_id, local_id, data = await _read_packet(self._reader)
                if command not in (b"OKAY", b"WRTE", b"CLSE"):
                    raise AdbProtocolError("Unexpected ADB transport packet")
                channel = self._channels.get(local_id)
                if channel is None:
                    # In-flight packets may arrive after the host closes a stream.
                    continue
                if command == b"OKAY" and remote_id and not channel.opened.is_set():
                    channel.remote_id = remote_id
                    channel.opened.set()
                elif command == b"CLSE" and (
                    remote_id == channel.remote_id
                    or channel.remote_id is None and not remote_id
                ):
                    channel.closed = True
                    channel.opened.set()
                    channel.ready.set()
                elif (
                    command == b"WRTE"
                    and channel.remote_id == remote_id
                    and not channel.closed
                ):
                    # Philips can send stdout and the exit frame in separate
                    # WRTE packets before it receives the first acknowledgement.
                    if len(channel.pending) >= _MAX_PENDING_PACKETS:
                        raise AdbProtocolError("Too many pending ADB stream packets")
                    channel.pending.append(data)
                    channel.ready.set()
                else:
                    raise AdbProtocolError("Invalid ADB stream state")
        except (*_DISCONNECT_ERRORS, AdbProtocolError) as err:
            self._disconnect(err)

    @asynccontextmanager
    async def _service(self, command):
        self.require_online()
        service = f"shell,v2,raw:{command}".encode("ascii") + b"\0"
        if len(service) > self._peer_payload:
            raise AdbProtocolError("Shell request exceeds the TV packet limit")
        self._next_id += 1
        channel = self._channels[self._next_id] = _Channel(self, self._next_id)
        try:
            async with asyncio.timeout(TIMEOUT):
                await self.send(b"OPEN", channel.local_id, 0, service)
                await channel.opened.wait()
                self.require_online()
                if channel.remote_id is None:
                    raise AdbProtocolError("The TV rejected the shell-v2 service")
            yield channel
        except (TimeoutError, asyncio.CancelledError) as err:
            # Delivery is uncertain. Invalidate the socket before a later retry.
            self._disconnect(err)
            raise
        finally:
            self._channels.pop(channel.local_id)
            if channel.remote_id and self.online:
                with suppress(AdbDisconnected):
                    await self.send(b"CLSE", channel.local_id, channel.remote_id)

    async def shell(self, command) -> ShellResult:
        async with self._shell_lock:
            try:
                async with asyncio.timeout(TIMEOUT), self._service(command) as channel:
                    return await read_shell_result(channel)
            except _DISCONNECT_ERRORS as err:
                self._disconnect(err)
                raise AdbDisconnected("No complete ADB shell result") from err

    @asynccontextmanager
    async def logcat(self):
        async with self._logcat_lock, self._service(LOGCAT) as channel:
            yield LogLines(channel)


async def _close_writer(writer):
    writer.close()
    with suppress(OSError, TimeoutError):
        async with asyncio.timeout(2):
            await writer.wait_closed()


async def _authenticate(reader, writer, key, on_authorizing, auth_timeout):
    async def exchange(command, arg0, arg1, data):
        writer.write(_wire_packet(command, arg0, arg1, data))
        await writer.drain()
        return await _read_packet(reader)

    # Advertise classic checksums and per-packet flow control.
    async with asyncio.timeout(_CONNECT_TIMEOUT):
        packet = await exchange(b"CNXN", _VERSION, _PAYLOAD, b"host::features=shell_v2;\0")
        if packet[0] == b"AUTH":
            _, kind, _, token = packet
            if kind != 1 or len(token) != 20:
                raise AdbProtocolError("Invalid ADB RSA challenge")
            signature = await asyncio.get_running_loop().run_in_executor(None, _sign, key, token)
            packet = await exchange(b"AUTH", 2, 0, signature)
    if packet[0] == b"AUTH":
        if packet[1] != 1 or len(packet[3]) != 20:
            raise AdbProtocolError("Invalid ADB RSA challenge")
        if on_authorizing is not None:
            on_authorizing()
        try:
            async with asyncio.timeout(auth_timeout):
                packet = await exchange(b"AUTH", 3, 0, public_key(key))
        except _DISCONNECT_ERRORS as err:
            raise AdbAuthorizationRequired("Approve the RSA key on the TV") from err
        if packet[0] == b"AUTH":
            raise AdbAuthorizationRequired("The TV did not approve the RSA key")
    command, version, max_payload, banner = packet
    if command != b"CNXN" or version < _VERSION or max_payload < _PAYLOAD:
        raise AdbProtocolError("Unsupported direct ADB handshake")
    features = next(
        (item[9:] for item in banner.rstrip(b"\0").split(b"::")[-1].split(b";")
         if item.startswith(b"features=")),
        b"",
    )
    if b"shell_v2" not in features.split(b","):
        raise AdbProtocolError("The TV does not advertise ADB shell v2")
    return max_payload


class AdbDirect:
    """Own and reuse one session. Reconnect only at a new bind boundary."""

    def __init__(self, host, port, key, *, auth_timeout=_AUTH_TIMEOUT):
        self.host = host
        self.port = port
        self._key = key
        self._on_authorizing = None
        self._auth_timeout = auth_timeout
        self._lock = asyncio.Lock()
        self._session = None

    def set_authorization_callback(self, callback):
        self._on_authorizing = callback

    @property
    def connected(self):
        return self._session is not None and self._session.online

    async def bind(self) -> AdbSession:
        async with self._lock:
            if self.connected:
                return self._session
            if self._session is not None:
                await self._session.close()
                self._session = None
            writer = None
            try:
                async with asyncio.timeout(_CONNECT_TIMEOUT):
                    reader, writer = await asyncio.open_connection(self.host, self.port)
                payload = await _authenticate(
                    reader, writer, self._key, self._on_authorizing, self._auth_timeout
                )
                self._session = AdbSession(reader, writer, payload)
                return self._session
            except _DISCONNECT_ERRORS as err:
                raise AdbDisconnected("Could not connect to the TV") from err
            finally:
                if self._session is None and writer is not None:
                    await _close_writer(writer)

    async def close(self):
        async with self._lock:
            if self._session is not None:
                await self._session.close()
                self._session = None
