"""Stereo WAV output from the unquantized mixer accumulator."""
from array import array
from dataclasses import dataclass
from math import isfinite, log10
from pathlib import Path
import struct
import sys
from typing import BinaryIO

from tunemoves.core.wave_source import ENCODINGS, SAMPLE_BYTES
from .fluidsynth import RenderError

__all__ = ["ENCODINGS", "StereoSignal", "StereoWriter", "file_size", "header", "verify_stereo"]


def _stride(encoding):
    if encoding not in ENCODINGS:
        raise ValueError("Choose pcm16, pcm24 or float32 for stereo WAV.")
    return SAMPLE_BYTES[encoding] * 2


def file_size(encoding, frames):
    extra = 58 if encoding == "float32" else 44
    size = _stride(encoding) * frames + extra
    if frames < 1 or size - 8 > 0xFFFFFFFF:
        raise ValueError(f"The requested range exceeds the size limit for {encoding} RIFF WAV.")
    return size


def header(encoding, rate, frames):
    size = file_size(encoding, frames)
    stride = _stride(encoding)
    if encoding == "float32":
        # WAVE_FORMAT_IEEE_FLOAT, non-PCM includes an 18-byte fmt and a fact chunk.
        return struct.pack("<4sI4s4sIHHIIHHH4sII4sI", b"RIFF", size - 8, b"WAVE",
                           b"fmt ", 18, 3, 2, rate, rate * stride, stride, 32, 0,
                           b"fact", 4, frames, b"data", frames * stride)
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", size - 8, b"WAVE", b"fmt ",
                       16, 1, 2, rate, rate * stride, stride, stride * 4, b"data", frames * stride)


@dataclass(frozen=True, slots=True)
class StereoSignal:
    clipped_samples: int = 0
    over_full_scale_samples: int = 0
    peak_dbfs: float | None = None

    def to_dict(self):
        return {"over_full_scale_samples": self.over_full_scale_samples, "peak_dbfs": self.peak_dbfs}


class StereoWriter:
    """Write bounded blocks from mixer units (32768 units at full scale)."""

    def __init__(self, stream: BinaryIO, encoding, rate, frames):
        stream.write(header(encoding, rate, frames))
        self.stream = stream
        self.encoding = encoding
        self.remaining = frames * 2
        self.clipped = self.over = 0
        self.peak = 0.0

    def write(self, values, *, gain=1.0):
        if len(values) % 2 or len(values) > self.remaining:
            raise RenderError("Stereo encoder received an unexpected number of samples.")
        self.remaining -= len(values)
        # Preserve the multiplication and rounding order of the old PCM16 mixer.
        normalized = array("d", (value * gain for value in values)) if gain != 1.0 else values
        if not all(map(isfinite, normalized)):
            raise RenderError("The stereo mix contains non-finite samples.")
        if not normalized:
            return
        low, high = min(normalized), max(normalized)
        self.peak = max(self.peak, abs(low), abs(high))
        if low < -32768 or high > 32768:
            self.over += sum(abs(value) > 32768 for value in normalized)
        if self.encoding == "float32":
            data = array("f", (value / 32768 for value in normalized))
            if not all(map(isfinite, data)):
                raise RenderError("The stereo mix exceeds the float WAV sample range.")
        else:
            was_16 = self.encoding == "pcm16"
            bound = 32768 if was_16 else 8388608
            scale = 1 if was_16 else 256
            integers = array("h" if was_16 else "i")
            for value in normalized:
                integer = round(value * scale)
                if not -bound <= integer < bound:
                    self.clipped += 1
                    integer = max(-bound, min(bound - 1, integer))
                integers.append(integer)
            if not was_16:
                # Pack 24-bit two's complement without relying on native integer endianness.
                packed = bytearray(3 * len(integers))
                for i, integer in enumerate(integers):
                    j = 3 * i
                    packed[j] = integer & 255
                    packed[j + 1] = (integer >> 8) & 255
                    packed[j + 2] = (integer >> 16) & 255
                self.stream.write(packed)
                return
            data = integers
        if sys.byteorder != "little":
            data.byteswap()
        self.stream.write(data.tobytes())

    def finish(self):
        if self.remaining:
            raise RenderError("The stereo encoder did not receive all expected samples.")
        peak = 20 * (log10(self.peak) - log10(32768)) if self.peak else None
        return StereoSignal(self.clipped, self.over, peak)


def verify_stereo(path: Path, encoding, rate, frames, cancel):
    """Validate TuneMoves' own canonical WAV header, all data and exact length."""
    expected = header(encoding, rate, frames)
    remaining = _stride(encoding) * frames
    with path.open("rb") as stream:
        if stream.read(len(expected)) != expected:
            raise RenderError("The rendered WAV header does not match the requested stereo format.")
        while remaining:
            cancel()
            size = min(remaining, 65536)
            block = stream.read(size)
            if len(block) != size:
                raise RenderError("The rendered stereo WAV is truncated.")
            if encoding == "float32" and not all(isfinite(value) for (value,) in struct.iter_unpack("<f", block)):
                raise RenderError("The rendered stereo WAV contains non-finite samples.")
            remaining -= size
        if stream.read(1):
            raise RenderError("The rendered stereo WAV has unexpected trailing bytes.")
