"""Read-only integrity and original-balance audio checks for TuneMoves stem exports."""
from array import array
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat
import sys

from tunemoves.core.project import MAX_PROJECT_BYTES, _validate_id, _validate_text
from tunemoves.core.sections import Section
from tunemoves.core.timing import require_int
from tunemoves.platform.temporary import ordinary_directory
from .project import _cancel
from .stems import MANIFEST, MASTER, MAX_STEMS, stem_filename
from .stereo_wav import file_size, header

BLOCK_FRAMES = 4096


@dataclass(frozen=True)
class VerifiedStemRoute:
    kind: str
    id: str
    label: str
    file: str
    sha256: str


@dataclass(frozen=True)
class StemVerification:
    directory: str
    project_id: str
    project_revision: int
    sample_rate: int
    frames: int
    start_sample: int
    section: dict | None
    stem_count: int
    master_delta: bool
    clipped_samples: int
    differing_pcm_samples: int
    max_pcm_error_lsb: int
    manifest_sha256: str
    members: tuple[str, ...]
    routes: tuple[VerifiedStemRoute, ...]

    @property
    def within_one_lsb(self):
        return self.max_pcm_error_lsb <= 1

    def to_dict(self):
        result = asdict(self)
        result.pop("routes")
        return {**result, "channels": 2, "integrity_verified": True,
                "within_one_lsb": self.within_one_lsb}


def _file_stamp(info):
    # Windows exposes different ctime semantics through lstat and fstat.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _plain_file(info):
    return stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


@contextmanager
def _member(folder, folder_id, name):
    path = folder / name
    directory = folder.lstat()
    if not ordinary_directory(folder) or (directory.st_dev, directory.st_ino) != folder_id:
        raise ValueError("The export folder changed during verification.")
    info = path.lstat()
    if not _plain_file(info):
        raise ValueError(f"Not an ordinary export file: {name}.")
    stamp = _file_stamp(info)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _plain_file(opened) or _file_stamp(opened) != stamp:
            raise ValueError(f"Export file changed before reading: {name}.")
        yield stream, opened.st_size
        if _file_stamp(os.fstat(stream.fileno())) != stamp or _file_stamp(path.lstat()) != stamp:
            raise ValueError(f"Export file changed during verification: {name}.")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate export manifest field: {key!r}.")
        result[key] = value
    return result


def _invalid(value):
    raise ValueError(f"Non-finite export manifest value: {value}.")


def _float(value):
    number = float(value)
    if not isfinite(number):
        _invalid(value)
    return number


def _sha(record):
    value = record.get("sha256")
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Invalid SHA-256 field in export manifest.")
    return value


def _parse(stream, size):
    if size > MAX_PROJECT_BYTES:
        raise ValueError("The stem manifest exceeds the allowed size.")
    try:
        raw = stream.read(MAX_PROJECT_BYTES + 1)
        if len(raw) != size:
            raise ValueError("The export manifest changed length while reading.")
        data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid, parse_float=_float)
    except RecursionError as exc:
        raise ValueError("The stem manifest is nested too deeply.") from exc
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or data.get("kind") != "tunemoves-mix-stems" or data.get("stem_encoding") != "ieee_float32"
            or type(data.get("channels")) is not int or data["channels"] != 2):
        raise ValueError("Not a supported TuneMoves stereo mix-stem manifest.")
    _validate_id(data.get("project_id"), "Export project ID")
    require_int(data.get("project_revision"), "export project revision", 0)
    rate = require_int(data.get("sample_rate"), "export sample rate", 8000, 384000)
    frames = require_int(data.get("frames"), "export frames", 1)
    start = require_int(data.get("start_sample"), "export start sample", 0)
    file_size("float32", frames)
    if "section" not in data:
        raise ValueError("The manifest does not declare its full or section range.")
    section = data["section"]
    if section is not None:
        fields = {"id", "name", "start_tick", "end_tick", "start_sample", "end_sample"}
        if not isinstance(section, dict) or set(section) != fields:
            raise ValueError("Invalid export section identity.")
        Section.from_dict({key: section[key] for key in fields - {"start_sample", "end_sample"}})
        if (require_int(section["start_sample"], "section start sample", 0) != start
                or require_int(section["end_sample"], "section end sample", 1) != start + frames):
            raise ValueError("The section clock disagrees with its stem range.")
    elif start != 0:
        raise ValueError("A full mix must start at sample zero.")
    master = data.get("master")
    if not isinstance(master, dict) or master.get("file") != MASTER or master.get("encoding") != "pcm16":
        raise ValueError("The manifest has no supported reference master.")
    _sha(master)
    require_int(master.get("clipped_samples"), "master clipped sample count", 0, frames * 2)
    stems = data.get("stems")
    if not isinstance(stems, list) or not 1 <= len(stems) <= MAX_STEMS:
        raise ValueError(f"Expected 1 to {MAX_STEMS} stem records.")
    seen, delta = set(), False
    for index, record in enumerate(stems, 1):
        if not isinstance(record, dict):
            raise ValueError("Invalid stem route record.")
        kind, identity, label = record.get("kind"), record.get("id"), record.get("label")
        if kind not in ("track", "bus", "master_delta"):
            raise ValueError("Unknown mix stem route kind.")
        if kind == "master_delta":
            if identity != "master" or delta or index != len(stems) or index == 1:
                raise ValueError("The master delta must be the unique last route after other stems.")
            delta = True
        else:
            _validate_id(identity, "Stem route ID")
        _validate_text(label, "Stem label", empty=True)
        if (kind, identity) in seen or record.get("file") != stem_filename(index, kind, label):
            raise ValueError("Duplicate route or unexpected stem filename.")
        seen.add((kind, identity))
        _sha(record)
    if delta != ("master_delta" in data):
        raise ValueError("The master-delta declaration disagrees with the routes.")
    return data, rate, frames, start, section, delta, sha256(raw).hexdigest()


