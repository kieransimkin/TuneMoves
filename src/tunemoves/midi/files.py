"""Standard MIDI File interchange with preserved performance and source data.

Type 0/1 PPQ input is supported. Type 2 independent sequences and SMPTE timing
require an explicit future import mode and are rejected. Export preserves event
semantics, not original byte layout/running status; original bytes stay embedded
in the project. The canonical project tempo/meter maps govern exports.
"""

from __future__ import annotations

import base64
import hashlib
from io import BytesIO
from pathlib import Path

import mido

from tunemoves.core import MAX_MIDI_BYTES, MeterChange, MidiEvent, MidiSource, Project, TempoChange, Track


class UnsupportedMidiError(ValueError):
    """The file needs an import decision which this framework does not implement."""


def _unique_changes(items: list, default, name: str) -> list:
    result = {0: default}
    explicit: dict[int, object] = {}
    for item in items:
        if item.tick in explicit and explicit[item.tick] != item:
            raise UnsupportedMidiError(f"Conflicting {name} messages at tick {item.tick}; resolve the source map first.")
        explicit[item.tick] = item
    result.update(explicit)
    return [result[tick] for tick in sorted(result)]


def _text_encoding(value: str) -> str:
    if value not in {"latin1", "utf-8"}:
        raise ValueError("MIDI text encoding must be latin1 or utf-8.")
    return value


def import_midi(path: str | Path, *, text_encoding: str = "latin1") -> Project:
    text_encoding = _text_encoding(text_encoding)
    path = Path(path)
    if path.stat().st_size > MAX_MIDI_BYTES:
        raise ValueError("MIDI input exceeds the 32 MiB import limit.")
    return decode_midi(path.read_bytes(), name=path.name, text_encoding=text_encoding)


def decode_midi(data: bytes, *, name: str, text_encoding: str = "latin1") -> Project:
    """Decode an already read MIDI snapshot without opening the source again."""
    text_encoding = _text_encoding(text_encoding)
    if len(data) > MAX_MIDI_BYTES:
        raise ValueError("MIDI input exceeds the 32 MiB import limit.")
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Input is not a Standard MIDI File (MThd header missing).")
    header_length = int.from_bytes(data[4:8], "big")
    if header_length < 6 or len(data) < header_length + 8:
        raise ValueError("MIDI header is truncated or invalid.")
    if data[12] & 0x80:
        raise UnsupportedMidiError("SMPTE-timed MIDI is not supported; supply a PPQ Type 0/1 file.")
    file_type = int.from_bytes(data[8:10], "big")
    if file_type not in (0, 1):
        raise UnsupportedMidiError("Only SMF Type 0/1 is supported; Type 2 needs independent-sequence import.")
    try:
        midi = mido.MidiFile(file=BytesIO(data), clip=False, charset=text_encoding)
    except (EOFError, OSError, ValueError, KeyError) as exc:
        raise ValueError(f"Cannot parse MIDI file: {exc}") from exc
    if not midi.tracks:
        raise ValueError("MIDI file has no tracks.")
    if midi.type == 0 and len(midi.tracks) != 1:
        raise ValueError("SMF Type 0 must contain exactly one track.")
    project = Project(title=Path(name).stem, ticks_per_beat=midi.ticks_per_beat)
    tempo = []
    meters = []
    for index, source_track in enumerate(midi.tracks):
        track = Track(name=source_track.name or f"Track {index + 1}")
        tick = 0
        for message in source_track:
            tick += message.time
            payload = message.dict()
            payload.pop("time", None)
            if "data" in payload:
                payload["data"] = list(payload["data"])
            track.events.append(MidiEvent(tick=tick, message=payload, is_meta=message.is_meta))
            if message.type == "set_tempo":
                tempo.append(TempoChange(tick, message.tempo))
            elif message.type == "time_signature":
                meters.append(MeterChange(tick, message.numerator, message.denominator,
                                          message.clocks_per_click, message.notated_32nd_notes_per_beat))
        project.tracks.append(track)
    project.tempo_changes = _unique_changes(tempo, TempoChange(), "tempo")
    project.meter_changes = _unique_changes(meters, MeterChange(), "time-signature")
    project.source_midi = MidiSource(name, hashlib.sha256(data).hexdigest(),
                                     base64.b64encode(data).decode("ascii"), midi.type)
    project.metadata = {"importer": "mido", "source_format": "SMF", "source_midi_type": midi.type,
                        "midi_text_encoding": text_encoding}
    project.validate()
    return project


def export_midi(project: Project, path: str | Path, *, file_type: int = 1,
                overwrite: bool = False, text_encoding: str | None = None) -> Path:
    from tunemoves.platform.files import write_bytes_atomic

    path = Path(path)
    from tunemoves.core.arrangement import protect_audio_source
    protect_audio_source(project, path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"MIDI output already exists: {path}. Use overwrite=True to replace it.")
    if type(file_type) is not int or file_type not in (0, 1):
        raise UnsupportedMidiError("Export supports only SMF Type 0 or Type 1.")
    project.validate()
    groups = [[event for event in track.events
               if event.message["type"] not in {"set_tempo", "time_signature"}]
              for track in project.tracks] or [[]]
    maps = [MidiEvent(change.tick, {"type": "set_tempo", "tempo": change.microseconds_per_beat}, True)
            for change in project.tempo_changes]
    maps.extend(MidiEvent(change.tick, {"type": "time_signature", "numerator": change.numerator,
                                       "denominator": change.denominator, "clocks_per_click": change.clocks_per_click,
                                       "notated_32nd_notes_per_beat": change.notated_32nd_notes_per_beat}, True)
                for change in project.meter_changes)
    groups[0] = maps + groups[0]
    if file_type == 0:
        groups = [[event for group in groups for event in group]]
    encoding = _text_encoding(text_encoding or project.metadata.get("midi_text_encoding", "utf-8"))
    midi = mido.MidiFile(type=file_type, ticks_per_beat=project.ticks_per_beat, charset=encoding)
    for group in groups:
        ordered = sorted(group, key=lambda event: event.tick)
        track = mido.MidiTrack()
        previous = 0
        # A merged file needs one terminator; preserve the longest original tail.
        end_tick = max((event.tick for event in ordered), default=0)
        for event in ordered:
            if event.message["type"] == "end_of_track":
                continue
            track.append(event.to_message(time=event.tick - previous))
            previous = event.tick
        track.append(mido.MetaMessage("end_of_track", time=end_tick - previous))
        midi.tracks.append(track)
    buffer = BytesIO()
    try:
        midi.save(file=buffer)
    except UnicodeEncodeError as error:
        raise ValueError("MIDI text does not fit Latin-1. Export with text_encoding='utf-8' "
                         "or the CLI --text-encoding utf-8 option.") from error
    write_bytes_atomic(path, buffer.getvalue())
    return path
