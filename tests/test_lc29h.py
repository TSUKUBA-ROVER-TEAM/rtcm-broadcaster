from argparse import Namespace
from decimal import Decimal

import pytest
from pyrtcm import calc_crc24q

from rtcm_broadcaster import lc29h
from rtcm_broadcaster.config import SerialConfig
from rtcm_broadcaster.lc29h import MixedStream, Receiver, sentence, status_text

STATUS = (
    b"$PQTMSVINSTATUS,1,2241,1,,01,538,43200,"
    b"-2472436.0802,4828383.0026,3343698.4839,9.5*38\r\n"
)
ACK = b"$PQTMCFGSVIN,OK*70\r\n"


def test_command_checksums():
    assert sentence("PQTMCFGSVIN,R") == b"$PQTMCFGSVIN,R*26\r\n"
    assert (
        sentence("PQTMCFGSVIN,W,1,300,15,0,0,0")
        == b"$PQTMCFGSVIN,W,1,300,15,0,0,0*15\r\n"
    )
    assert sentence("PQTMSAVEPAR") == b"$PQTMSAVEPAR*5A\r\n"


def test_mixed_stream_handles_split_frames_binary_payload_and_bad_checksum():
    payload = b"\x3e\xd0" + ACK
    raw = bytes([0xD3, 0, len(payload)]) + payload
    rtcm = raw + calc_crc24q(raw).to_bytes(3, "big")
    broken = rtcm[:3] + b"x" * (len(rtcm) - 3)
    incoming = rtcm + broken + ACK.replace(b"*70", b"*71") + b"$garbage" + STATUS + ACK
    stream = MixedStream()
    replies = []
    for value in incoming:
        replies.extend(stream.feed(bytes([value])))
    assert len(replies) == 2
    assert "in-progress" in status_text(replies[0][1:])
    assert replies[1] == ["PQTMCFGSVIN", "OK"]


@pytest.mark.parametrize(
    "valid,state", [("0", "invalid"), ("1", "in-progress"), ("2", "complete")]
)
def test_status_mapping(valid, state):
    fields = MixedStream().feed(STATUS)[0][1:]
    fields[2] = valid
    assert status_text(fields).startswith(f"Survey-in {state} ")
    fields[0] = "2"
    with pytest.raises(ValueError, match="unsupported message format"):
        status_text(fields)


class FakePort:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def write(self, data):
        self.sent.append(data)
        return len(data)


@pytest.mark.parametrize(
    "operation,response,expected",
    [
        (
            "firmware",
            sentence("PQTMVERNO,LC29HBSNR01A01S,2022/08/31,15:22:59"),
            "PQTMVERNO",
        ),
        ("status", STATUS + sentence("PQTMCFGSVIN,OK,1,300,15,0,0,0"), "PQTMCFGSVIN,R"),
        ("survey-in", ACK, "PQTMCFGSVIN,W,1,300,15,0,0,0"),
        (
            "status-output",
            sentence("PQTMCFGMSGRATE,OK"),
            "PQTMCFGMSGRATE,W,PQTMSVINSTATUS,1,1",
        ),
        ("save", sentence("PQTMSAVEPAR,OK"), "PQTMSAVEPAR"),
    ],
)
def test_each_operation_sends_only_its_command(
    monkeypatch, operation, response, expected
):
    port = FakePort([response])
    monkeypatch.setattr(lc29h.serial, "Serial", lambda *a, **kw: port)
    monkeypatch.setattr(lc29h, "read_burst", lambda device: next(device.replies))
    args = Namespace(operation=operation, duration=300, accuracy=Decimal("15"), rate=1)
    assert lc29h.run_receiver(SerialConfig("COM3"), args) == 0
    assert port.sent == [sentence(expected)]


def test_command_error_and_timeout(monkeypatch):
    port = FakePort([sentence("PQTMCFGSVIN,ERROR,1")])
    monkeypatch.setattr(lc29h, "read_burst", lambda device: next(device.replies, b""))
    receiver = Receiver(port)
    with pytest.raises(ValueError, match="receiver error 1"):
        receiver.command("PQTMCFGSVIN,R", 6)
    ticks = iter([0, 1, 4])
    monkeypatch.setattr(lc29h, "monotonic", lambda: next(ticks))
    with pytest.raises(TimeoutError, match=r"PQTMSAVEPAR.*rx_bytes=0, rtcm_frames=0"):
        receiver.command("PQTMSAVEPAR")


def test_fixed_writes_ecef_only(monkeypatch):
    port = FakePort([ACK])
    monkeypatch.setattr(lc29h.serial, "Serial", lambda *a, **kw: port)
    monkeypatch.setattr(lc29h, "read_burst", lambda device: next(device.replies))
    args = Namespace(
        operation="fixed",
        x=Decimal("-2472446.4619"),
        y=Decimal("4828304.1363"),
        z=Decimal("3343730.2653"),
    )
    assert lc29h.run_receiver(SerialConfig("COM3"), args) == 0
    assert port.sent == [
        b"$PQTMCFGSVIN,W,2,0,0,-2472446.4619,4828304.1363,3343730.2653*2A\r\n"
    ]


def test_fixed_status_does_not_wait_for_survey_in(monkeypatch, capsys):
    port = FakePort(
        [sentence("PQTMCFGSVIN,OK,2,0,0,-2472446.4619,4828304.1363,3343730.2653")]
    )
    monkeypatch.setattr(lc29h.serial, "Serial", lambda *a, **kw: port)
    monkeypatch.setattr(lc29h, "read_burst", lambda device: next(device.replies))
    assert lc29h.run_receiver(SerialConfig("COM3"), Namespace(operation="status")) == 0
    assert "mode=2" in capsys.readouterr().out
