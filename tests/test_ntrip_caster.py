import asyncio
from contextlib import asynccontextmanager

from rtcm_broadcaster.config import NtripConfig
from rtcm_broadcaster.ntrip_caster import NtripCaster

FRAME = bytes.fromhex("d300044ce00080ededd6")


@asynccontextmanager
async def running_caster(credentials=None):
    caster = NtripCaster(NtripConfig(port=0, credentials=credentials))
    server = await caster.start()
    port = server.sockets[0].getsockname()[1]

    @asynccontextmanager
    async def connect(target="/BASE", rev2=False, authorization=""):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            headers = "Ntrip-Version: Ntrip/2.0\r\n" if rev2 else ""
            if authorization:
                headers += f"Authorization: {authorization}\r\n"
            writer.write(
                f"GET {target} HTTP/1.1\r\nHost: localhost\r\n{headers}\r\n".encode()
            )
            await writer.drain()
            yield reader
        finally:
            writer.close()
            await writer.wait_closed()

    try:
        async with asyncio.timeout(5):
            yield caster, connect
    finally:
        server.close()
        await caster.disconnect_clients()
        await server.wait_closed()


async def wait_for_clients(caster, count):
    while caster.client_count != count:
        await asyncio.sleep(0.001)


def test_stream_revisions_multiple_clients_and_disconnect():
    async def scenario():
        async with running_caster() as (caster, connect):
            caster.publish(b"old")
            async with connect() as rev1, connect(rev2=True) as rev2:
                assert await rev1.readline() == b"ICY 200 OK\r\n"
                response = await rev2.readuntil(b"\r\n\r\n")
                assert response.startswith(b"HTTP/1.1 200 OK\r\n")
                assert b"Content-Type: gnss/data\r\n" in response
                await wait_for_clients(caster, 2)
                caster.publish(FRAME)
                assert await rev1.readexactly(len(FRAME)) == FRAME
                assert await rev2.readexactly(len(FRAME)) == FRAME
            await wait_for_clients(caster, 0)

    asyncio.run(scenario())


def test_sourcetable_and_authentication():
    async def scenario():
        async with running_caster(("rover", "secret")) as (_, connect):
            for rev2, status in [(False, b"SOURCETABLE"), (True, b"HTTP/1.1")]:
                async with connect("/", rev2) as reader:
                    headers, body = (await reader.read()).split(b"\r\n\r\n")
                    assert headers.startswith(status + b" 200 OK\r\n")
                    assert f"Content-Length: {len(body)}".encode() in headers.split(
                        b"\r\n"
                    )
                    assert body.startswith(b"STR;BASE;BASE;RTCM 3;")
                    assert b";none;B;N;0;\r\n" in body
                    assert body.endswith(b"ENDSOURCETABLE\r\n")
            for auth in ("", "Basic !!!", "Basic cm92ZXI6YmFk"):
                async with connect(rev2=True, authorization=auth) as reader:
                    response = await reader.read()
                    assert b"401 Unauthorized" in response
                    assert b"WWW-Authenticate: Basic" in response
            async with connect(authorization="basic cm92ZXI6c2VjcmV0") as reader:
                assert await reader.readline() == b"ICY 200 OK\r\n"
            async with connect("/missing", rev2=True) as reader:
                assert b"404 Not Found" in await reader.read()
            async with connect("/missing") as reader:
                assert (await reader.read()).startswith(b"SOURCETABLE 200 OK\r\n")

    asyncio.run(scenario())


def test_slow_client_does_not_block_fast_client(monkeypatch):
    async def scenario():
        blocked = asyncio.Event()
        original = NtripCaster._write
        slow_writer = None

        async def write(writer, data):
            if data == FRAME and writer is slow_writer:
                blocked.set()
                await asyncio.Future()
            await original(writer, data)

        monkeypatch.setattr(NtripCaster, "_write", staticmethod(write))
        async with running_caster() as (caster, connect):
            async with connect() as slow:
                await slow.readline()
                await wait_for_clients(caster, 1)
                slow_writer = next(iter(caster._clients))
                async with connect() as fast:
                    await fast.readline()
                    await wait_for_clients(caster, 2)
                    caster.publish(FRAME)
                    await blocked.wait()
                    assert await fast.readexactly(len(FRAME)) == FRAME
                    caster.publish(FRAME)
                    assert await fast.readexactly(len(FRAME)) == FRAME
                    caster.publish(FRAME)
                    assert await slow.read() == b""
                    assert await fast.readexactly(len(FRAME)) == FRAME
                    assert caster.client_count == 1

    asyncio.run(scenario())
