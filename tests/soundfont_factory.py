"""Generate an original tiny SF2 for native qualification; no third-party samples.

The two presets place an authored sine wave on opposite sides of the stereo
field, making wrong preset selection measurable without music-analysis models.
This is test media, never a bundled default instrument.
"""

from array import array
import math
from pathlib import Path
import struct
import sys


def make_soundfont(path: Path) -> Path:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return kind + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)

    def name(text: str) -> bytes:
        return text.encode("ascii").ljust(20, b"\0")

    def info_text(kind: bytes, text: str) -> bytes:
        data = text.encode("ascii") + b"\0"
        return chunk(kind, data + b"\0" * (len(data) % 2))

    def generator(operator: int, amount: int) -> bytes:
        return struct.pack("<HH", operator, amount & 0xFFFF)

    samples = array("h", (round(12_000 * math.sin(2 * math.pi * index / 100))
                           for index in range(800)))
    samples.extend([0] * 46)
    if sys.byteorder != "little":
        samples.byteswap()
    info = chunk(b"LIST", b"INFO" + chunk(b"ifil", struct.pack("<HH", 2, 1))
                 + info_text(b"isng", "EMU8000") + info_text(b"INAM", "TuneMoves original sine")
                 + info_text(b"ICOP", "Original synthetic test signal; GPL-3.0-only"))
    sdta = chunk(b"LIST", b"sdta" + chunk(b"smpl", samples.tobytes()))
    phdr = b"".join(struct.pack("<20sHHHIII", name(label), program, 0, bag, 0, 0, 0)
                    for label, program, bag in [("Sine Left", 0, 0), ("Sine Right", 1, 1), ("EOP", 0, 2)])
    pbag = b"".join(struct.pack("<HH", index, 0) for index in (0, 2, 4))
    pgen = (generator(17, -500) + generator(41, 0)
            + generator(17, 500) + generator(41, 0) + generator(0, 0))
    inst = struct.pack("<20sH", name("Original sine"), 0) + struct.pack("<20sH", name("EOI"), 1)
    ibag = struct.pack("<HHHH", 0, 0, 4, 0)
    igen = (generator(38, -1200) + generator(54, 1) + generator(58, 69)
            + generator(53, 0) + generator(0, 0))
    shdr = (struct.pack("<20sIIIIIBbHH", name("Sine"), 0, 800, 0, 800, 44_100, 69, 0, 0, 1)
            + struct.pack("<20sIIIIIBbHH", name("EOS"), 800, 800, 800, 800, 44_100, 0, 0, 0, 1))
    pdta = chunk(b"LIST", b"pdta" + chunk(b"phdr", phdr) + chunk(b"pbag", pbag)
                 + chunk(b"pmod", b"\0" * 10) + chunk(b"pgen", pgen) + chunk(b"inst", inst)
                 + chunk(b"ibag", ibag) + chunk(b"imod", b"\0" * 10) + chunk(b"igen", igen)
                 + chunk(b"shdr", shdr))
    path.write_bytes(chunk(b"RIFF", b"sfbk" + info + sdta + pdta))
    return path