def _listing(folder, expected):
    names = set()
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name not in expected:
                raise ValueError(f"Unexpected export folder entry: {entry.name!r}.")
            names.add(entry.name)
    if names != expected:
        raise ValueError(f"Missing export file: {sorted(expected - names)[0]}.")


class _Wav:
    def __init__(self, stream, size, record, encoding, rate, frames):
        self.stream, self.record = stream, record
        expected = header(encoding, rate, frames)
        if size != file_size(encoding, frames) or stream.read(len(expected)) != expected:
            raise ValueError(f"WAV clock, format or length does not match the manifest: {record['file']}.")
        self.hash = sha256(expected)
        self.kind, self.width = ("h", 2) if encoding == "pcm16" else ("f", 4)

    def read(self, samples):
        data = self.stream.read(samples * self.width)
        if len(data) != samples * self.width:
            raise ValueError(f"Truncated stem or master: {self.record['file']}.")
        self.hash.update(data)
        result = array(self.kind)
        result.frombytes(data)
        if sys.byteorder != "little":
            result.byteswap()
        return result

    def finish(self):
        if self.stream.read(1) or self.hash.hexdigest() != self.record["sha256"]:
            raise ValueError(f"WAV bytes do not match the manifest SHA-256: {self.record['file']}.")


def verify_mix_stems(directory, *, cancelled=None):
    """Stream a strict export folder; report integrity and PCM residual separately."""
    folder = Path(directory).expanduser().absolute()
    if not ordinary_directory(folder):
        raise ValueError("Choose an ordinary mix-stem export folder.")
    info = folder.lstat()
    folder_id = info.st_dev, info.st_ino
    def listed(expected):
        _listing(folder, expected)
        final = folder.lstat()
        if not ordinary_directory(folder) or (final.st_dev, final.st_ino) != folder_id:
            raise ValueError("The export folder changed during verification.")

    return _verify_streams(folder, lambda name: _member(folder, folder_id, name), listed, cancelled)


def _verify_streams(source, member, listed, cancelled):
    _cancel(cancelled)
    with member(MANIFEST) as (stream, size):
        data, rate, frames, start, section, delta, manifest_hash = _parse(stream, size)
        records = [data["master"], *data["stems"]]
        expected = {MANIFEST, *(r["file"] for r in records)}
        listed(expected)
        differing = max_error = 0
        with ExitStack() as stack:
            waves = []
            for index, record in enumerate(records):
                _cancel(cancelled)
                stream, size = stack.enter_context(member(record["file"]))
                waves.append(_Wav(stream, size, record, "float32" if index else "pcm16", rate, frames))
            master, *stems = waves
            for offset in range(0, frames, BLOCK_FRAMES):
                _cancel(cancelled)
                n = 2 * min(BLOCK_FRAMES, frames - offset)
                reference = master.read(n)
                totals = array("d", [0]) * n
                for wav in stems:
                    _cancel(cancelled)
                    for index, value in enumerate(wav.read(n)):
                        if not isfinite(value):
                            raise ValueError(f"Non-finite PCM in {wav.record['file']}.")
                        totals[index] += value
                for value, actual in zip(totals, reference, strict=True):
                    reconstructed = max(-32768, min(32767, round(value * 32768)))
                    error = abs(reconstructed - actual)
                    differing += error != 0
                    max_error = max(max_error, error)
            for wav in waves:
                wav.finish()
        listed(expected)
    return StemVerification(str(source), data["project_id"], data["project_revision"], rate, frames, start,
                            section, len(data["stems"]), delta, data["master"]["clipped_samples"], differing,
                            max_error, manifest_hash, tuple(sorted(expected)),
                            tuple(VerifiedStemRoute(*(r[key] for key in ("kind", "id", "label", "file", "sha256")))
                                  for r in data["stems"]))
