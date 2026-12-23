from pyrtcm import calc_crc24q

from rtcm_broadcaster.rtcm import RtcmFramer, message_id

FRAME = bytes.fromhex("d300044ce00080ededd6")


def test_fragments_and_multiple_frames():
    framer = RtcmFramer()
    for byte in FRAME[:-1]:
        assert framer.feed(bytes([byte])) == []
    assert framer.feed(FRAME[-1:] + FRAME) == [FRAME, FRAME]
    assert message_id(FRAME) == 1230


def test_crc_and_resync_with_overlapping_frame():
    framer = RtcmFramer()
    corrupt = FRAME[:-1] + b"\x00"
    wrapped = b"\xd3\x00\x0a" + FRAME + b"\x00\x00\x00"
    assert framer.feed(b"$GPGGA\r\n\xd3\xf0" + corrupt + wrapped) == [FRAME]
    assert framer.crc_errors == 2


def test_embedded_valid_candidate_inside_fragmented_frame():
    framer = RtcmFramer()
    payload = b"\x3e\xd0" + FRAME + b"tail"
    raw = bytes([0xD3, 0, len(payload)]) + payload
    frame = raw + calc_crc24q(raw).to_bytes(3, "big")
    assert framer.feed(frame[:-5]) == []
    assert framer.feed(frame[-5:]) == [frame]


def test_reset_clears_partial_frame():
    framer = RtcmFramer()
    assert framer.feed(FRAME[:6]) == []
    framer.reset()
    assert framer.feed(FRAME[6:] + FRAME) == [FRAME]
