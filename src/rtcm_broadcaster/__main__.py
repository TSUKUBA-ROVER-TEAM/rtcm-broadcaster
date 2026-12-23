import argparse
import asyncio
import logging
from collections import Counter
from pathlib import Path

from serial.tools import list_ports

from .config import Config, load_config
from .lc29h import add_commands, run_receiver
from .ntrip_caster import NtripCaster
from .rtcm import RtcmFramer, message_id
from .serial_reader import read_serial

LOG = logging.getLogger(__name__)


async def run(config: Config) -> None:
    caster = NtripCaster(config.ntrip)
    framer = RtcmFramer()
    ids: Counter[int] = Counter()
    received = valid = 0
    last_rtcm: float | None = None
    now = asyncio.get_running_loop().time

    def on_data(data: bytes) -> None:
        nonlocal received, valid, last_rtcm
        received += len(data)
        frames = framer.feed(data)
        if frames:
            ids.update(map(message_id, frames))
            batch = b"".join(frames)
            valid += len(batch)
            last_rtcm = now()
            caster.publish(batch)

    async def report() -> None:
        nonlocal received, valid
        previous = now()
        while True:
            await asyncio.sleep(config.logging.interval)
            current = now()
            elapsed = current - previous
            age = "none" if last_rtcm is None else f"{current - last_rtcm:.1f}s"
            rates = ",".join(
                f"{key}:{count / elapsed:.2f}" for key, count in sorted(ids.items())
            )
            LOG.info(
                "clients=%d serial_B/s=%.1f rtcm_B/s=%.1f rtcm_ID_Hz=%s "
                "last_rtcm_age=%s crc_errors_total=%d",
                caster.client_count,
                received / elapsed,
                valid / elapsed,
                rates or "-",
                age,
                framer.crc_errors,
            )
            received = valid = 0
            ids.clear()
            previous = current

    server = await caster.start()
    LOG.info(
        "NTRIP listening addresses=%s mount=/%s",
        [sock.getsockname() for sock in server.sockets],
        config.ntrip.mountpoint,
    )
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(read_serial(config.serial, on_data, framer.reset))
            group.create_task(report())
    finally:
        server.close()
        await caster.disconnect_clients()
        await server.wait_closed()
        LOG.info("NTRIP stopped")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serial RTCM to NTRIP caster")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--list-ports", action="store_true")
    add_commands(parser)
    args = parser.parse_args()
    if args.operation and args.list_ports:
        parser.error("--list-ports cannot be combined with a receiver command")
    if args.operation == "survey-in" and not 0 <= args.duration <= 86400:
        parser.error("--duration must be in 0..86400 seconds")
    if args.operation == "fixed" and not any((args.x, args.y, args.z)):
        parser.error("Fixed mode requires ECEF coordinates other than (0, 0, 0)")
    if args.list_ports:
        ports = sorted(list_ports.comports())
        for port in ports:
            print(f"{port.device}\t{port.description}")
        if not ports:
            print("No serial ports found.")
        return 0

    try:
        config = load_config(args.config)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    logging.basicConfig(
        level=config.logging.level,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        if args.operation:
            return run_receiver(config.serial, args)
        asyncio.run(run(config))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        LOG.error("%s: %s", args.operation or "Caster startup", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
