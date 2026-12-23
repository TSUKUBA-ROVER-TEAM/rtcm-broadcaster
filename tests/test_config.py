import pytest

from rtcm_broadcaster.config import load_config


def test_defaults_and_auth(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[serial]\nport="COM3"\n')
    config = load_config(path)
    assert (config.serial.baudrate, config.ntrip.port, config.ntrip.mountpoint) == (
        115200,
        2101,
        "BASE",
    )
    assert config.ntrip.host == "127.0.0.1"
    path.write_text('[serial]\nport="/dev/cu.usbserial"\n[ntrip]\nauth=true\n')
    monkeypatch.delenv("RTCM_BROADCASTER_USERNAME", raising=False)
    with pytest.raises(ValueError, match="RTCM_BROADCASTER_USERNAME"):
        load_config(path)
    monkeypatch.setenv("RTCM_BROADCASTER_USERNAME", "rover")
    monkeypatch.setenv("RTCM_BROADCASTER_PASSWORD", "secret")
    assert load_config(path).ntrip.credentials == ("rover", "secret")
    assert "secret" not in repr(load_config(path))


@pytest.mark.parametrize(
    "contents",
    [
        '[serial]\nport=""',
        '[serial]\nport="COM3"\nbaudrate=true',
        "[ntrip]\nport=65536",
        '[ntrip]\nmountpoint="bad;mount"',
        '[ntrip]\nauth="true"',
        "[logging]\ninterval=nan",
        '[logging]\nlevel="TRACE"',
        '[ntrip]\npassword="secret"',
        "[other]",
    ],
)
def test_invalid(tmp_path, contents):
    if not contents.startswith("[serial]"):
        contents = '[serial]\nport="COM3"\n' + contents
    path = tmp_path / "config.toml"
    path.write_text(contents)
    with pytest.raises(ValueError):
        load_config(path)
