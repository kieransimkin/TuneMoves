"""Read bounded, interleaved mono/stereo samples from ordinary RIFF/WAVE."""
from array import array
from contextlib import contextmanager
from dataclasses import dataclass
import math
from pathlib import Path
import struct
import sys

ENCODINGS = ("pcm16", "pcm24", "float32")
SAMPLE_BYTES = {"pcm16": 2, "pcm24": 3, "float32": 4}
MAX_CHUNKS = 4096
MAX_BLOCK_FRAMES = 1_048_576
_EXTENSIBLE_SUFFIX = bytes.fromhex("00001000800000aa00389b71")
_FORMATS = {(1, 16): "pcm16", (1, 24): "pcm24", (3, 32): "float32"}


@dataclass(frozen=True, slots=True)
class WaveFormat:
    sample_rate: int
    channels: int
    frames: int
    encoding: str
    data_offset: int

    @property
    def frame_bytes(self):
        return self.channels * SAMPLE_BYTES[self.encoding]

    def identity(self):
        return self.sample_rate, self.channels, self.frames, self.encoding


def _exact(stream, size):
    value = stream.read(size)
    if len(value) != size:
        raise ValueError("Truncated WAV header or samples.")
    return value


def _format(raw, length):
    if length < 16:
        raise ValueError("WAV format chunk is incomplete.")
    tag, channels, rate, avg, stride, bits = struct.unpack_from("<HHIIHH", raw)
    if tag == 0xFFFE:
        if length < 40:
            raise ValueError("WAVE_FORMAT_EXTENSIBLE header is incomplete.")
        ext, valid, mask, subtype, suffix = struct.unpack_from("<HHII12s", raw, 16)
        if ext < 22 or ext + 18 > length or suffix != _EXTENSIBLE_SUFFIX or valid not in (0, bits):
            raise ValueError("Unsupported WAV extensible sample layout.")
        if mask and mask.bit_count() != channels:
            raise ValueError("WAV channel mask does not match the channel count.")
        tag = subtype
    encoding = _FORMATS.get((tag, bits))
    if not encoding:
        raise ValueError("WAV input must use 16-bit PCM, 24-bit PCM or 32-bit IEEE float.")
    if channels not in (1, 2) or not 8000 <= rate <= 384000:
        raise ValueError("WAV input must be mono or stereo at 8,000–384,000 Hz.")
    if stride != channels * SAMPLE_BYTES[encoding] or avg != rate * stride:
        raise ValueError("WAV data alignment or byte rate is inconsistent.")
    return rate, channels, encoding, stride


def describe(stream):
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    riff, body_size, wave = struct.unpack("<4sI4s", _exact(stream, 12))
    if riff != b"RIFF" or wave != b"WAVE":
        raise ValueError("Expected a little-endian RIFF WAV (not RF64).")
    if body_size > size - 8:
        raise ValueError("WAV file is truncated (RIFF size exceeds the available bytes).")
    if body_size != size - 8:
        raise ValueError("WAV file has unexpected trailing bytes outside its RIFF container.")
    fmt = data = None
    offset = 12
    chunks = 0
    while offset < size:
        chunks += 1
        if chunks > MAX_CHUNKS or size - offset < 8:
            raise ValueError("WAV chunk table is invalid or exceeds the chunk limit.")
        stream.seek(offset)
        name, length = struct.unpack("<4sI", _exact(stream, 8))
        start = offset + 8
        end = start + length
        if end > size:
            raise ValueError("WAV chunk exceeds its container.")
        if name == b"fmt ":
            if fmt is not None:
                raise ValueError("Duplicate WAV format chunk.")
            fmt = _format(_exact(stream, min(40, length)), length)
        elif name == b"data":
            if data is not None:
                raise ValueError("Multiple WAV audio data chunks are not supported.")
            data = start, length
        # Some otherwise valid PCM writers omit an odd-byte pad at EOF.
        offset = end + (length & 1) if end < size else end
    if fmt is None or data is None:
        raise ValueError("WAV format or audio data chunk is missing.")
    rate, channels, encoding, stride = fmt
    start, length = data
    if length == 0 or length % stride:
        raise ValueError("WAV data must contain whole, nonempty sample frames.")
    return WaveFormat(rate, channels, length // stride, encoding, start)


class ReadWave:
    def __init__(self, stream):
        self.stream = stream
        self.format = describe(stream)

    def _block(self, first, count):
        if not 0 <= first <= self.format.frames or not 0 <= count <= MAX_BLOCK_FRAMES:
            raise ValueError("WAV read is outside the supported sample range.")
        if first + count > self.format.frames:
            raise ValueError("WAV read extends past the source audio.")
        stride = self.format.frame_bytes
        self.stream.seek(self.format.data_offset + first * stride)
        return _exact(self.stream, count * stride)

    def _floats(self, payload):
        values = array("f", payload)
        if sys.byteorder != "little":
            values.byteswap()
        if not all(map(math.isfinite, values)):
            raise ValueError("WAV input contains non-finite floating-point samples.")
        return values

    def verify_samples(self, check=None):
        if self.format.encoding == "float32":
            for first in range(0, self.format.frames, 65536):
                if check is not None:
                    check()
                self._floats(self._block(first, min(65536, self.format.frames - first)))
        else:
            self._block(self.format.frames - 1, 1)

    def mixer_samples(self, first, count):
        """Convert each sample into the mixer's 32768-units-per-full-scale convention."""
        payload = self._block(first, count)
        if self.format.encoding == "float32":
            return array("d", (value * 32768 for value in self._floats(payload)))
        if self.format.encoding == "pcm24":
            return array("d", (int.from_bytes(payload[i:i + 3], "little", signed=True) / 256
                               for i in range(0, len(payload), 3)))
        values = array("h", payload)
        if sys.byteorder != "little":
            values.byteswap()
        return values


@contextmanager
def open_source(path: Path):
    with path.open("rb") as stream:
        yield ReadWave(stream)
