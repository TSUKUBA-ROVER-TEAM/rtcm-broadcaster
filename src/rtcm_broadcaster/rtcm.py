from pyrtcm import calc_crc24q

PREAMBLE = b"\xd3"


def message_id(frame: bytes) -> int:
    return (frame[3] << 4) | (frame[4] >> 4)


class RtcmFramer:
    def __init__(self) -> None:
        self._buffer = bytearray()
        self.crc_errors = 0

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, data: bytes) -> list[bytes]:
        self._buffer.extend(data)
        frames = []
        offset = 0
        while (start := self._buffer.find(PREAMBLE, offset)) != -1:
            offset = start
            if len(self._buffer) - start < 3:
                break
            flags = self._buffer[start + 1]
            length = ((flags & 3) << 8) | self._buffer[start + 2]
            if flags & 0xFC or length < 2:
                offset += 1
                continue
            end = start + length + 6
            if end > len(self._buffer):
                # An incomplete candidate may contain any byte sequence. Keep it
                # until its declared length allows CRC validation.
                break
            frame = bytes(self._buffer[start:end])
            if calc_crc24q(frame):
                self.crc_errors += 1
                offset += 1
                continue
            frames.append(frame)
            offset = end
        else:
            offset = len(self._buffer)
        del self._buffer[:offset]
        return frames
