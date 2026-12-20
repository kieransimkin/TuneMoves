"""Self-contained, validated TuneMoves archives that never execute instruments."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import wave
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from .arrangement import AUDIO_KIND, AudioAsset
from .freeze import FROZEN, FrozenTrack, performance_signature
from .project import MAX_PROJECT_BYTES, Project, save_project
from tunemoves.instruments.soundfont import SoundFontInstrument, inspect_soundfont
from tunemoves.instruments.vst3 import VST3Instrument
from tunemoves.platform.files import publish_staged_file
from tunemoves.platform.process import ProcessCancelled
from tunemoves.platform.temporary import TemporaryDirectory, ordinary_directory

SCHEMA = "tunemoves.bundle.v1"
PREFIX = "/__tunemoves_bundle__/"
MAX_ENTRIES = 4096
MAX_MANIFEST = 2 * 1024**2
MAX_PAYLOAD = 64 * 1024**3
BUFFER = 1024**2


@dataclass(frozen=True)
class BundleResult:
    path: Path
    project_path: Path | None
    files: int
    media_bytes: int
    external: tuple[dict, ...]

    def to_dict(self):
        return {"path": str(self.path), "project": str(self.project_path) if self.project_path else None,
                "files": self.files, "media_bytes": self.media_bytes,
                "external_instruments": list(self.external)}


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise ProcessCancelled("Project bundle operation cancelled.")


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + chr(10)).encode("utf-8")


def _json_read(payload):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("Duplicate project bundle JSON key.")
        return result

    def invalid(value):
        raise ValueError(f"Non-finite project bundle value: {value}.")

    try:
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except RecursionError as exc:
        raise ValueError("Project bundle JSON is nested too deeply.") from exc
    if not isinstance(data, dict):
        raise ValueError("Project bundle JSON must be an object.")
    return data


def _keys(data, names):
    if not isinstance(data, dict) or set(data) != set(names.split()):
        raise ValueError("Invalid project bundle record.")


def _sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid project bundle media fingerprint.")
    return value


def _audio_entry(asset):
    return f"media/{_sha(asset.sha256)}.wav"


def _external_name(track_id, kind):
    suffix = "sf2" if kind == "soundfont" else "vst3"
    identifier = hashlib.sha256(track_id.encode("utf-8")).hexdigest()
    return f"external/{identifier}.{suffix}"


def _instrument(item, path):
    if item.get("kind") == "soundfont":
        return SoundFontInstrument.from_dict({**item, "path": str(path)}, verify_asset=False)
    if item.get("kind") == "vst3":
        return VST3Instrument.from_dict({**item, "path": str(path)}, verify_asset=False)
    raise ValueError("Project bundles support SoundFont and VST3 instrument records only.")


def _check_pcm(asset, path):
    # Byte identity is checked while streaming; verify shape without hashing
    # the whole source a second time or allocating its media in memory.
    try:
        with wave.open(str(path), "rb") as reader:
            actual = (reader.getframerate(), reader.getnchannels(), reader.getnframes(),
                      reader.getsampwidth(), reader.getcomptype())
            if actual != (asset.sample_rate, asset.channels, asset.frames, 2, "NONE"):
                raise ValueError("Audio source format does not match the project bundle.")
            reader.setpos(asset.frames - 1)
            if len(reader.readframes(1)) != 2 * asset.channels:
                raise ValueError("Audio source is truncated.")
    except (wave.Error, EOFError) as error:
        raise ValueError(f"Project media is not a valid PCM WAV: {path.name}") from error


def _check_bank(instrument):
    if not any((preset.bank, preset.program) == (instrument.bank, instrument.program)
               for preset in inspect_soundfont(instrument.path)):
        raise ValueError("The bundled SoundFont no longer contains the assigned preset.")


def _frozen_current(project):
    return {track.id for track in project.tracks
            if (frozen := FrozenTrack.from_track(track))
            and frozen.signature == performance_signature(project, track)}


def _refresh_current(project, current):
    for track in project.tracks:
        if track.id in current:
            frozen = FrozenTrack.from_track(track)
            track.metadata[FROZEN] = replace(frozen, signature=performance_signature(project, track)).to_dict()


def _copy_verified(reader, writer, size, digest, cancelled):
    hashed = hashlib.sha256()
    remaining = size
    while remaining:
        _check(cancelled)
        data = reader.read(min(BUFFER, remaining))
        if not data:
            raise ValueError("A project bundle file is truncated.")
        hashed.update(data)
        if writer is not None:
            writer.write(data)
        remaining -= len(data)
    if reader.read(1) or hashed.hexdigest() != digest:
        raise ValueError("A project bundle source changed or its content fingerprint does not match.")


def _destination(value, suffix=None):
    value = Path(value).expanduser().absolute()
    if suffix and value.suffix.lower() != suffix:
        raise ValueError(f"Choose a {suffix} destination.")
    if value.exists() or value.is_symlink():
        raise FileExistsError(f"Choose a new destination; bundles never overwrite existing files: {value}")
    parent = value.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("Choose an existing destination parent folder.")
    return parent / value.name


def pack_bundle(project, destination, *, include_soundfonts=False, cancelled=None):
    if type(include_soundfonts) is not bool:
        raise ValueError("SoundFont inclusion must be explicitly true or false.")
    dest = _destination(destination, ".zip")
    project = Project.from_dict(project.to_dict())
    current = _frozen_current(project)
    media = {}
    external = []

    def queue(name, path, digest):
        _check(cancelled)
        path = Path(path).resolve(strict=True)
        if not path.is_file():
            raise ValueError("Only regular audio and SoundFont files can be bundled.")
        size = path.stat().st_size
        if not 0 < size <= MAX_PAYLOAD:
            raise ValueError("A portable media file is empty or exceeds the bundle limit.")
        prior = media.get(name)
        if prior is not None and prior[0] != path:
            with path.open("rb") as stream:
                _copy_verified(stream, None, size, digest, cancelled)
            if prior[1] != size:
                raise ValueError("Two references with the same identity disagree on media size.")
        media[name] = (path, size, digest)

    def adapt(asset):
        _check(cancelled)
        source = Path(asset.path).resolve(strict=True)
        _check_pcm(asset, source)
        name = _audio_entry(asset)
        queue(name, source, asset.sha256)
        return replace(asset, path=PREFIX + name)

    project.assets = [
        adapt(AudioAsset.from_dict(item)).to_dict() if item.get("kind") == AUDIO_KIND else item
        for item in project.assets
    ]
    for track in project.tracks:
        _check(cancelled)
        if track.instrument is not None:
            item = track.instrument
            kind = item.get("kind")
            digest = _sha(item.get("sha256"))
            if include_soundfonts and kind == "soundfont":
                native = _instrument(item, item["path"])
                _check_bank(native)
                name = f"banks/{digest}.sf2"
                queue(name, native.path, digest)
            else:
                name = _external_name(track.id, kind)
                _instrument(item, dest.parent / name)
                external.append({"track_id": track.id, "kind": kind})
            track.instrument = {**item, "path": PREFIX + name}
        frozen = FrozenTrack.from_track(track)
        if frozen:
            track.metadata[FROZEN] = replace(frozen, asset=adapt(frozen.asset)).to_dict()
    _refresh_current(project, current)
    score = _json_bytes(project.to_dict())
    total = sum(row[1] for row in media.values())
    if len(score) > MAX_PROJECT_BYTES or len(media) > MAX_ENTRIES - 2 or total > MAX_PAYLOAD:
        raise ValueError("Project or media exceeds the portable bundle limits.")
    if shutil.disk_usage(dest.parent).free < total + len(score) + 32 * 1024**2:
        raise ValueError("Not enough free space to create the bundle.")
    manifest = {
        "schema": SCHEMA, "project_bytes": len(score), "project_sha256": hashlib.sha256(score).hexdigest(),
        "files": [{"name": name, "bytes": size, "sha256": digest}
                  for name, (_, size, digest) in sorted(media.items())],
    }
    with TemporaryDirectory(dir=dest.parent, prefix="tm-pack-") as folder:
        temporary = Path(folder) / "bundle.zip"
        with ZipFile(temporary, "x", compression=ZIP_STORED, allowZip64=True) as archive:
            archive.writestr("bundle.json", _json_bytes(manifest))
            archive.writestr("project.json", score)
            for name, (path, size, digest) in sorted(media.items()):
                with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as target:
                    _copy_verified(source, target, size, digest, cancelled)
        _check(cancelled)
        publish_staged_file(temporary, dest, False)
    return BundleResult(dest, None, len(media), total, tuple(external))


def _references(project, target, verify_in=None):
    current = _frozen_current(project)
    names = set()
    external = []

    def adapt(asset):
        name = _audio_entry(asset)
        if asset.path != PREFIX + name:
            raise ValueError("Bundle audio does not use its pinned portable reference.")
        names.add(name)
        if verify_in is not None:
            _check_pcm(asset, verify_in / name)
        return replace(asset, path=str(target / name))

    project.assets = [
        adapt(AudioAsset.from_dict(item)).to_dict() if item.get("kind") == AUDIO_KIND else item
        for item in project.assets
    ]
    for track in project.tracks:
        if track.instrument is not None:
            item = track.instrument
            kind = item.get("kind")
            digest = _sha(item.get("sha256"))
            bank = f"banks/{digest}.sf2"
            outside = _external_name(track.id, kind)
            if kind == "soundfont" and item.get("path") == PREFIX + bank:
                name = bank
                names.add(name)
                if verify_in is not None:
                    _check_bank(_instrument(item, verify_in / name))
            elif item.get("path") == PREFIX + outside:
                name = outside
                external.append({"track_id": track.id, "kind": kind})
            else:
                raise ValueError("Bundle instrument path does not match a supported portable reference.")
            _instrument(item, target / name)
            track.instrument = {**item, "path": str(target / name)}
        frozen = FrozenTrack.from_track(track)
        if frozen:
            track.metadata[FROZEN] = replace(frozen, asset=adapt(frozen.asset)).to_dict()
    _refresh_current(project, current)
    project.validate()
    return names, tuple(external)


def _preflight_zip(stream):
    """Bound the central directory before ZipFile constructs its member list."""
    stream.seek(0, 2)
    size = stream.tell()
    if size < 22 or size > MAX_PAYLOAD + MAX_PROJECT_BYTES + 8 * 1024**2:
        raise ValueError("Invalid or oversized TuneMoves bundle ZIP.")
    stream.seek(-22, 2)
    signature, disk, directory_disk, own, count, central_size, offset, comment = struct.unpack(
        "<4s4H2IH", stream.read(22)
    )
    if signature != b"PK\x05\x06" or disk or directory_disk or own != count or comment:
        raise ValueError("Use the original single-file TuneMoves bundle.")
    directory_end = size - 22
    if size >= 42:
        stream.seek(-42, 2)
        magic, locator_disk, zip64_at, disks = struct.unpack("<4sIQI", stream.read(20))
        if magic == b"PK\x06\x07":
            if locator_disk or disks != 1 or zip64_at + 56 != size - 42:
                raise ValueError("Invalid TuneMoves ZIP64 locator.")
            stream.seek(zip64_at)
            signature, extra, _, _, disk, directory_disk, own, count, central_size, offset = struct.unpack(
                "<4sQ2H2I4Q", stream.read(56)
            )
            if signature != b"PK\x06\x06" or extra != 44 or disk or directory_disk or own != count:
                raise ValueError("Invalid TuneMoves ZIP64 directory.")
            directory_end = zip64_at
    if not 2 <= count <= MAX_ENTRIES or central_size > 4 * 1024**2 or offset + central_size != directory_end:
        raise ValueError("Invalid or excessive project bundle directory.")


@contextmanager
def _open_bundle(source):
    try:
        with source.open("rb") as stream:
            _preflight_zip(stream)
            with ZipFile(stream, "r") as archive:
                yield _bundle_index(archive, source)
    except (BadZipFile, struct.error) as error:
        raise ValueError("Invalid or damaged TuneMoves bundle ZIP.") from error


def _bundle_index(archive, source):
    infos = archive.infolist()
    available = {item.filename: item for item in infos}
    if len(infos) != len(available) or not 2 <= len(infos) <= MAX_ENTRIES:
        raise ValueError("Project bundle contains duplicate or excessive entries.")
    if any(item.compress_type != ZIP_STORED or item.flag_bits & 1 or item.is_dir() for item in infos):
        raise ValueError("Use the original unencrypted, uncompressed TuneMoves bundle.")
    if {"bundle.json", "project.json"} - available.keys():
        raise ValueError("This ZIP is not a TuneMoves project bundle.")
    if not 0 < available["bundle.json"].file_size <= MAX_MANIFEST:
        raise ValueError("Invalid bundle manifest size.")
    record = _json_read(archive.read("bundle.json"))
    _keys(record, "schema project_bytes project_sha256 files")
    if record["schema"] != SCHEMA or type(record["project_bytes"]) is not int:
        raise ValueError("Unsupported TuneMoves bundle schema.")
    score_size = available["project.json"].file_size
    if not 0 < score_size <= MAX_PROJECT_BYTES or score_size != record["project_bytes"]:
        raise ValueError("Invalid bundle project size.")
    score = archive.read("project.json")
    if hashlib.sha256(score).hexdigest() != _sha(record["project_sha256"]):
        raise ValueError("Bundle project checksum doesn't match its manifest.")
    rows = record["files"]
    if not isinstance(rows, list) or len(rows) != len(infos) - 2:
        raise ValueError("Bundle media listing doesn't match the ZIP entries.")
    media = {}
    for row in rows:
        _keys(row, "name bytes sha256")
        name, size, digest = row["name"], row["bytes"], _sha(row["sha256"])
        if (name not in (f"media/{digest}.wav", f"banks/{digest}.sf2")
                or name in media or name not in available or type(size) is not int
                or size <= 0 or available[name].file_size != size):
            raise ValueError("Bundle entry does not match its declared media identity or size.")
        media[name] = (size, digest)
    total = sum(size for size, _ in media.values())
    if total > MAX_PAYLOAD:
        raise ValueError("Bundle media exceeds the 64 GiB safety limit.")
    # Validate references before reading or writing any media.
    parsed = Project.from_dict(_json_read(score))
    names, external = _references(Project.from_dict(parsed.to_dict()), source.parent)
    if names != set(media):
        raise ValueError("The project references and bundle media listing do not match.")
    return archive, parsed, media, total, external


def verify_bundle(source, *, cancelled=None):
    source = Path(source).expanduser().resolve(strict=True)
    with _open_bundle(source) as (archive, _, media, total, external):
        for name, (size, digest) in media.items():
            with archive.open(name) as stream:
                _copy_verified(stream, None, size, digest, cancelled)
    return BundleResult(source, None, len(media), total, external)


def restore_bundle(source, destination, *, cancelled=None):
    source = Path(source).expanduser().resolve(strict=True)
    dest = _destination(destination)
    with (_open_bundle(source) as (archive, project, media, total, _),
          TemporaryDirectory(dir=dest.parent, prefix="tm-restore-") as folder):
        stage = Path(folder)
        if shutil.disk_usage(stage).free < total + MAX_PROJECT_BYTES + 32 * 1024**2:
            raise ValueError("Not enough free space to restore the bundle.")
        roots = sorted({PurePosixPath(name).parts[0] for name in media})
        for root in roots:
            (stage / root).mkdir()
        for name, (size, digest) in media.items():
            with archive.open(name) as reader, (stage / name).open("xb") as writer:
                _copy_verified(reader, writer, size, digest, cancelled)
        _, external = _references(project, dest, verify_in=stage)
        final_score = dest / "project.tunemoves.json"
        staged_score = save_project(project, stage / final_score.name)
        _check(cancelled)
        dest.mkdir(exist_ok=False)
        # All members have already been validated. Publish the normal project
        # last so a disrupted restore cannot be mistaken for a runnable score.
        for root in roots:
            (dest / root).mkdir()
        for name in media:
            _check(cancelled)
            if not ordinary_directory(dest) or not ordinary_directory((dest / name).parent):
                raise ValueError("Restore destination changed during publication.")
            publish_staged_file(stage / name, dest / name, False)
        _check(cancelled)
        if not ordinary_directory(dest):
            raise ValueError("Restore destination changed during publication.")
        publish_staged_file(staged_score, final_score, False)
    return BundleResult(dest, final_score, len(media), total, external)
