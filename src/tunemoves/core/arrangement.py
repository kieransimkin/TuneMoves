"""Non-destructive, source-clock PCM arrangements within schema-1 metadata.

Clips can follow the tempo grid or retain an absolute sample position.
Source frames and fades never stretch with tempo. Loading a project validates records without opening files.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from fractions import Fraction
import math
from pathlib import Path
import re
from uuid import UUID, uuid4

from .timing import require_int
from .wave_source import ENCODINGS, SAMPLE_BYTES, open_source
from tunemoves.instruments.soundfont import file_sha256

AUDIO_KIND = "audio_wav"
CLIPS = "audio_clips"
MAX_WAV_DATA = 0xFFFFFFFF - 44


def _uuid(value, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a UUID string.")
    try:
        if str(UUID(value)) != value:
            raise ValueError()
    except ValueError as exc:
        raise ValueError(f"{label} must be a canonical UUID string.") from exc


def _number(value, label, minimum, maximum):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not minimum <= value <= maximum):
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")


@dataclass(frozen=True, slots=True)
class AudioAsset:
    id: str
    path: str
    sha256: str
    sample_rate: int
    channels: int
    frames: int
    kind: str = AUDIO_KIND
    encoding: str = "pcm16"

    def validate(self):
        _uuid(self.id, "Audio asset ID")
        if self.kind != AUDIO_KIND:
            raise ValueError("Unsupported audio asset kind.")
        if (not isinstance(self.path, str) or not self.path or len(self.path) > 32768
                or "\0" in self.path):
            raise ValueError("Audio asset needs a valid source path.")
        # Do not resolve paths or touch media while loading a project. Windows
        # absolute paths may be stored in a project reopened on another OS.
        from pathlib import PureWindowsPath, PurePosixPath
        if not (PureWindowsPath(self.path).is_absolute() or PurePosixPath(self.path).is_absolute()):
            raise ValueError("Audio source paths must be absolute; relink on another machine.")
        if not isinstance(self.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("Audio asset requires a SHA-256 digest.")
        require_int(self.sample_rate, "source sample rate", 8000, 384000)
        require_int(self.channels, "source channels", 1, 2)
        if self.encoding not in ENCODINGS:
            raise ValueError("Unsupported WAV source encoding.")
        require_int(self.frames, "source frames", 1, MAX_WAV_DATA // (self.channels * SAMPLE_BYTES[self.encoding]))

    def to_dict(self):
        self.validate()
        result = asdict(self)
        if self.encoding == "pcm16":
            result.pop("encoding")  # Existing schema-1 assets keep their byte representation.
        return result

    @classmethod
    def from_dict(cls, data):
        try:
            asset = cls(**data)
        except TypeError as exc:
            raise ValueError("Invalid audio asset fields.") from exc
        asset.validate()
        return asset

    def match_source(self, reader):
        if reader.format.identity() != (self.sample_rate, self.channels, self.frames, self.encoding):
            raise ValueError(f"Audio source format does not match its record: {self.path}")

    def verify_shape(self, path, *, check=None):
        with open_source(path) as reader:
            self.match_source(reader)
            reader.verify_samples(check=check)

    def verify(self, *, check=None):
        path = Path(self.path)
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"Missing audio source: {self.path}. Relink the asset.")
        if file_sha256(path, check=check) != self.sha256:
            raise ValueError(f"Audio source changed: {self.path}. Relink identical bytes or import as a new asset.")
        self.verify_shape(path, check=check)
        return path


def inspect_audio(path: str | Path, *, asset_id: str | None = None,
                  expected_encoding: str | None = None, check=None) -> AudioAsset:
    path = Path(path).expanduser().resolve(strict=True)
    digest = file_sha256(path, check=check)
    try:
        with open_source(path) as reader:
            rate, channels, frames, encoding = reader.format.identity()
            if expected_encoding is not None and encoding != expected_encoding:
                raise ValueError(f"Expected {expected_encoding} WAV, found {encoding}.")
            reader.verify_samples(check=check)
    except ValueError as exc:
        raise ValueError(f"Invalid WAV: {path}: {exc}") from exc
    asset = AudioAsset(asset_id or str(uuid4()), str(path), digest, rate, channels, frames, encoding=encoding)
    asset.validate()
    if file_sha256(path, check=check) != digest:
        raise ValueError(f"Audio source changed while being imported: {path}")
    return asset


@dataclass(frozen=True, slots=True)
class SampleAnchor:
    """Absolute media time as a sample position at a declared clock rate."""
    sample: int
    sample_rate: int

    def __post_init__(self):
        rate = require_int(self.sample_rate, "anchor sample rate", 8000, 384000)
        require_int(self.sample, "anchor sample", 0, 604800 * rate)

    @property
    def seconds(self):
        return Fraction(self.sample, self.sample_rate)

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {"sample", "sample_rate"}:
            raise ValueError("A sample anchor needs a sample and sample_rate.")
        return cls(**raw)


@dataclass(frozen=True, slots=True)
class AudioClip:
    id: str
    asset_id: str
    start_tick: int
    source_start: int
    source_end: int
    fade_in: int = 0
    fade_out: int = 0
    gain_db: float = 0.0
    label: str = "Audio"
    generated_take: dict | None = None
    sample_anchor: SampleAnchor | None = None

    @property
    def frames(self):
        return self.source_end - self.source_start

    def validate(self, asset: AudioAsset):
        _uuid(self.id, "Clip ID")
        _uuid(self.asset_id, "Clip asset ID")
        if self.asset_id != asset.id:
            raise ValueError("Clip asset mismatch.")
        require_int(self.start_tick, "clip start tick", 0, 2**53 - 1)
        if self.sample_anchor is not None and not isinstance(self.sample_anchor, SampleAnchor):
            raise ValueError("Invalid sample anchor.")
        require_int(self.source_start, "source start", 0, asset.frames - 1)
        require_int(self.source_end, "source end (exclusive)", self.source_start + 1, asset.frames)
        require_int(self.fade_in, "fade in source frames", 0, self.frames)
        require_int(self.fade_out, "fade out source frames", 0, self.frames)
        if self.fade_in + self.fade_out > self.frames:
            raise ValueError("Clip fades cannot overlap within one clip.")
        _number(self.gain_db, "clip gain dB", -96, 12)
        if not isinstance(self.label, str) or not self.label.strip() or len(self.label) > 512:
            raise ValueError("Clip label must be nonempty text of at most 512 characters.")

        if self.generated_take is not None:
            from .takes import normalize_origin

            if normalize_origin(self.generated_take)["audio_sha256"] != asset.sha256:
                raise ValueError("Generated clip origin does not match its source.")

    def to_dict(self):
        result = asdict(self)
        if self.generated_take is None:
            result.pop("generated_take")
        if self.sample_anchor is None:
            result.pop("sample_anchor")
        return result

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid audio clip fields.")
        values = dict(data)
        if values.get("sample_anchor") is not None:
            values["sample_anchor"] = SampleAnchor.from_dict(values["sample_anchor"])
        try:
            return cls(**values)
        except TypeError as exc:
            raise ValueError("Invalid audio clip fields.") from exc

    def start_seconds(self, clock):
        return self.sample_anchor.seconds if self.sample_anchor is not None else clock.seconds_fraction(self.start_tick)

    def display_tick(self, clock):
        return clock.to_tick(self.sample_anchor.seconds) if self.sample_anchor is not None else self.start_tick

    def start_sample_at(self, clock, rate):
        if self.sample_anchor is not None:
            return round(self.sample_anchor.seconds * require_int(rate, "sample rate", 8000, 384000))
        return clock.to_samples(self.start_tick, rate)

    def end_seconds(self, clock, asset):
        return self.start_seconds(clock) + Fraction(self.frames, asset.sample_rate)

    def end_sample(self, clock, asset, rate):
        return self.start_sample_at(clock, rate) + round(Fraction(self.frames * rate, asset.sample_rate))


def _edit_clip(project, clip, changes):
    """Apply either coordinate without silently changing the clip's timebase."""
    values = dict(changes)
    clock = project.tempo_map
    if "start_tick" in values:
        require_int(values["start_tick"], "clip start tick", 0, 2**53 - 1)
    if "sample_anchor" in values:
        raw = values["sample_anchor"]
        if raw is not None:
            if "start_tick" in values:
                raise ValueError("Provide a sample anchor or a start tick, not both.")
            anchor = SampleAnchor.from_dict(raw)
            values["sample_anchor"] = anchor
            values["start_tick"] = clock.to_tick(anchor.seconds)
        elif "start_tick" not in values:
            values["start_tick"] = clip.display_tick(clock)
    elif "start_tick" in values and clip.sample_anchor is not None:
        # Legacy beat-coordinate commands keep an already anchored clip pinned.
        tick = values["start_tick"]
        if tick != clip.display_tick(clock):
            rate = clip.sample_anchor.sample_rate
            values["sample_anchor"] = SampleAnchor(clock.to_samples(tick, rate), rate)
    return replace(clip, **values)


