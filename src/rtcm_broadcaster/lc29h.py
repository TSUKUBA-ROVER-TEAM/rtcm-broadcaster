import argparse
import re
import sys
from decimal import Decimal
from pathlib import Path
from time import monotonic

import serial
from pyrtcm import calc_crc24q

from .config import SerialConfig
from .serial_reader import read_burst

STATUS = "PQTMSVINSTATUS"
CFG = "PQTMCFGSVIN"
SAVE = "PQTMSAVEPAR"
MARKER = re.compile(rb"[$\xd3]")
SENTENCE = re.compile(rb"\$([^$*\r\n]+)\*([0-9A-Fa-f]{2})\r\n")


def checksum(body: bytes) -> int:
    result = 0
    for byte in body:
        result ^= byte
    return result


def sentence(body: str) -> bytes:
    raw = body.encode("ascii")
    return b"$" + raw + f"*{checksum(raw):02X}\r\n".encode("ascii")


class MixedStream:
    """Extract NMEA sentences without scanning inside valid RTCM frames."""

    def __init__(self) -> None:
        self.buffer = bytearray()
        self.rtcm_frames = 0
        self.invalid_nmea = 0

    def feed(self, data: bytes) -> list[list[str]]:
        self.buffer.extend(data)
        messages = []
        while marker := MARKER.search(self.buffer):
            del self.buffer[: marker.start()]
            if self.buffer[0] == 0xD3:
                if len(self.buffer) < 3:
                    break
                length = ((self.buffer[1] & 3) << 8) | self.buffer[2]
                if self.buffer[1] & 0xFC:
                    del self.buffer[0]
                    continue
                end = length + 6
                if len(self.buffer) < end:
                    break
                if calc_crc24q(self.buffer[:end]) == 0:
                    self.rtcm_frames += 1
                    del self.buffer[:end]
                else:
                    del self.buffer[0]
                continue

            # A new marker or non-ASCII byte interrupts a corrupt sentence.
            newline = self.buffer.find(b"\n", 1, 256)
            candidate = self.buffer[1 : newline + 1 if newline >= 0 else 256]
            if any(
                byte == 36 or byte > 126 or byte < 32 and byte not in (13, 10)
                for byte in candidate
            ):
                del self.buffer[0]
                continue
            if newline < 0:
                if len(self.buffer) < 256:
                    break
                del self.buffer[0]
                continue
            match = SENTENCE.fullmatch(self.buffer[: newline + 1])
            if match and checksum(match[1]) == int(match[2], 16):
                messages.append(match[1].decode("ascii").split(","))
            else:
                self.invalid_nmea += 1
            del self.buffer[: newline + 1]
        else:
            self.buffer.clear()
        return messages


class Receiver:
    def __init__(self, port: serial.Serial) -> None:
        self.port = port
        self.stream = MixedStream()
        self.latest_status: list[str] | None = None

    def receive(self, name: str, timeout: float) -> list[str]:
        deadline = monotonic() + timeout
        bytes_read = 0
        names: set[str] = set()
        rtcm_before = self.stream.rtcm_frames
        invalid_before = self.stream.invalid_nmea
        while monotonic() < deadline:
            reply = None
            data = read_burst(self.port)
            bytes_read += len(data)
            for message in self.stream.feed(data):
                if len(names) < 8:
                    names.add(message[0])
                if message[0] == STATUS:
                    self.latest_status = message[1:]
                if message[0] == name:
                    reply = message[1:]
            if reply is not None:
                return reply
        nmea = ",".join(sorted(names)) or "-"
        raise TimeoutError(
            f"{name}: no checksum-valid response within {timeout:g} s "
            f"(rx_bytes={bytes_read}, "
            f"rtcm_frames={self.stream.rtcm_frames - rtcm_before}, "
            f"nmea={nmea}, invalid_nmea={self.stream.invalid_nmea - invalid_before})"
        )

    def command(self, body: str, fields: int = 0, *, ack: bool = True) -> list[str]:
        name = body.partition(",")[0]
        raw = sentence(body)
        if self.port.write(raw) != len(raw):
            raise OSError(f"{name}: incomplete serial write")
        reply = self.receive(name, 3)
        if len(reply) == 2 and reply[0] == "ERROR" and reply[1].isdigit():
            raise ValueError(f"{name}: receiver error {reply[1]}")
        if len(reply) != fields + int(ack) or (ack and reply[0] != "OK"):
            raise ValueError(f"{name}: unexpected response {reply!r}")
        return reply[1:] if ack else reply


