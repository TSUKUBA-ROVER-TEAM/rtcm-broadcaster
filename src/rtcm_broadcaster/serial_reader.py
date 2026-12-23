import asyncio
import logging
from collections.abc import Callable

import serial

from .config import SerialConfig

LOG = logging.getLogger(__name__)
RETRY_DELAY = 2


async def read_serial(
    config: SerialConfig,
    on_data: Callable[[bytes], None],
    on_disconnect: Callable[[], None],
) -> None:
    stopping = asyncio.Event()

    async def run() -> None:
        while not stopping.is_set():
            device = None
            try:
                device = await asyncio.to_thread(
                    serial.Serial,
                    config.port,
                    config.baudrate,
                    timeout=0.2,
                    exclusive=True,
                )
                LOG.info(
                    "Serial connected port=%s baudrate=%d", config.port, config.baudrate
                )
                while not stopping.is_set():
                    # Wait for one byte, then consume the available burst.
                    data = await asyncio.to_thread(read_burst, device)
                    if data and not stopping.is_set():
                        on_data(data)
            except (OSError, ValueError) as exc:
                LOG.warning(
                    "Serial unavailable port=%s retry_in=%gs error=%s",
                    config.port,
                    RETRY_DELAY,
                    exc,
                )
            finally:
                if device is not None:
                    on_disconnect()
                    try:
                        await asyncio.to_thread(device.close)
                    except OSError as exc:
                        LOG.warning(
                            "Serial close failed port=%s error=%s", config.port, exc
                        )
                    LOG.info("Serial disconnected port=%s", config.port)
            if not stopping.is_set():
                try:
                    await asyncio.wait_for(stopping.wait(), RETRY_DELAY)
                except TimeoutError:
                    pass

    task = asyncio.create_task(run())
    try:
        await asyncio.shield(task)
    finally:
        stopping.set()
        await task


def read_burst(device: serial.Serial) -> bytes:
    first = device.read(1)
    if not first:
        return b""
    return first + device.read(min(device.in_waiting, 4095))
