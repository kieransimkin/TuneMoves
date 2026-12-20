"""SoundFont preset selection and portable JSON assignments pinned to asset bytes.

The RIFF reader inventories SF2 preset headers; FluidSynth remains responsible
for decoding/synthesizing the bank. No audio analysis or sample-bank download occurs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import re
import struct

from tunemoves.core.timing import require_int


class InstrumentError(ValueError):
    """The track needs an explicit, supported instrument assignment."""


class MissingInstrumentError(InstrumentError):
    """An instrument assignment or its referenced bank is missing."""


class InstrumentAssetError(InstrumentError):
    """The selected instrument bytes or preset no longer match the assignment."""


def file_sha256(path: Path, *, check=None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            if check is not None:
                check()
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class SoundFontPreset:
    name: str
    bank: int
    program: int

    def to_dict(self) -> dict:
        return asdict(self)


def inspect_soundfont(path: str | Path) -> tuple[SoundFontPreset, ...]:
    """List actual SF2 preset headers, excluding the terminal EOP record.

    Read bounded headers without loading a potentially multi-gigabyte sample
    pool. A valid preset header is not a claim that every sample decodes.
    """
    path = Path(path).expanduser().absolute()
    if not path.is_file():
        raise MissingInstrumentError(f"SoundFont is missing: {path}. Relink it explicitly.")
    size = path.stat().st_size
    try:
        with path.open("rb") as stream:
            header = stream.read(12)
            if (len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"sfbk"
                    or struct.unpack_from("<I", header, 4)[0] + 8 != size):
                raise InstrumentAssetError(f"Not a complete RIFF SoundFont bank: {path}")
            preset_data = None

            def chunks(start: int, end: int):
                position = start
                while position < end:
                    stream.seek(position)
                    chunk_header = stream.read(8)
                    if len(chunk_header) != 8:
                        raise InstrumentAssetError("Truncated SoundFont chunk header.")
                    kind, length = struct.unpack("<4sI", chunk_header)
                    body = position + 8
                    if body + length > end:
                        raise InstrumentAssetError("SoundFont chunk exceeds its container.")
                    yield kind, body, length
                    position = body + length + (length % 2)
                if position != end:
                    raise InstrumentAssetError("Malformed SoundFont chunk alignment.")

            for kind, body, length in chunks(12, size):
                if kind != b"LIST" or length < 4:
                    continue
                stream.seek(body)
                if stream.read(4) != b"pdta":
                    continue
                for subkind, subbody, sublength in chunks(body + 4, body + length):
                    if subkind == b"phdr":
                        if preset_data is not None or not 76 <= sublength <= 38 * 65_536:
                            raise InstrumentAssetError("Invalid SoundFont preset header table.")
                        stream.seek(subbody)
                        preset_data = stream.read(sublength)
            if preset_data is None or len(preset_data) % 38:
                raise InstrumentAssetError("SoundFont lacks a complete preset header table.")
            entries = list(struct.iter_unpack("<20sHHHIII", preset_data))
            if entries[-1][0].split(b"\0", 1)[0] != b"EOP":
                raise InstrumentAssetError("SoundFont preset table lacks its EOP terminator.")
            presets = tuple(SoundFontPreset(name.split(b"\0", 1)[0].decode("latin-1"), bank, program)
                            for name, program, bank, *_ in entries[:-1])
            addresses = [(item.bank, item.program) for item in presets]
            if (len(set(addresses)) != len(addresses)
                    or any(bank > 16_383 or program > 127 for bank, program in addresses)):
                raise InstrumentAssetError("SoundFont has duplicate or unsupported preset addresses.")
            return presets
    except (OSError, struct.error) as exc:
        raise InstrumentAssetError(f"Cannot inspect SoundFont {path}: {exc}") from exc


@dataclass(frozen=True)
class SoundFontInstrument:
    path: Path
    sha256: str
    bank: int = 0
    program: int = 0
    channel: int = 0

    def validate_asset(self) -> SoundFontPreset:
        if not self.path.is_file():
            raise MissingInstrumentError(f"SoundFont is missing: {self.path}. Relink it explicitly.")
        if file_sha256(self.path) != self.sha256:
            raise InstrumentAssetError(
                f"SoundFont content changed: {self.path}. Reassign it to accept the new bytes."
            )
        for preset in inspect_soundfont(self.path):
            if (preset.bank, preset.program) == (self.bank, self.program):
                return preset
        raise InstrumentAssetError(
            f"SoundFont has no bank {self.bank}, program {self.program}: {self.path}. "
            "Select an existing preset; fallback is disabled."
        )

    def to_dict(self) -> dict:
        return {"kind": "soundfont", "schema_version": 1, "path": str(self.path),
                "sha256": self.sha256, "bank": self.bank, "program": self.program,
                "channel": self.channel}

    @classmethod
    def from_dict(cls, data: dict | None, *, verify_asset: bool = True) -> SoundFontInstrument:
        if data is None:
            raise MissingInstrumentError("Track has no instrument. Assign a SoundFont preset first.")
        keys = {"kind", "schema_version", "path", "sha256", "bank", "program", "channel"}
        if not isinstance(data, dict) or set(data) != keys:
            raise InstrumentError("SoundFont assignment requires kind, schema_version, path, sha256, bank, program, channel.")
        if data["kind"] != "soundfont" or type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise InstrumentError("Unsupported instrument kind or schema version.")
        if not isinstance(data["path"], str) or not Path(data["path"]).is_absolute():
            raise InstrumentError("SoundFont assignment path must be absolute; relink moved assets explicitly.")
        if not isinstance(data["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", data["sha256"]):
            raise InstrumentError("SoundFont assignment needs a lowercase SHA-256 digest.")
        result = cls(Path(data["path"]), data["sha256"],
                     require_int(data["bank"], "bank", 0, 16_383),
                     require_int(data["program"], "program", 0, 127),
                     require_int(data["channel"], "channel", 0, 15))
        if verify_asset:
            result.validate_asset()
        return result


def soundfont_instrument(path: str | Path, *, bank: int = 0,
                         program: int = 0, channel: int = 0) -> dict:
    """Create an explicit assignment from the current bytes and a real preset."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise MissingInstrumentError(f"SoundFont is missing: {path}")
    data = {"kind": "soundfont", "schema_version": 1, "path": str(path),
            "sha256": file_sha256(path), "bank": bank, "program": program, "channel": channel}
    return SoundFontInstrument.from_dict(data).to_dict()
