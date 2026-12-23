import asyncio
import base64
import binascii
import hmac
import logging
from email.utils import formatdate

from .config import NtripConfig

LOG = logging.getLogger(__name__)
HEADER_LIMIT = 8192
REQUEST_TIMEOUT = 5
WRITE_TIMEOUT = 2
RESPONSE_HEADERS = (
    "Server: NTRIP rtcm-broadcaster\r\n"
    "Ntrip-Version: Ntrip/2.0\r\n"
    "Cache-Control: no-store\r\n"
    "Connection: close\r\n"
)


class NtripCaster:
    def __init__(self, config: NtripConfig) -> None:
        self.config = config
        self._handlers: set[asyncio.Task[None]] = set()
        self._clients: dict[asyncio.StreamWriter, asyncio.Queue[bytes]] = {}

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def start(self) -> asyncio.Server:
        return await asyncio.start_server(
            self._accept, self.config.host, self.config.port, limit=HEADER_LIMIT
        )

    def _accept(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.create_task(self._handle(reader, writer))
        self._handlers.add(task)
        task.add_done_callback(self._handlers.discard)

    async def disconnect_clients(self) -> None:
        tasks = tuple(self._handlers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def publish(self, data: bytes) -> None:
        for writer, queue in list(self._clients.items()):
            if queue.full():
                LOG.warning(
                    "Slow NTRIP client peer=%s",
                    writer.get_extra_info("peername"),
                )
                self._clients.pop(writer)
                writer.transport.abort()
            else:
                queue.put_nowait(data)

    def _authorized(self, header: str) -> bool:
        credentials = self.config.credentials
        if credentials is None:
            return True
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            supplied = base64.b64decode(token.strip(), validate=True)
        except (ValueError, binascii.Error):
            return False
        return hmac.compare_digest(supplied, ":".join(credentials).encode("ascii"))

    def _sourcetable(self, rev2: bool) -> bytes:
        auth = "B" if self.config.credentials else "N"
        body = (
            f"STR;{self.config.mountpoint};{self.config.mountpoint};RTCM 3;;0;;"
            f"rtcm-broadcaster;;0.00;0.00;0;0;rtcm-broadcaster;none;{auth};N;0;\r\n"
            "ENDSOURCETABLE\r\n"
        ).encode("ascii")
        status = "HTTP/1.1 200 OK" if rev2 else "SOURCETABLE 200 OK"
        headers = RESPONSE_HEADERS if rev2 else "Connection: close\r\n"
        content_type = "gnss/sourcetable" if rev2 else "text/plain"
        return (
            f"{status}\r\nDate: {formatdate(usegmt=True)}\r\n{headers}"
            f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n"
        ).encode("ascii") + body

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        connected = False
        writer.transport.set_write_buffer_limits(high=0)
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                request = await reader.readuntil(b"\r\n\r\n")
            line, *header_lines = request[:-4].decode("iso-8859-1").split("\r\n")
            fields = line.split()
            headers = {}
            for header in header_lines:
                name, separator, value = header.partition(":")
                name = name.lower()
                if not separator or not name or name in headers:
                    await self._error(writer, "400 Bad Request")
                    return
                headers[name] = value.strip()
            if len(fields) != 3 or fields[2] not in ("HTTP/1.0", "HTTP/1.1"):
                await self._error(writer, "400 Bad Request")
                return
            method, target, _ = fields
            rev2 = headers.get("ntrip-version", "").lower() == "ntrip/2.0"
            if method != "GET":
                await self._error(writer, "405 Method Not Allowed", "Allow: GET\r\n")
            elif target == "/" or (not rev2 and target != f"/{self.config.mountpoint}"):
                await self._write(writer, self._sourcetable(rev2))
            elif target != f"/{self.config.mountpoint}":
                await self._error(writer, "404 Not Found")
            elif not self._authorized(headers.get("authorization", "")):
                await self._error(
                    writer,
                    "401 Unauthorized",
                    'WWW-Authenticate: Basic realm="NTRIP"\r\n',
                )
            else:
                if rev2:
                    response = (
                        f"HTTP/1.1 200 OK\r\nDate: {formatdate(usegmt=True)}\r\n"
                        f"{RESPONSE_HEADERS}Content-Type: gnss/data\r\n\r\n"
                    ).encode("ascii")
                else:
                    response = b"ICY 200 OK\r\n"
                await self._write(writer, response)
                queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)
                self._clients[writer] = queue
                connected = True
                LOG.info("NTRIP connected peer=%s clients=%d", peer, self.client_count)
                await self._stream(reader, writer, queue)
        except asyncio.LimitOverrunError:
            try:
                await self._error(writer, "431 Request Header Fields Too Large")
            except (OSError, TimeoutError):
                pass
        except (asyncio.IncompleteReadError, OSError, TimeoutError):
            pass
        finally:
            self._clients.pop(writer, None)
            writer.close()
            if connected:
                writer.transport.abort()
                LOG.info(
                    "NTRIP disconnected peer=%s clients=%d",
                    peer,
                    self.client_count,
                )

    async def _stream(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        queue: asyncio.Queue[bytes],
    ) -> None:
        async def receive() -> None:
            while await reader.read(1024):
                # Rover GGA is optional for a fixed mountpoint.
                pass

        async def send() -> None:
            while True:
                await self._write(writer, await queue.get())

        tasks = (asyncio.create_task(receive()), asyncio.create_task(send()))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _error(
        self,
        writer: asyncio.StreamWriter,
        status: str,
        extra_headers: str = "",
    ) -> None:
        await self._write(
            writer,
            (
                f"HTTP/1.1 {status}\r\nDate: {formatdate(usegmt=True)}\r\n"
                f"{RESPONSE_HEADERS}{extra_headers}Content-Length: 0\r\n\r\n"
            ).encode("ascii"),
        )

    @staticmethod
    async def _write(writer: asyncio.StreamWriter, data: bytes) -> None:
        writer.write(data)
        async with asyncio.timeout(WRITE_TIMEOUT):
            await writer.drain()
