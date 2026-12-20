"""Versioned, portable project data; MIDI events remain the performance authority.

Schema 1 deliberately separates original source bytes from editable events.
Notes are derived views over events so controller, release and unknown metadata
are never discarded just because the first UI cannot edit them yet.
"""

from __future__ import annotations

import base64
from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields
import hashlib
import json
import math
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from .timing import MeterChange, TempoChange, TempoMap, require_int

SCHEMA_VERSION = 1
MAX_PROJECT_BYTES = 64 * 1024 * 1024
MAX_MIDI_BYTES = 32 * 1024 * 1024


def _identity() -> str:
    return str(uuid4())


def _validate_id(value: object, name: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a UUID string.")
    try:
        UUID(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a UUID string.") from exc


def _validate_text(value: object, name: str, *, empty: bool = False) -> None:
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ValueError(f"{name} must be {'a' if empty else 'a non-empty'} string.")
    if len(value) > 65_536:
        raise ValueError(f"{name} is too long.")


def _record(data: object, cls: type, name: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{name} must be an object.")
    extra = data.keys() - {item.name for item in fields(cls)}
    if extra:
        raise ValueError(f"Unknown {name} fields: {', '.join(sorted(extra))}.")
    return deepcopy(data)


def _construct(data: object, cls: type, name: str):
    try:
        return cls(**_record(data, cls, name))
    except TypeError as exc:
        raise ValueError(f"Invalid {name} fields: {exc}") from exc


@dataclass(slots=True)
class MidiEvent:
    """A raw MIDI or meta message at an absolute PPQ tick (not delta time)."""

    tick: int
    message: dict[str, Any]
    is_meta: bool = False

    def to_message(self, *, time: int = 0):
        """Reconstruct a Mido message, preserving SysEx and unknown meta payloads."""
        import mido
        from mido.midifiles.meta import UnknownMetaMessage

        require_int(self.tick, "event tick", 0)
        require_int(time, "MIDI delta", 0, 0x0FFFFFFF)
        if type(self.is_meta) is not bool or not isinstance(self.message, dict):
            raise ValueError("MIDI event needs a boolean is_meta and an object message.")
        values = deepcopy(self.message)
        message_type = values.pop("type", None)
        if not isinstance(message_type, str) or "time" in values:
            raise ValueError("MIDI message requires type; time belongs in the event tick.")
        if message_type == "unknown_meta":
            if not self.is_meta:
                raise ValueError("Unknown meta messages must have is_meta=true.")
            if set(values) != {"type_byte", "data"}:
                raise ValueError("Unknown meta messages require only type_byte and data.")
            require_int(values["type_byte"], "meta type byte", 0, 127)
            if not isinstance(values["data"], (list, tuple)):
                raise ValueError("Unknown meta data must be a byte list.")
            for byte in values["data"]:
                require_int(byte, "meta payload byte", 0, 255)
            return UnknownMetaMessage(time=time, **values)
        cls = mido.MetaMessage if self.is_meta else mido.Message
        try:
            message = cls(message_type, time=time, **values)
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"Invalid MIDI message {message_type!r}: {exc}") from exc
        if message.is_realtime:
            raise ValueError("Realtime wire messages are not supported in a Standard MIDI File.")
        return message

    def validate(self) -> None:
        self.to_message()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class NoteSpan:
    """Derived key-down span; sustain pedal remains a separate performance event."""

    start_tick: int
    end_tick: int
    pitch: int
    velocity: int
    release_velocity: int
    channel: int

    @property
    def duration_ticks(self) -> int:
        return self.end_tick - self.start_tick


@dataclass(slots=True)
class Track:
    name: str = "Track"
    id: str = field(default_factory=_identity)
    events: list[MidiEvent] = field(default_factory=list)
    instrument: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        _validate_id(self.id, "track id")
        _validate_text(self.name, "track name", empty=True)
        if not isinstance(self.events, list):
            raise ValueError("Track events must be a list.")
        previous = -1
        for event in self.events:
            if not isinstance(event, MidiEvent):
                raise ValueError("Each track event must be a MidiEvent.")
            event.validate()
            if event.tick < previous:
                raise ValueError("Track events must be ordered by absolute tick.")
            previous = event.tick
        if self.instrument is not None and not isinstance(self.instrument, dict):
            raise ValueError("Instrument assignment must be an object or null.")
        if not isinstance(self.metadata, dict):
            raise ValueError("Track metadata must be an object.")
        from .spatial import SpatialSettings
        SpatialSettings.from_track(self)
        json.dumps([self.instrument, self.metadata], allow_nan=False)

    def notes(self) -> list[NoteSpan]:
        """Pair repeated same-pitch notes FIFO without altering unmatched events."""
        active: dict[tuple[int, int], deque[MidiEvent]] = defaultdict(deque)
        result: list[NoteSpan] = []
        for event in self.events:
            message = event.message
            message_type = message.get("type")
            if event.is_meta or message_type not in {"note_on", "note_off"}:
                continue
            key = (message.get("channel", 0), message.get("note", 0))
            if message_type == "note_on" and message.get("velocity", 64) > 0:
                active[key].append(event)
            elif active[key]:
                start = active[key].popleft()
                result.append(NoteSpan(
                    start.tick, event.tick, key[1], start.message.get("velocity", 64),
                    message.get("velocity", 64) if message_type == "note_off" else 0, key[0],
                ))
        return sorted(result, key=lambda note: (note.start_tick, note.channel, note.pitch))

    def add_note(self, pitch: int, start_tick: int, duration_ticks: int,
                 *, velocity: int = 96, channel: int = 0, release_velocity: int = 0) -> None:
        require_int(duration_ticks, "duration_ticks", 1)
        on = MidiEvent(start_tick, {"type": "note_on", "note": pitch,
                                   "velocity": velocity, "channel": channel})
        off = MidiEvent(start_tick + duration_ticks, {"type": "note_off", "note": pitch,
                                                     "velocity": release_velocity, "channel": channel})
        on.validate()
        off.validate()
        self.events.extend((on, off))
        self.events.sort(key=lambda event: event.tick)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Track:
        values = _record(data, cls, "track")
        if not {"id", "name", "events"}.issubset(values):
            raise ValueError("A saved track requires id, name and events.")
        if not isinstance(values["events"], list):
            raise ValueError("Track events must be a list.")
        values["events"] = [_construct(event, MidiEvent, "event")
                            for event in values.get("events", [])]
        return cls(**values)


@dataclass(slots=True)
class MidiSource:
    """Original input retained independently of subsequent project edits."""

    filename: str
    sha256: str
    data_base64: str
    smf_type: int

    def bytes(self) -> bytes:
        if not isinstance(self.data_base64, str) or len(self.data_base64) > 4 * ((MAX_MIDI_BYTES + 2) // 3):
            raise ValueError("Original MIDI data is missing or exceeds the 32 MiB limit.")
        try:
            data = base64.b64decode(self.data_base64, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("Original MIDI data is not valid base64.") from exc
        if hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError("Original MIDI hash does not match its embedded bytes.")
        return data

    def validate(self) -> None:
        _validate_text(self.filename, "source MIDI filename")
        require_int(self.smf_type, "source MIDI type", 0, 1)
        self.bytes()


@dataclass(slots=True)
class Project:
    title: str = "Untitled"
    id: str = field(default_factory=_identity)
    schema_version: int = SCHEMA_VERSION
    revision: int = 0
    sample_rate: int = 48_000
    ticks_per_beat: int = 480
    tempo_changes: list[TempoChange] = field(default_factory=lambda: [TempoChange()])
    meter_changes: list[MeterChange] = field(default_factory=lambda: [MeterChange()])
    tracks: list[Track] = field(default_factory=list)
    assets: list[dict[str, Any]] = field(default_factory=list)
    source_midi: MidiSource | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def tempo_map(self) -> TempoMap:
        return TempoMap(self.tempo_changes, self.ticks_per_beat)

    @property
    def midi_duration_ticks(self) -> int:
        return max((event.tick for track in self.tracks for event in track.events), default=0)

    @property
    def duration_ticks(self) -> int:
        from .arrangement import audio_end_seconds
        midi_end = self.midi_duration_ticks
        end = audio_end_seconds(self)
        tick = self.tempo_map.to_tick(end)
        if self.tempo_map.seconds_fraction(tick) < end:
            tick += 1
        return max(midi_end, tick)

    @property
    def duration_seconds(self) -> float:
        from .arrangement import audio_end_seconds
        midi_end = self.midi_duration_ticks
        return float(max(self.tempo_map.seconds_fraction(midi_end), audio_end_seconds(self)))

    def duration_samples(self, sample_rate: int) -> int:
        from .arrangement import audio_end_sample
        midi_end = self.midi_duration_ticks
        return max(self.tempo_map.to_samples(midi_end, sample_rate), audio_end_sample(self, sample_rate))

    def validate(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported project schema {self.schema_version!r}; expected {SCHEMA_VERSION}.")
        _validate_id(self.id, "project id")
        _validate_text(self.title, "project title")
        require_int(self.revision, "project revision", 0)
        require_int(self.sample_rate, "sample_rate", 8_000, 384_000)
        self.tempo_map
        if not isinstance(self.meter_changes, list) or not self.meter_changes or self.meter_changes[0].tick != 0:
            raise ValueError("A meter map must start at tick 0.")
        previous = -1
        for meter in self.meter_changes:
            meter.validate()
            if meter.tick <= previous:
                raise ValueError("Meter changes must have increasing unique ticks.")
            previous = meter.tick
        if not isinstance(self.tracks, list) or not isinstance(self.assets, list):
            raise ValueError("Project tracks and assets must be lists.")
        ids = set()
        for track in self.tracks:
            track.validate()
            if track.id in ids:
                raise ValueError("Track IDs must be unique within a project.")
            ids.add(track.id)
        if not all(isinstance(asset, dict) for asset in self.assets) or not isinstance(self.metadata, dict):
            raise ValueError("Assets and project metadata must contain objects.")
        json.dumps([self.assets, self.metadata], allow_nan=False)
        from .arrangement import validate_arrangement
        validate_arrangement(self)
        from .mix_routing import validate_routing
        validate_routing(self)
        from .freeze import validate_freezes
        validate_freezes(self)
        from .sections import sections
        sections(self)
        if self.source_midi is not None:
            self.source_midi.validate()

    def to_dict(self) -> dict:
        self.validate()
        data = asdict(self)
        data["meter_changes"] = [meter.to_dict() for meter in self.meter_changes]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Project:
        values = _record(data, cls, "project")
        if values.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"Unsupported project schema {values.get('schema_version')!r}.")
        required = {"id", "title", "revision", "sample_rate", "ticks_per_beat",
                    "tempo_changes", "meter_changes", "tracks"}
        if not required.issubset(values):
            raise ValueError(f"Missing project fields: {', '.join(sorted(required - values.keys()))}.")
        for name in ("tempo_changes", "meter_changes", "tracks"):
            if not isinstance(values[name], list):
                raise ValueError(f"Project {name} must be a list.")
        values["tempo_changes"] = [_construct(item, TempoChange, "tempo")
                                   for item in values.get("tempo_changes", [])]
        values["meter_changes"] = [_construct(item, MeterChange, "meter")
                                   for item in values.get("meter_changes", [])]
        values["tracks"] = [Track.from_dict(item) for item in values.get("tracks", [])]
        source = values.get("source_midi")
        if source is not None:
            values["source_midi"] = _construct(source, MidiSource, "MIDI source")
        try:
            project = cls(**values)
            project.validate()
        except (TypeError, AttributeError, KeyError) as exc:
            raise ValueError(f"Invalid project data: {exc}") from exc
        return project


def new_project(title: str = "Untitled", bpm: float = 120) -> Project:
    if isinstance(bpm, bool) or not isinstance(bpm, (int, float)) or not math.isfinite(bpm) or bpm <= 0:
        raise ValueError("BPM must be a finite positive number.")
    tempo = 60_000_000 / bpm
    if not math.isfinite(tempo) or not 1 <= tempo <= 0xFFFFFF:
        raise ValueError("BPM must be representable by the MIDI 24-bit tempo field.")
    project = Project(title=title, tempo_changes=[TempoChange(0, round(tempo))])
    project.validate()
    return project


def load_project(path: str | Path) -> Project:
    """Read schema 1 without executing project content or opening referenced assets."""
    path = Path(path)
    if path.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("Project exceeds the 64 MiB schema-1 document limit.")
    def invalid_constant(value: str):
        raise ValueError(f"Non-finite JSON number {value} is not supported.")
    def unique_object(pairs: list[tuple[str, Any]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r} is not supported.")
            result[key] = value
        return result
    with path.open("r", encoding="utf-8") as stream:
        document = json.load(stream, parse_constant=invalid_constant, object_pairs_hook=unique_object)
    return Project.from_dict(document)


def save_project(project: Project, path: str | Path, *, overwrite: bool = False) -> Path:
    """Atomically save the current revision; persistence never increments revision."""
    from tunemoves.platform.files import write_json_atomic

    path = Path(path)
    from .arrangement import protect_audio_source
    protect_audio_source(project, path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"Project already exists: {path}. Use overwrite=True to replace it.")
    data = project.to_dict()
    if len((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")) > MAX_PROJECT_BYTES:
        raise ValueError("Project exceeds the 64 MiB schema-1 document limit.")
    write_json_atomic(path, data, overwrite=overwrite)
    return path


def create_demo_project() -> Project:
    """An original eight-bar C-minor sketch; no model or external media required."""
    project = new_project("TuneMoves first sketch", bpm=120)
    project.tempo_changes.append(TempoChange(16 * 480, 600_000))
    bass = Track("Bass sketch", events=[MidiEvent(0, {"type": "program_change", "channel": 0, "program": 33})])
    melody = Track("Melody sketch", events=[MidiEvent(0, {"type": "program_change", "channel": 1, "program": 80})])
    for bar, root in enumerate((36, 36, 44, 43, 36, 39, 44, 43)):
        for beat in (0, 1, 2, 3):
            bass.add_note(root, (bar * 4 + beat) * 480, 360, channel=0, velocity=90)
        melody.add_note(root + 24, (bar * 4) * 480, 720, channel=1, velocity=78)
        melody.add_note(root + 31, (bar * 4 + 2) * 480, 720, channel=1, velocity=70)
    bass.events.append(MidiEvent(32 * 480, {"type": "end_of_track"}, True))
    melody.events.append(MidiEvent(32 * 480, {"type": "end_of_track"}, True))
    project.tracks = [bass, melody]
    project.metadata = {"origin": "built-in deterministic composition", "key_hint": "C minor"}
    project.validate()
    return project