def audio_assets(project):
    assets = {}
    for record in project.assets:
        if record.get("kind") != AUDIO_KIND:
            continue
        asset = AudioAsset.from_dict(record)
        if asset.id in assets:
            raise ValueError("Duplicate audio asset ID.")
        assets[asset.id] = asset
    return assets


def protect_audio_source(project, destination):
    target = Path(destination).resolve()
    from .freeze import FrozenTrack

    frozen = [item.asset for track in project.tracks if (item := FrozenTrack.from_track(track))]
    for asset in [*audio_assets(project).values(), *frozen]:
        source = Path(asset.path)
        if source.is_absolute() and source.resolve() == target:
            raise ValueError("Output must not replace an input audio source.")


def track_clips(track):
    records = track.metadata.get(CLIPS, [])
    if not isinstance(records, list):
        raise ValueError("Audio clips must be a list.")
    return [AudioClip.from_dict(record) for record in records]


def validate_arrangement(project):
    from .crossfades import CROSSFADES, validate_crossfades

    assets = audio_assets(project)
    ids = set()
    for track in project.tracks:
        if CLIPS not in track.metadata:
            if CROSSFADES in track.metadata:
                validate_crossfades(track, ())
            continue
        if track.instrument is not None or any(not event.is_meta for event in track.events):
            raise ValueError("Audio tracks cannot also contain MIDI performance or instruments.")
        clips = track_clips(track)
        validate_crossfades(track, clips)
        for clip in clips:
            if clip.id in ids or clip.asset_id not in assets:
                raise ValueError("Duplicate clip ID or missing audio asset reference.")
            clip.validate(assets[clip.asset_id])
            if clip.sample_anchor is not None:
                duration = Fraction(clip.frames, assets[clip.asset_id].sample_rate)
                if clip.sample_anchor.seconds + duration > 604800:
                    raise ValueError("A sample-anchored clip must end within seven days.")
            ids.add(clip.id)


