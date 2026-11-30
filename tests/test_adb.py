"""Verify the client against a real asyncio socket with framed ADB responses."""

import asyncio
from contextlib import suppress

import pytest

from custom_components.tpm171e_audio_fix.adb import (
    PACKET,
    AdbError,
    AdbServer,
    ShellResult,
)


def host_payload(data):
    return f"{len(data):04x}".encode() + data


def packet(stream_id, data):
    return PACKET.pack(stream_id, len(data)) + data


@pytest.mark.asyncio
async def test_transport_pinning_shell_v2_and_server_push():
    requests = []

    async def serve(reader, writer):
        try:
            while True:
                size = int(await reader.readexactly(4), 16)
                service = (await reader.readexactly(size)).decode()
                requests.append(service)
                writer.write(b"OKAY")
                if service == "host:track-devices":
                    writer.write(host_payload(b"TV:5555\toffline\n"))
                    writer.write(host_payload(b"TV:5555\tdevice\n"))
                    break
                if service == "host:devices-l":
                    writer.write(
                        host_payload(b"TV:5555 device model:TV transport_id:63\n")
                    )
                    break
                if service == "shell,v2,raw:getprop ro.product.model":
                    writer.write(packet(1, b"TPM171E\r\n"))
                    writer.write(packet(2, b"diagnostic"))
                    writer.write(packet(3, b"\x02"))
                    break
                if service.startswith("shell,v2,raw:logcat"):
                    writer.write(packet(1, b"split "))
                    writer.write(packet(1, b"line\r\nsecond\n"))
                    writer.write(packet(3, b"\x00"))
                    break
                await writer.drain()
            await writer.drain()
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as fake:
        server = AdbServer("127.0.0.1", fake.sockets[0].getsockname()[1], "TV:5555")
        tracker = server.track()
        assert await anext(tracker) is False
        assert await anext(tracker) is True
        await tracker.aclose()
        bound = await server.bind()
        assert await bound.shell("getprop ro.product.model") == ShellResult(
            "TPM171E", "diagnostic", 2
        )
        async with bound.logcat() as stream:
            assert await stream.readline() == "split line"
            assert await stream.readline() == "second"
            with pytest.raises(AdbError):
                await stream.readline()
    assert requests.count("host:transport-id:63") == 2
    assert "host:transport:TV:5555" not in requests
