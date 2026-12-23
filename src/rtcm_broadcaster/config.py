import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class SerialConfig:
    port: str
    baudrate: int = 115200


@dataclass(frozen=True)
class NtripConfig:
    host: str = "127.0.0.1"
    port: int = 2101
    mountpoint: str = "BASE"
    credentials: tuple[str, str] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class LogConfig:
    level: str = "INFO"
    interval: float = 5.0


@dataclass(frozen=True)
class Config:
    serial: SerialConfig
    ntrip: NtripConfig
    logging: LogConfig


def load_config(path: Path) -> Config:
    with path.open("rb") as file:
        data = tomllib.load(file)

    allowed = {
        "serial": {"port", "baudrate"},
        "ntrip": {"host", "port", "mountpoint", "auth"},
        "logging": {"level", "interval"},
    }
    if data.keys() - allowed.keys():
        raise ValueError("unknown configuration section")
    for name, keys in allowed.items():
        section = data.get(name, {})
        if not isinstance(section, dict) or section.keys() - keys:
            raise ValueError(f"invalid [{name}] section or unknown key")

    serial = data.get("serial", {})
    ntrip = data.get("ntrip", {})
    log = data.get("logging", {})
    device = serial.get("port")
    baudrate = serial.get("baudrate", 115200)
    if not isinstance(device, str) or not device.strip() or "\0" in device:
        raise ValueError("serial.port must be a nonempty device name")
    if type(baudrate) is not int or baudrate <= 0:
        raise ValueError("serial.baudrate must be a positive integer")

    host = ntrip.get("host", "127.0.0.1")
    port = ntrip.get("port", 2101)
    mount = ntrip.get("mountpoint", "BASE")
    auth = ntrip.get("auth", False)
    if (
        not isinstance(host, str)
        or not host
        or any(c.isspace() for c in host)
        or "\0" in host
    ):
        raise ValueError("ntrip.host must be a hostname or bind address")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("ntrip.port must be in 1..65535")
    if not isinstance(mount, str) or not re.fullmatch(r"[A-Za-z0-9._~-]+", mount):
        raise ValueError("ntrip.mountpoint must be a single URL-safe path segment")
    if mount in {".", ".."}:
        raise ValueError("ntrip.mountpoint cannot be a dot segment")
    if type(auth) is not bool:
        raise ValueError("ntrip.auth must be a boolean")

    credentials = None
    if auth:
        user = os.environ.get("RTCM_BROADCASTER_USERNAME", "")
        password = os.environ.get("RTCM_BROADCASTER_PASSWORD", "")
        if (
            not user
            or not password
            or ":" in user
            or any(not 32 <= ord(c) <= 126 for c in user + password)
        ):
            raise ValueError(
                "set ASCII RTCM_BROADCASTER_USERNAME and RTCM_BROADCASTER_PASSWORD"
            )
        credentials = (user, password)

    level = log.get("level", "INFO")
    interval = log.get("interval", 5.0)
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        raise ValueError("invalid logging.level")
    if type(interval) not in (int, float) or not 0 < interval <= sys.float_info.max:
        raise ValueError("logging.interval must be a finite positive number")
    return Config(
        SerialConfig(device, baudrate),
        NtripConfig(host, port, mount, credentials),
        LogConfig(level, float(interval)),
    )
