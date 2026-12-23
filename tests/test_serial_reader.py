import asyncio
import threading

from serial import SerialException

from rtcm_broadcaster import serial_reader
from rtcm_broadcaster.config import SerialConfig


def test_serial_reconnect_and_cancellation(monkeypatch):
    async def scenario():
        main_thread = threading.get_ident()
        received = asyncio.Event()
        events = []

        class Device:
            in_waiting = 2

            def __init__(self, port, baudrate, *, timeout, exclusive):
                assert threading.get_ident() != main_thread
                assert (port, baudrate, timeout) == ("COM4", 115200, 0.2)
                assert exclusive
                self.first_connection = not events
                events.append("open")

            def read(self, size):
                assert threading.get_ident() != main_thread
                if self.first_connection:
                    raise SerialException("unplugged")
                return b"x" * size

            def close(self):
                assert threading.get_ident() != main_thread
                events.append("close")

        def on_data(data):
            assert data == b"xxx"
            received.set()

        monkeypatch.setattr(serial_reader.serial, "Serial", Device)
        monkeypatch.setattr(serial_reader, "RETRY_DELAY", 0.01)
        task = asyncio.create_task(
            serial_reader.read_serial(
                SerialConfig("COM4"),
                on_data,
                lambda: events.append("reset"),
            )
        )
        try:
            await asyncio.wait_for(received.wait(), 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert events == ["open", "reset", "close", "open", "reset", "close"]
        assert task.cancelled()

    asyncio.run(scenario())
