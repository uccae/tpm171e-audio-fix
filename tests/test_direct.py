"""Protocol and transaction tests with a simulated TV, without an ADB server."""

import asyncio
import base64
import struct
import unittest
from collections import deque
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa, utils

from custom_components.tpm171e_audio_fix import adb_direct
from custom_components.tpm171e_audio_fix.adb import (
    AdbAuthorizationRequired,
    AdbDisconnected,
    AdbProtocolError,
    ShellResult,
)
from custom_components.tpm171e_audio_fix.audio import (
    COMPATIBILITY,
    Action,
    AudioFix,
    Reading,
    RecoveryRequired,
)

HEADER = struct.Struct("<6I")
TOKEN = bytes(range(20))


def frame(stream, payload):
    return struct.pack("<BI", stream, len(payload)) + payload


class SimulatedTV:
    def __init__(self):
        self.online = True
        self.approve = True
        self.features = b"shell_v2"
        self.trusted = None
        self.sockets = []
        self.prompts = 0
        self.value = 0x100
        self.mode = 2
        self.write_attempts = 0
        self.drop_write = None
        self.commands = []

    async def open(self, host, port):
        if not self.online:
            raise OSError("network down")
        reader = asyncio.StreamReader()
        writer = TVSocket(self, reader)
        self.sockets.append(writer)
        return reader, writer


class TVSocket:
    """Independent ADB packet peer with one unacknowledged WRTE per stream."""

    def __init__(self, tv, reader):
        self.tv = tv
        self.reader = reader
        self.closed = False
        self.channels = {}
        self.logcat = None
        self.burst_channel = None
        self.width = 0

    def send(self, command, arg0=0, arg1=0, body=b""):
        number = int.from_bytes(command, "little")
        packet = HEADER.pack(number, arg0, arg1, len(body), sum(body), number ^ 0xFFFFFFFF)
        self.reader.feed_data(packet + body)

    def connected(self):
        self.send(b"CNXN", 0x01000000, 4096,
                  b"device::ro.product.model=TPM171E;features=" + self.tv.features + b";\0")

    def write(self, packet):
        number, arg0, arg1, size, checksum, magic = HEADER.unpack_from(packet)
        payload = packet[HEADER.size:]
        assert size == len(payload) and checksum == sum(payload)
        assert magic == number ^ 0xFFFFFFFF
        command = number.to_bytes(4, "little")
        if command == b"CNXN":
            self.send(b"AUTH", 1, body=TOKEN)
        elif command == b"AUTH" and arg0 == 2:
            if self.tv.trusted:
                try:
                    self.tv.trusted.verify(
                        payload, TOKEN, padding.PKCS1v15(), utils.Prehashed(hashes.SHA1())
                    )
                except InvalidSignature:
                    pass
                else:
                    self.connected()
                    return
            self.send(b"AUTH", 1, body=TOKEN)
        elif command == b"AUTH" and arg0 == 3:
            self.tv.prompts += 1
            if self.tv.approve:
                raw = base64.b64decode(payload.split()[0])
                words, factor, n, rr, exponent = struct.unpack("<II256s256sI", raw)
                modulus = int.from_bytes(n, "little")
                assert words == 64 and factor * modulus % 2**32 == 2**32 - 1
                assert int.from_bytes(rr, "little") == pow(2, 4096, modulus)
                self.tv.trusted = rsa.RSAPublicNumbers(exponent, modulus).public_key()
                self.connected()
        elif command == b"OPEN":
            assert payload.startswith(b"shell,v2,raw:") and payload.endswith(b"\0")
            shell = payload.removeprefix(b"shell,v2,raw:")[:-1].decode()
            self.channels[arg0] = deque()
            self.send(b"OKAY", arg0 + 100, arg0)
            self.shell(arg0, shell)
        elif command in (b"OKAY", b"CLSE"):
            assert arg1 == arg0 + 100
            if command == b"OKAY":
                queue = self.channels[arg0]
                queue.popleft()
                if self.burst_channel != arg0 or (queue and queue[0] is None):
                    self.flush(arg0)
            else:
                self.channels.pop(arg0, None)
                if self.logcat == arg0:
                    self.logcat = None
                self.send(b"CLSE", arg1, arg0)
        else:
            raise AssertionError(command)

    def flush(self, channel):
        queue = self.channels[channel]
        if queue:
            if queue[0] is None:
                self.send(b"CLSE", channel + 100, channel)
            else:
                self.send(b"WRTE", channel + 100, channel, queue[0])

    def output(self, channel, data, *, finish=False):
        queue = self.channels[channel]
        was_empty = not queue
        if data:
            # Fragment the shell-v2 headers as well as payloads.
            queue.extend((data[:3], data[3:]))
        if finish:
            queue.append(None)
        if was_empty:
            self.flush(channel)

    def log(self, text):
        self.output(self.logcat, frame(1, (text + "\r\n").encode()))

    def shell(self, channel, command):
        self.tv.commands.append(command)
        if command.startswith("logcat "):
            self.logcat = channel
            self.log("old buffered line")
            return
        if command == "stall":
            return
        if command == "stdout-then-exit":
            # Philips sends both frames before consuming either ACK.
            self.burst_channel = channel
            stdout = frame(1, b"TPM171E")
            exit_frame = frame(3, b"\0")
            self.channels[channel].extend((stdout, exit_frame, None))
            self.send(b"WRTE", channel + 100, channel, stdout)
            self.send(b"WRTE", channel + 100, channel, exit_frame)
            return
        if command == "stdout-and-stderr":
            self.output(channel, frame(1, b"out") + frame(2, b"err") + frame(3, b"\7"), finish=True)
            return
        stdout = b""
        if command.startswith("getprop "):
            stdout = COMPATIBILITY[command.split()[-1]].encode()
        elif command.startswith("log "):
            self.log(f"PhilipsArcFix: {command.split()[-1]}")
        elif command.startswith("cli_shell b.scm "):
            self.tv.mode = int(command[-1])
            self.log(f"MTK_KL: Set system cli mode : {self.tv.mode}")
        elif command.startswith("cli_shell aud.aproc.rr"):
            self.width = int(command[-1])
        elif command == "cli_shell aud.uop.ms12.outsel":
            words = " ".join([f"{self.tv.value:08x}"] + ["00000000"] * (self.width - 1))
            self.log(f"MTK_KL: (0x028a) | {words} DTV>")
            self.log("MTK_KL: current u4Sel: 0")
            self.log("MTK_KL: CLI Command Return Value (-1)")
        elif command.startswith("cli_shell aud.aproc.rw"):
            self.tv.write_attempts += 1
            drop, self.tv.drop_write = self.tv.drop_write, None
            if drop != "before":
                self.tv.value = int(command.split()[-1], 16)
            if drop:
                self.close()
                return
        else:
            raise AssertionError(command)
        self.output(channel, frame(1, stdout) + frame(3, b"\0"), finish=True)

    async def drain(self):
        await asyncio.sleep(0)

    def is_closing(self):
        return self.closed

    def close(self):
        if not self.closed:
            self.closed = True
            self.reader.feed_eof()

    async def wait_closed(self):
        pass


class DirectAdbTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tv = SimulatedTV()
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.patcher = patch.object(adb_direct.asyncio, "open_connection", self.tv.open)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.client = self.new_client()

    def new_client(self):
        client = adb_direct.AdbDirect("192.0.2.1", 5555, self.key, auth_timeout=0.02)
        self.addAsyncCleanup(client.close)
        return client

    async def test_authorize_reuse_and_restart_with_same_identity(self):
        first, second = await asyncio.gather(self.client.bind(), self.client.bind())
        self.assertIs(first, second)
        self.assertEqual(len(self.tv.sockets), 1)
        self.assertEqual(self.tv.prompts, 1)
        await self.client.close()
        self.assertTrue(self.tv.sockets[0].closed)
        await self.new_client().bind()
        self.assertEqual(self.tv.prompts, 1)

    async def test_revoked_authorization_uses_same_key(self):
        await self.client.bind()
        trusted = self.tv.trusted.public_numbers()
        self.tv.trusted = None
        self.tv.approve = False
        self.tv.sockets[-1].close()
        await asyncio.sleep(0)
        with self.assertRaises(AdbAuthorizationRequired):
            await self.client.bind()
        self.assertTrue(self.tv.sockets[-1].closed)
        self.tv.approve = True
        await self.client.bind()
        self.assertEqual(self.tv.trusted.public_numbers(), trusted)

    async def test_shell_v2_is_required(self):
        self.tv.features = b"cmd"
        with self.assertRaises(AdbProtocolError):
            await self.client.bind()
        self.assertTrue(self.tv.sockets[-1].closed)

    async def test_logcat_and_shell_are_multiplexed_without_a_second_connection(self):
        session = await self.client.bind()
        async with session.logcat() as lines:
            self.assertEqual(
                await session.shell("stdout-and-stderr"), ShellResult("out", "err", 7)
            )
            self.assertEqual(await lines.readline(), "old buffered line")
            await session.shell("log -t PhilipsArcFix test")
            self.assertEqual(await lines.readline(), "PhilipsArcFix: test")
            self.assertEqual(len(self.tv.sockets), 1)
        self.assertIsNone(self.tv.sockets[0].logcat)

    async def test_philips_sends_multiple_packets_before_first_ack(self):
        session = await self.client.bind()
        async with session.logcat() as lines:
            result = await session.shell("stdout-then-exit")
            self.assertEqual(result, ShellResult("TPM171E", "", 0))
            self.assertEqual(await lines.readline(), "old buffered line")
        self.assertIs(await self.client.bind(), session)
        self.assertTrue(session.online)
        self.assertEqual(len(self.tv.sockets), 1)

    async def test_network_loss_and_tv_restart_require_new_bind(self):
        old = await self.client.bind()
        self.tv.online = False
        self.tv.sockets[-1].close()
        await asyncio.sleep(0)
        with self.assertRaises(AdbDisconnected):
            await old.shell("getprop ro.product.model")
        with self.assertRaises(AdbDisconnected):
            await self.client.bind()
        self.tv.online = True
        new = await self.client.bind()
        self.assertIsNot(old, new)
        self.assertEqual(self.tv.prompts, 1)
        self.assertEqual((await new.shell("getprop ro.product.model")).stdout, "TPM171E")

    async def test_command_timeout_invalidates_session_without_retry(self):
        old = await self.client.bind()
        with patch.object(adb_direct, "TIMEOUT", 0.02):
            with self.assertRaises(AdbDisconnected):
                await old.shell("stall")
        self.assertFalse(old.online)
        self.assertEqual(self.tv.commands.count("stall"), 1)
        self.assertIsNot(await self.client.bind(), old)

    async def test_other_adb_client_can_read_without_interfering_with_fix(self):
        fix = AudioFix(self.client)
        other = await self.new_client().bind()
        result, properties = await asyncio.gather(
            fix.run(Action.APPLY, may_write=lambda: True),
            other.shell("getprop ro.product.model"),
        )
        self.assertTrue(result.wrote)
        self.assertEqual(properties.stdout, "TPM171E")
        again = await fix.run(Action.APPLY, may_write=lambda: True)
        self.assertFalse(again.wrote)
        self.assertEqual(self.tv.write_attempts, 1)

    async def test_interrupted_write_recovers_before_deciding_from_fresh_readback(self):
        for when in ("before", "after"):
            with self.subTest(drop=when):
                self.tv.value = 0x100
                self.tv.write_attempts = 0
                self.tv.drop_write = when
                journal = []

                async def record(pending):
                    journal.append(pending)

                fix = AudioFix(self.client)
                with self.assertRaises(RecoveryRequired):
                    await fix.run(Action.APPLY, may_write=lambda: True, journal=record)
                self.assertEqual(journal, [True])
                self.assertEqual(self.tv.write_attempts, 1)
                recovery = await fix.run(Action.CHECK, may_write=lambda: False, journal=record)
                self.assertEqual(recovery.reading, Reading(0 if when == "after" else 0x100, 0))
                self.assertFalse(recovery.wrote)
                self.assertEqual(self.tv.mode, 2)
                self.assertEqual(journal[-1], False)
                result = await fix.run(Action.APPLY, may_write=lambda: True, journal=record)
                self.assertEqual(result.wrote, when == "before")
                self.assertEqual(self.tv.write_attempts, 2 if when == "before" else 1)

    async def test_unknown_power_blocks_cli_and_power_loss_blocks_write(self):
        fix = AudioFix(self.client)

        async def unknown(_session):
            return False

        from custom_components.tpm171e_audio_fix.audio import Inactive

        with self.assertRaises(Inactive):
            await fix.run(Action.APPLY, may_write=lambda: True, confirm_awake=unknown)
        self.assertFalse(any(c.startswith("cli_shell") for c in self.tv.commands))

        awake = iter((True, False))

        async def falls_asleep(_session):
            return next(awake)

        result = await fix.run(Action.APPLY, may_write=lambda: True, confirm_awake=falls_asleep)
        self.assertFalse(result.wrote)
        self.assertEqual(self.tv.write_attempts, 0)
        self.assertEqual(self.tv.mode, 2)
