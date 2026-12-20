"""Import a reviewed StemLab MIDI candidate without adopting its tempo grid."""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path, PurePosixPath, PureWindowsPath

from tunemoves.core.project import MidiEvent, Project, Track
from tunemoves.core.timing import TempoMap, require_int
from tunemoves.midi.files import decode_midi

ORIGIN = "stemlab_transcription"
MAX_EVENTS = 100_000
CHANNEL = {"note_on", "note_off", "control_change", "program_change",
           "pitchwheel", "aftertouch", "polytouch"}
_FIELDS = {"model", "analysis_index", "report_sha256", "midi_sha256", "source_sha256",
           "source_sample_rate", "source_frames", "start_tick"}


def validate_origin(raw: object) -> None:
    if not isinstance(raw, dict) or set(raw) != _FIELDS:
        raise ValueError("Invalid StemLab transcription provenance.")
    for key in ("report_sha256", "midi_sha256", "source_sha256"):
        _digest(raw[key])
    if not isinstance(raw["model"], str) or not re.fullmatch(r"[a-z0-9_]{1,64}", raw["model"]):
        raise ValueError("Invalid StemLab model identifier.")
    require_int(raw["analysis_index"], "analysis index", 0, 1023)
    require_int(raw["source_sample_rate"], "source sample rate", 1, 384_000)
    require_int(raw["source_frames"], "source frames", 1, 2**53 - 1)
    require_int(raw["start_tick"], "placement tick", 0, 2**53 - 1)


def _digest(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("The StemLab result has a missing or invalid SHA-256.")
    return value


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f"{path.name} is empty or exceeds the review size limit.")
    return data


def _json(data: bytes) -> dict:
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError("Expected a StemLab JSON object.")
    return obj


def _local(root: Path, name: object) -> Path:
    if not isinstance(name, str) or not name or chr(92) in name or ":" in name:
        raise ValueError("StemLab artifacts must use relative paths inside the result.")
    path = PurePosixPath(name)
    if path.is_absolute() or PureWindowsPath(name).drive or ".." in path.parts:
        raise ValueError("StemLab artifacts must use relative paths inside the result.")
    result = (root / path).resolve(strict=True)
    if not result.is_relative_to(root) or not result.is_file():
        raise ValueError("StemLab artifact is not a file inside the result.")
    return result


@dataclass(frozen=True)
class Candidate:
    index: int
    model: str
    stem: str
    notes: int
    sha: str


def report_candidates(report: Path) -> tuple[str, list[Candidate]]:
    raw = _read(report, 8 * 1024**2)
    obj = _json(raw)
    if obj.get("schema") != "stemlab.midi-analysis.v1" or obj.get("status") not in {
        "completed", "completed_with_errors",
    }:
        raise ValueError("Choose a completed native StemLab MIDI report.json.")
    rows = obj.get("analyses")
    if not isinstance(rows, list) or len(rows) > 1024:
        raise ValueError("Invalid or oversized StemLab candidate list.")
    result = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("Invalid StemLab candidate entry.")
        count = row.get("note_count")
        if row.get("status") == "completed" and type(count) is int and count > 0:
            result.append(Candidate(index, str(row.get("model", ""))[:64],
                                    str(row.get("source_stem", ""))[:80],
                                    count, _digest(row.get("source_sha256"))))
    if not result:
        raise ValueError("No completed candidate in this report contains notes.")
    return _hash(raw), result


class _IndexedClock:
    """Exact stepped-tempo lookup for the bulk transfer of channel events."""

    def __init__(self, tempo: TempoMap):
        self.ticks = [change.tick for change in tempo.changes]
        self.rates = [Fraction(change.microseconds_per_beat, tempo.ticks_per_beat * 1_000_000)
                      for change in tempo.changes]
        self.seconds = [Fraction(0)]
        for i in range(1, len(self.ticks)):
            self.seconds.append(self.seconds[-1] + (self.ticks[i] - self.ticks[i - 1]) * self.rates[i - 1])

    def to_seconds(self, tick: int) -> Fraction:
        i = bisect_right(self.ticks, tick) - 1
        return self.seconds[i] + (tick - self.ticks[i]) * self.rates[i]

    def to_tick(self, moment: Fraction) -> int:
        i = bisect_right(self.seconds, moment) - 1
        return round(self.ticks[i] + (moment - self.seconds[i]) / self.rates[i])