def status_text(fields: list[str]) -> str:
    if len(fields) != 11 or fields[0] != "1" or fields[2] not in ("0", "1", "2"):
        raise ValueError(f"{STATUS}: unsupported message format {fields!r}")
    if not fields[5].isdigit() or not fields[6].isdigit():
        raise ValueError(f"{STATUS}: invalid observation count or configured duration")
    state = {"0": "invalid", "1": "in-progress", "2": "complete"}[fields[2]]
    return (
        f"Survey-in {state} (Valid={fields[2]}) observations={fields[5]} "
        f"configured_duration_s={fields[6]} mean_ecef_m={','.join(fields[7:10])} "
        f"mean_accuracy_m={fields[10]}"
    )


def run_receiver(config: SerialConfig, args: argparse.Namespace) -> int:
    with serial.Serial(
        config.port,
        config.baudrate,
        timeout=0.2,
        write_timeout=2,
        exclusive=True,
    ) as port:
        receiver = Receiver(port)
        match args.operation:
            case "firmware":
                version, date, time = receiver.command("PQTMVERNO", 3, ack=False)
                print(f"firmware={version} build_date={date} build_time={time}")
            case "status":
                mode, duration, accuracy, x, y, z = receiver.command(f"{CFG},R", 6)
                if mode not in ("0", "1", "2"):
                    raise ValueError(f"{CFG}: unsupported mode {mode!r}")
                print(
                    f"mode={mode} min_duration_s={duration} "
                    f"accuracy_limit_m={accuracy} "
                    f"configured_ecef_m={x},{y},{z}"
                )
                if mode == "2":
                    return 0
                try:
                    fields = receiver.latest_status
                    if fields is None:
                        fields = receiver.receive(STATUS, 5)
                except TimeoutError:
                    print(
                        "No Survey-in notification. See status-output.",
                        file=sys.stderr,
                    )
                else:
                    print(status_text(fields))
            case "survey-in":
                receiver.command(f"{CFG},W,1,{args.duration},{args.accuracy:f},0,0,0")
                print("Survey-in configuration acknowledged. Run save to persist it.")
            case "fixed":
                coordinates = ",".join(f"{axis:f}" for axis in (args.x, args.y, args.z))
                receiver.command(f"{CFG},W,2,0,0,{coordinates}")
                print("Fixed configuration acknowledged. Run save to persist it.")
            case "status-output":
                receiver.command(f"PQTMCFGMSGRATE,W,{STATUS},{args.rate},1")
                print(f"Survey-in status output rate set to {args.rate}.")
            case "save":
                receiver.command(SAVE)
                print("PQTM settings saved. Use the board reset control to restart.")
    return 0


def accuracy_m(value: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", value):
        raise argparse.ArgumentTypeError("use a nonnegative decimal value in meters")
    return Decimal(value)


def coordinate_m(value: str) -> Decimal:
    if not re.fullmatch(r"[+-]?[0-9]{1,12}(?:\.[0-9]{1,12})?", value):
        raise argparse.ArgumentTypeError(
            "use a signed decimal ECEF coordinate in meters"
        )
    return Decimal(value)


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="operation")
    for name, help_text in (
        ("firmware", "Query the receiver firmware version"),
        ("status", "Read Survey-in settings and listen for status"),
        ("survey-in", "Set Survey-in mode"),
        ("fixed", "Set Fixed mode with WGS84 ECEF antenna coordinates"),
        ("status-output", "Enable or disable Survey-in status messages"),
        ("save", "Save PQTM settings to receiver NVM"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--config", type=Path, default=argparse.SUPPRESS)
        if name == "survey-in":
            command.add_argument("--duration", type=int, default=300, metavar="SECONDS")
            command.add_argument(
                "--accuracy", type=accuracy_m, default=Decimal("15"), metavar="METERS"
            )
        if name == "fixed":
            for axis in ("x", "y", "z"):
                command.add_argument(
                    f"--{axis}", type=coordinate_m, required=True, metavar="METERS"
                )
        if name == "status-output":
            command.add_argument("--rate", type=int, choices=range(21), default=1)