def audio_end_seconds(project):
    assets = audio_assets(project)
    clock = project.tempo_map
    return max((clip.end_seconds(clock, assets[clip.asset_id]) for track in project.tracks
                for clip in track_clips(track)), default=Fraction(0))


def audio_end_sample(project, rate):
    assets = audio_assets(project)
    clock = project.tempo_map
    return max((clip.end_sample(clock, assets[clip.asset_id], rate) for track in project.tracks
                for clip in track_clips(track)), default=0)


def _exact(command, required, optional=()):
    if not required <= command.keys() or command.keys() - required - set(optional):
        raise ValueError("Invalid audio arrangement command fields.")


def apply_arrangement(project, command):
    """Called only on a detached ProjectSession candidate, without file I/O."""
    from .crossfades import Crossfade, forget_clip, project_overlap, store_crossfades, track_crossfades

    kind = command["type"]
    if kind == "relink_audio":
        _exact(command, {"type", "asset_id", "path"})
        asset = audio_assets(project).get(command["asset_id"])
        if asset is None:
            raise ValueError("Unknown audio asset ID.")
        new = replace(asset, path=command["path"])
        new.validate()
        project.assets = [new.to_dict() if item.get("kind") == AUDIO_KIND and item.get("id") == asset.id
                          else item for item in project.assets]
        return
    track = next((t for t in project.tracks if t.id == command.get("track_id")), None)
    if track is None:
        raise ValueError("Unknown audio track ID.")
    clips = track_clips(track)
    if kind in {"set_audio_crossfade", "remove_audio_crossfade"}:
        keys = {"type", "track_id", "outgoing_id", "incoming_id"}
        _exact(command, keys | ({"curve"} if kind == "set_audio_crossfade" else set()))
        pair = command["outgoing_id"], command["incoming_id"]
        rows = track_crossfades(track)
        existing = next((i for i, item in enumerate(rows)
                         if (item.outgoing_id, item.incoming_id) == pair), None)
        if kind == "remove_audio_crossfade":
            if existing is None:
                raise ValueError("No crossfade for that clip pair.")
            rows.pop(existing)
        else:
            item = Crossfade.from_dict({"outgoing_id": pair[0], "incoming_id": pair[1], "curve": command["curve"]})
            by_id = {clip.id: clip for clip in clips}
            if not by_id.keys() >= set(pair):
                raise ValueError("Both crossfade clips must be on this audio track.")
            if project_overlap(project, by_id[pair[0]], by_id[pair[1]], audio_assets(project)) is None:
                raise ValueError("The incoming clip must start inside the outgoing clip and end after it.")
            if existing is None:
                rows.append(item)
            else:
                rows[existing] = item
        store_crossfades(track, rows)
        return
    if kind == "split_audio_clip":
        _exact(command, {"type", "track_id", "clip_id", "split_tick"}, {"right_id"})
        index = next((i for i, clip in enumerate(clips) if clip.id == command["clip_id"]), None)
        if index is None:
            raise ValueError("Unknown audio clip ID.")
        clip = clips[index]
        tick = require_int(command["split_tick"], "split tick", 0, 2**53 - 1)
        if any(row.links(clip.id) for row in track_crossfades(track)):
            raise ValueError("Remove this clip's linked crossfade before splitting it.")
        asset = audio_assets(project)[clip.asset_id]
        clock, rate = project.tempo_map, project.sample_rate
        split_sample = clock.to_samples(tick, rate)
        start, end = clip.start_sample_at(clock, rate), clip.end_sample(clock, asset, rate)
        if not start < split_sample < end:
            raise ValueError("Split inside the clip, leaving at least one output sample on each side.")
        offset = round(Fraction((split_sample - start) * asset.sample_rate, rate))
        if not 0 < offset < clip.frames:
            raise ValueError("Split inside the clip, leaving at least one source frame on each side.")
        if any(round(Fraction(frames * rate, asset.sample_rate)) == 0
               for frames in (offset, clip.frames - offset)):
            raise ValueError("A split piece would be inaudible at the project sample rate.")
        if offset < clip.fade_in or clip.frames - offset < clip.fade_out:
            raise ValueError("Choose a split outside the clip's existing fades.")
        right_id = command.get("right_id", str(uuid4()))
        _uuid(right_id, "Right clip ID")
        cut = clip.source_start + offset
        anchor = SampleAnchor(split_sample, rate) if clip.sample_anchor is not None else None
        clips[index:index + 1] = [replace(clip, source_end=cut, fade_out=0),
                                  replace(clip, id=right_id, start_tick=tick, source_start=cut, fade_in=0,
                                          sample_anchor=anchor)]
        track.metadata[CLIPS] = [item.to_dict() for item in clips]
        return
    if kind == "move_audio_clip":
        _exact(command, {"type", "track_id", "clip_id", "target_track_id"}, {"start_tick", "sample_anchor"})
        target = next((t for t in project.tracks if t.id == command["target_track_id"]), None)
        if target is None or CLIPS not in target.metadata or target is track:
            raise ValueError("Choose a different audio track for this clip.")
        index = next((i for i, c in enumerate(clips) if c.id == command["clip_id"]), None)
        if index is None:
            raise ValueError("Unknown audio clip ID.")
        clip = clips[index]
        moved = _edit_clip(project, clip, {key: command[key] for key in ("start_tick", "sample_anchor")
                                          if key in command})
        asset = audio_assets(project)[clip.asset_id]
        # Legacy takes recorded origin on their initial track. Copy it only
        # when it describes this exact audio; never ascribe it to another clip.
        if moved.generated_take is None:
            from .takes import ORIGIN, normalize_origin

            old = track.metadata.get(ORIGIN)
            if isinstance(old, dict) and old.get("audio_sha256") == asset.sha256:
                moved = replace(moved, generated_take=normalize_origin(old))
        moved.validate(asset)
        if moved.end_seconds(project.tempo_map, asset) > 604800:
            raise ValueError("The moved clip must end within seven days.")
        clips.pop(index)
        forget_clip(track, clip.id)
        track.metadata[CLIPS] = [item.to_dict() for item in clips]
        target.metadata[CLIPS] = [item.to_dict() for item in track_clips(target)] + [moved.to_dict()]
        return
    if kind == "add_audio_clip":
        _exact(command, {"type", "track_id", "clip"}, {"asset"})
        if "asset" in command:
            asset = AudioAsset.from_dict(command["asset"])
            existing = audio_assets(project).get(asset.id)
            if existing is not None and existing != asset:
                raise ValueError("Audio asset ID already has different content.")
            if existing is None:
                project.assets.append(asset.to_dict())
        clips.append(AudioClip.from_dict(command["clip"]))
    else:
        _exact(command, {"type", "track_id", "clip_id"} | ({"changes"} if kind == "update_audio_clip" else set()))
        index = next((i for i, c in enumerate(clips) if c.id == command["clip_id"]), None)
        if index is None:
            raise ValueError("Unknown audio clip ID.")
        if kind == "remove_audio_clip":
            forget_clip(track, clips[index].id)
            clips.pop(index)
        elif kind == "update_audio_clip":
            changes = command["changes"]
            if not isinstance(changes, dict) or not changes or changes.keys() - {
                    "start_tick", "sample_anchor", "source_start", "source_end", "fade_in", "fade_out",
                    "gain_db", "label"}:
                raise ValueError("Invalid clip changes.")
            clips[index] = _edit_clip(project, clips[index], changes)
        else:
            raise ValueError("Unknown audio arrangement command.")
    track.metadata[CLIPS] = [clip.to_dict() for clip in clips]


def import_command(path, track_id, start_tick=0, *, check=None):
    """Explicit native file import; persist only immutable media identity."""
    asset = inspect_audio(path, check=check)
    clip = AudioClip(str(uuid4()), asset.id, start_tick, 0, asset.frames, label=Path(asset.path).name[:512])
    clip.validate(asset)
    return {"type": "add_audio_clip", "track_id": track_id, "asset": asset.to_dict(), "clip": clip.to_dict()}


def import_audio_track(path, start_tick=0, *, cancelled=None):
    """Inspect the file before submitting an atomic new-track edit."""
    from tunemoves.platform.process import ProcessCancelled

    def check():
        if cancelled is not None and cancelled():
            raise ProcessCancelled("Audio import cancelled.")

    check()
    command = import_command(path, str(uuid4()), start_tick, check=check)
    check()
    return {**command, "type": "import_audio_track", "name": Path(path).stem.strip()[:128] or "Audio"}