@dataclass(frozen=True)
class Reviewed:
    performance: Project
    origin: dict
    note_count: int
    extends_source: bool

    def command(self, project: Project, start_tick: int) -> dict:
        require_int(start_tick, "placement tick", 0, 2**53 - 1)
        source_map = _IndexedClock(self.performance.tempo_map)
        destination_map = _IndexedClock(project.tempo_map)
        offset = destination_map.to_seconds(start_tick)
        tracks = []
        for original in self.performance.tracks:
            events = []
            active: dict[tuple[int, int], deque[int]] = {}
            for event in original.events:
                msg = event.message
                kind = msg["type"]
                if event.is_meta or kind not in CHANNEL:
                    continue
                tick = destination_map.to_tick(offset + source_map.to_seconds(event.tick))
                key = (msg.get("channel", 0), msg.get("note", 0))
                if kind == "note_on" and msg["velocity"] > 0:
                    active.setdefault(key, deque()).append(tick)
                elif kind in {"note_on", "note_off"} and active.get(key):
                    tick = max(tick, active[key].popleft() + 1)
                require_int(tick, "transcription event tick", 0, 2**53 - 1)
                events.append(MidiEvent(tick, dict(msg)))
            if events:
                name = f"{self.origin['model']} | {original.name}"[:128]
                tracks.append(Track(name=name, events=sorted(events, key=lambda e: e.tick),
                                    metadata={ORIGIN: dict(self.origin, start_tick=start_tick)}).to_dict())
        return {"type": "import_stemlab_midi", "tracks": tracks}


def review(report: Path, source: Path, index: int, *, expected_report: str | None = None) -> Reviewed:
    require_int(index, "analysis index", 0, 1023)
    report = report.resolve(strict=True)
    root = report.parent
    report_bytes = _read(report, 8 * 1024**2)
    report_sha, candidates = report_candidates(report)
    if report_sha != _hash(report_bytes) or (expected_report is not None and expected_report != report_sha):
        raise ValueError("StemLab report changed. Reload it before reviewing.")
    selected = next((item for item in candidates if item.index == index), None)
    if selected is None:
        raise ValueError("Select an explicit completed candidate with notes.")
    entry = _json(report_bytes)["analyses"][index]
    files = entry.get("files")
    relative = files.get("midi") if isinstance(files, dict) else None
    midi_path = _local(root, relative)
    manifest_path = _local(root, "manifest.json")
    manifest = _json(_read(manifest_path, 8 * 1024**2)).get("files")
    if not isinstance(manifest, list):
        raise ValueError("StemLab file manifest is missing.")
    midi_bytes = _read(midi_path, 4 * 1024**2)
    midi_sha = _hash(midi_bytes)
    for name, data, sha in ((report.name, report_bytes, report_sha),
                            (relative, midi_bytes, midi_sha)):
        rows = [row for row in manifest if isinstance(row, dict) and row.get("path") == name]
        if len(rows) != 1 or rows[0].get("bytes") != len(data) or rows[0].get("sha256") != sha:
            raise ValueError("StemLab report or MIDI does not match its file manifest.")
    with source.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != selected.sha:
            raise ValueError("The selected audio is not the exact source of this candidate.")
    origin = {
        "model": entry.get("model"), "analysis_index": index, "report_sha256": report_sha,
        "midi_sha256": midi_sha, "source_sha256": selected.sha, "start_tick": 0,
        "source_sample_rate": entry.get("sample_rate"), "source_frames": entry.get("source_frames"),
    }
    validate_origin(origin)
    performance = decode_midi(midi_bytes, name=midi_path.name)
    events = [e for track in performance.tracks for e in track.events
              if not e.is_meta and e.message["type"] in CHANNEL]
    if not events or len(events) > MAX_EVENTS or len(performance.tracks) > 128:
        raise ValueError("Candidate is empty or exceeds the 128-track / 100,000-event review limit.")
    note_count = sum(len(track.notes()) for track in performance.tracks)
    if note_count != selected.notes:
        raise ValueError("MIDI note count disagrees with the report; review the native MIDI separately.")
    last = performance.tempo_map.seconds_fraction(max(e.tick for e in events))
    source_length = Fraction(origin["source_frames"], origin["source_sample_rate"])
    if last > min(Fraction(604800), source_length + 10):
        raise ValueError("Candidate extends more than 10 seconds beyond its source or exceeds seven days.")
    return Reviewed(performance, origin, note_count, last > source_length)
