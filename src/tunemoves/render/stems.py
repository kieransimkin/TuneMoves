"""One-pass, sample-aligned contributions to the stereo master."""
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
import shutil
import sys
from typing import BinaryIO

from tunemoves.platform.files import publish_staged_file, write_json_atomic
from tunemoves.platform.temporary import TemporaryDirectory, ordinary_directory
from .project import RenderError, _cancel, render_project
from .stereo_wav import file_size, header

MAX_STEMS = 128
MANIFEST = "mix-stems.json"
MASTER = "master.wav"


def stem_filename(number, kind, label):
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", label).strip("-")[:36].lower()
    return f"{number:03}-{kind}-{slug or 'unnamed'}.wav"


@dataclass(frozen=True)
class StemExport:
    directory: Path
    manifest: Path
    path: Path
    frames: int
    sample_rate: int
    channels: int
    stem_count: int
    clipped_samples: int

    def to_dict(self):
        return {
            "directory": str(self.directory), "manifest": str(self.manifest), "master": str(self.path),
            "sample_rate": self.sample_rate, "frames": self.frames, "channels": self.channels,
            "stem_count": self.stem_count, "clipped_samples": self.clipped_samples,
        }


def _hashed(path, cancelled, *, header=b"", size=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        observed = stream.read(len(header))
        if observed != header:
            raise RenderError("A stem WAV header does not match its expected format.")
        digest.update(observed)
        count = len(observed)
        while block := stream.read(1024 * 1024):
            _cancel(cancelled)
            count += len(block)
            digest.update(block)
    if size is not None and count != size:
        raise RenderError("A stem WAV has an unexpected length.")
    return digest.hexdigest()


@dataclass
class _Stem:
    record: dict
    stream: BinaryIO
    samples: int = 0


class _Capture:
    def __init__(self, folder, cancelled):
        self.folder = folder
        self.cancelled = cancelled
        self.stack = ExitStack()
        self.items = {}

    def prepare(self, routes, rate, frames):
        if not 1 <= len(routes) <= MAX_STEMS:
            raise ValueError(f"Export requires 1 to {MAX_STEMS} audible master paths.")
        self.frames = frames
        self.header = header("float32", rate, frames)
        min_space = len(routes) * file_size("float32", frames) + file_size("pcm16", frames)
        if shutil.disk_usage(self.folder).free < min_space + 64 * 1024**2:
            raise ValueError("Not enough free disk space for the requested mix stems and master.")
        for number, (kind, identity, label) in enumerate(routes, start=1):
            _cancel(self.cancelled)
            name = stem_filename(number, kind, label)
            stream = self.stack.enter_context((self.folder / name).open("xb"))
            stream.write(self.header)
            self.items[kind, identity] = _Stem(
                {"kind": kind, "id": identity, "label": label, "file": name}, stream)

    def write(self, kind, identity, values, *, gain=1.0):
        entry = self.items[kind, identity]
        scale = gain / 32768
        data = array("f", (value * scale for value in values))
        if not all(map(math.isfinite, data)):
            raise RenderError("A mix stem contains a non-finite sample.")
        if sys.byteorder != "little":
            data.byteswap()
        entry.stream.write(data.tobytes())
        entry.samples += len(data)

    def finish(self):
        output = []
        for entry in self.items.values():
            if entry.samples != self.frames * 2:
                raise RenderError("A mix stem does not span the requested master range.")
            path = self.folder / entry.record["file"]
            output.append({**entry.record, "sha256": _hashed(
                path, self.cancelled, header=self.header, size=len(self.header) + self.frames * 8)})
        return output


def export_mix_stems(project, directory, *, sample_rate=48_000, tail_seconds=2.0, section_id=None,
                     cache_dir=None, executable=None, vst_python=None, timeout_seconds=300,
                     master_gain_db=0.0, resampler="linear", cancelled=None):
    """Export direct tracks and audible group/return buses, not isolated source tracks."""
    directory = Path(directory).expanduser().absolute()
    if directory.exists() or directory.is_symlink() or not ordinary_directory(directory.parent):
        raise ValueError("Choose a fresh output folder under an existing ordinary directory.")
    if cache_dir is not None and Path(cache_dir).resolve().is_relative_to(directory.resolve()):
        raise ValueError("Keep the track cache outside the new export directory.")
    _cancel(cancelled)
    with TemporaryDirectory(dir=directory.parent, prefix="tm-stems-") as temp:
        stage = Path(temp)
        capture = _Capture(stage, cancelled)
        with capture.stack:
            result = render_project(
                project, stage / MASTER, sample_rate=sample_rate, tail_seconds=tail_seconds,
                section_id=section_id, cache_dir=cache_dir, executable=executable,
                vst_python=vst_python, timeout_seconds=timeout_seconds, master_gain_db=master_gain_db,
                cancelled=cancelled, resampler=resampler, _stems=capture,
            )
        records = capture.finish()
        if _hashed(stage / MASTER, cancelled) != result.sha256:
            raise RenderError("The reference master changed during stem verification.")
        delta = any(item["kind"] == "master_delta" for item in records)
        write_json_atomic(stage / MANIFEST, {
            "schema_version": 1, "kind": "tunemoves-mix-stems", "project_id": result.project_id,
            "project_revision": result.project_revision, "sample_rate": result.sample_rate,
            "channels": 2, "frames": result.frames,
            "start_sample": result.section_range["start_sample"] if result.section_range else 0,
            "section": result.section_range, "stem_encoding": "ieee_float32", "resampling": result.resampling,
            "master_gain_db": master_gain_db,
            **({"master_gain_keyframes": result.stereo_routing["master_gain_keyframes"]}
               if result.stereo_routing and "master_gain_keyframes" in result.stereo_routing else {}),
            "stem_tap": ("track and bus contributions after master input trim, before the master rack"
                         if delta else "master input after master gain, before PCM clipping"),
            **({"master_delta": "Add to the pre-rack stems at original balance to reconstruct this master before clipping. "
                                 "Do not reuse after changing the stem mix."} if delta else {}),
            "master": {"file": MASTER, "encoding": "pcm16", "sha256": result.sha256,
                       "clipped_samples": result.clipped_samples},
            "stems": records,
        })
        _cancel(cancelled)
        # Reserve without replacing any existing folder. Publish the manifest
        # last; do not interrupt this short commit sequence on cooperative cancellation.
        directory.mkdir(exist_ok=False)
        original = directory.stat()
        for name in [MASTER, *(item["file"] for item in records), MANIFEST]:
            current = directory.lstat()
            if not ordinary_directory(directory) or (current.st_dev, current.st_ino) != (
                original.st_dev, original.st_ino
            ):
                raise RenderError("The output directory changed during publication.")
            publish_staged_file(stage / name, directory / name, False)

    return StemExport(directory, directory / MANIFEST, directory / MASTER, result.frames,
                      result.sample_rate, 2, len(records), result.clipped_samples)
