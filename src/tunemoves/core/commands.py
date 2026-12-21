"""Transactional musical edits over schema-1 raw MIDI events.

Note IDs are ``note:<on index>:<off index>`` in one track at one revision.
They are derived FIFO pairs, not persisted identities. Every command must carry
the revision from which its selection was obtained. Unmatched events, controller
messages and original source bytes survive edits; ambiguous same-key overlaps
are rejected instead of silently changing another note's release.
"""

from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict, dataclass
import heapq
import json
import math
from threading import RLock
from typing import Any
from uuid import uuid4

from .project import MAX_PROJECT_BYTES, MidiEvent, Project, Track, _validate_id, _validate_text
from .timing import TempoChange, require_int

DEFAULT_HISTORY_BYTES = 64 * 1024 * 1024
_NOTE_FIELDS = {"start_tick", "end_tick", "pitch", "velocity", "release_velocity", "channel"}
_CHANNEL_MESSAGES = {"note_on", "note_off", "polytouch", "control_change",
                     "program_change", "aftertouch", "pitchwheel"}


class CommandError(ValueError):
    """An edit cannot be represented safely; the session remains unchanged."""


class RevisionConflictError(CommandError):
    """A command refers to an older or different session revision."""

    def __init__(self, expected: int, actual: int):
        self.expected_revision = expected
        self.actual_revision = actual
        super().__init__(f"Stale project revision {expected}; current revision is {actual}. "
                         "Refresh the snapshot and note selection before editing.")


class HistoryUnavailableError(CommandError):
    """No retained state is available in the requested history direction."""


@dataclass(frozen=True, slots=True)
class _Pair:
    on_index: int
    off_index: int
    on: MidiEvent
    off: MidiEvent

    @property
    def identity(self) -> tuple[int, int]:
        return id(self.on), id(self.off)

    def to_dict(self) -> dict[str, int | str]:
        return {
            "id": f"note:{self.on_index}:{self.off_index}",
            "start_tick": self.on.tick, "end_tick": self.off.tick,
            "pitch": self.on.message.get("note", 0),
            "velocity": self.on.message.get("velocity", 64),
            "release_velocity": (self.off.message.get("velocity", 64)
                                 if self.off.message["type"] == "note_off" else 0),
            "channel": self.on.message.get("channel", 0),
        }


def _pairs(track: Track) -> list[_Pair]:
    active: dict[tuple[int, int], deque[tuple[int, MidiEvent]]] = defaultdict(deque)
    result = []
    for index, event in enumerate(track.events):
        kind = event.message.get("type")
        if event.is_meta or kind not in {"note_on", "note_off"}:
            continue
        key = (event.message.get("channel", 0), event.message.get("note", 0))
        if kind == "note_on" and event.message.get("velocity", 64) > 0:
            active[key].append((index, event))
        elif active[key]:
            on_index, on = active[key].popleft()
            result.append(_Pair(on_index, index, on, event))
    return sorted(result, key=lambda pair: (pair.on.tick, pair.on.message.get("channel", 0),
                                           pair.on.message.get("note", 0), pair.on_index))


def editable_notes(track: Track) -> list[dict[str, int | str]]:
    """Return detached FIFO note views, including imported zero-duration notes.

    Use these IDs only with the revision of the enclosing project snapshot.
    Unpaired raw messages remain in the project and are not invented into notes.
    """
    track.validate()
    return [pair.to_dict() for pair in _pairs(track)]


def _shape(value: Any, required: set[str], optional: set[str] | None = None,
           *, name: str = "command") -> dict:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise CommandError(f"{name} must be an object with string keys.")
    missing, extra = required - value.keys(), value.keys() - required - (optional or set())
    if missing or extra:
        detail = []
        if missing:
            detail.append("missing " + ", ".join(sorted(missing)))
        if extra:
            detail.append("unknown " + ", ".join(sorted(extra)))
        raise CommandError(f"Invalid {name} fields: {'; '.join(detail)}.")
    return value


def _json_value(value: Any) -> None:
    """Accept only finite JSON values, not arbitrary Python objects or tuples."""
    if value is None or type(value) in {str, bool, int}:
        return
    if type(value) is float and math.isfinite(value):
        return
    if isinstance(value, list):
        for item in value:
            _json_value(item)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for item in value.values():
            _json_value(item)
        return
    raise CommandError("Command values must be finite JSON data with string object keys.")


def _track(project: Project, track_id: Any) -> Track:
    _validate_id(track_id, "track_id")
    for track in project.tracks:
        if track.id == track_id:
            return track
    raise CommandError(f"No track with id {track_id!r} exists in this project.")


def _pair(track: Track, note_id: Any) -> _Pair:
    if isinstance(note_id, str):
        for pair in _pairs(track):
            if pair.to_dict()["id"] == note_id:
                return pair
    raise CommandError(f"Note {note_id!r} is not a paired note in track {track.id}; refresh the selection.")


def mixer_settings(track: Track) -> dict[str, float | bool]:
    """Read canonical mixer defaults without modifying project metadata."""
    values = _shape(track.metadata.get("mixer", {}), set(), {"gain_db", "mute", "solo"},
                    name="track mixer")
    gain = values.get("gain_db", 0.0)
    if (isinstance(gain, bool) or not isinstance(gain, (int, float))
            or not math.isfinite(gain) or not -96 <= gain <= 12):
        raise CommandError("gain_db must be a finite number from -96 through 12.")
    mute, solo = values.get("mute", False), values.get("solo", False)
    if type(mute) is not bool or type(solo) is not bool:
        raise CommandError("mute and solo must be booleans.")
    return {"gain_db": float(gain), "mute": mute, "solo": solo}


def _note_values(values: dict, *, allow_zero: bool = False) -> None:
    for name, minimum, maximum in (("start_tick", 0, None), ("end_tick", 0, None),
                                    ("pitch", 0, 127), ("velocity", 1, 127),
                                    ("release_velocity", 0, 127), ("channel", 0, 15)):
        require_int(values[name], name, minimum, maximum)
    if values["end_tick"] < values["start_tick"] + (0 if allow_zero else 1):
        raise CommandError("A note must end after its start tick.")


def _write_pair(pair: _Pair, values: dict) -> None:
    pair.on.tick, pair.off.tick = values["start_tick"], values["end_tick"]
    for event in (pair.on, pair.off):
        event.message["note"] = values["pitch"]
        event.message["channel"] = values["channel"]
    pair.on.message["velocity"] = values["velocity"]
    if pair.off.message["type"] == "note_on" and values["release_velocity"]:
        pair.off.message["type"] = "note_off"
    pair.off.message["velocity"] = values["release_velocity"]


def _finish_notes(track: Track, intended: list[_Pair], changed: set[int]) -> None:
    """Stably order changed notes without rematching other raw MIDI events.

    Equal-tick ordering is a small topological sort: untouched events retain
    their order, FIFO starts/releases agree, and a reattack follows its previous
    release. Imported zero-duration notes retain on-before-own-off semantics.
    """
    positions = {id(event): index for index, event in enumerate(track.events)}
    max_tick = max((event.tick for event in track.events), default=0)
    for event in track.events:
        if event.message["type"] == "end_of_track":
            event.tick = max(event.tick, max_tick)
            changed.add(id(event))
    groups: dict[int, list[MidiEvent]] = defaultdict(list)
    edges: dict[int, set[int]] = defaultdict(set)

    def before(left: MidiEvent, right: MidiEvent) -> None:
        if left is not right and left.tick == right.tick:
            edges[id(left)].add(id(right))

    for event in track.events:
        groups[event.tick].append(event)
    keys: dict[tuple[int, int], list[_Pair]] = defaultdict(list)
    for pair in intended:
        key = (pair.on.message.get("channel", 0), pair.on.message.get("note", 0))
        keys[key].append(pair)
        if pair.on.tick == pair.off.tick:
            before(pair.on, pair.off)
    for pairs in keys.values():
        pairs.sort(key=lambda pair: (pair.on.tick, pair.off.tick, positions[id(pair.on)]))
        for left, right in zip(pairs, pairs[1:]):
            if left.off.tick > right.off.tick:
                raise CommandError("This edit creates nested same-pitch/channel notes that FIFO MIDI "
                                   "cannot preserve. Separate their pitches, channels or timing.")
            before(left.on, right.on)
            before(left.off, right.off)
            before(left.off, right.on)
    ordered = []
    for tick in sorted(groups):
        events = groups[tick]
        untouched = [event for event in events if id(event) not in changed]
        for left, right in zip(untouched, untouched[1:]):
            before(left, right)
        endings = [event for event in events if event.message["type"] == "end_of_track"]
        for ending in endings:
            for event in events:
                if event.message["type"] != "end_of_track":
                    before(event, ending)
        for left, right in zip(endings, endings[1:]):
            before(left, right)
        lookup = {id(event): event for event in events}
        incoming = dict.fromkeys(lookup, 0)
        for event in events:
            for target in edges[id(event)]:
                incoming[target] += 1
        ready = [(positions[identity], identity) for identity, count in incoming.items() if not count]
        heapq.heapify(ready)
        emitted = 0
        while ready:
            _, identity = heapq.heappop(ready)
            ordered.append(lookup[identity])
            emitted += 1
            for target in edges[identity]:
                incoming[target] -= 1
                if not incoming[target]:
                    heapq.heappush(ready, (positions[target], target))
        if emitted != len(events):
            raise CommandError("The edit conflicts with existing simultaneous MIDI event order. "
                               "Choose a different note boundary or channel.")
    track.events = ordered
    if {pair.identity for pair in _pairs(track)} != {pair.identity for pair in intended}:
        raise CommandError("This edit would rematch another note or unmatched MIDI event. "
                           "Choose a different pitch, channel or timing.")


def _selection(project: Project, value: Any) -> list[tuple[Track, _Pair]]:
    if not isinstance(value, list) or not value:
        raise CommandError("selection must be a non-empty list of track_id/note_id objects.")
    result, seen = [], set()
    pairs_by_track = {}
    for item in value:
        _shape(item, {"track_id", "note_id"}, name="selection item")
        track = _track(project, item["track_id"])
        if track.id not in pairs_by_track:
            pairs_by_track[track.id] = {pair.to_dict()["id"]: pair for pair in _pairs(track)}
        note_id = item["note_id"]
        pair = pairs_by_track[track.id].get(note_id) if isinstance(note_id, str) else None
        if pair is None:
            raise CommandError(f"Note {note_id!r} is not a paired note; refresh the selection.")
        identity = (track.id, pair.identity)
        if identity in seen:
            raise CommandError("selection cannot contain the same note twice.")
        seen.add(identity)
        result.append((track, pair))
    return result


def _rename(track: Track, name: Any) -> None:
    _validate_text(name, "track name", empty=True)
    track.name = name
    for event in track.events:
        if event.is_meta and event.message["type"] == "track_name":
            event.message["name"] = name
            return
    track.events.insert(0, MidiEvent(0, {"type": "track_name", "name": name}, True))


def _duplicate_track(project: Project, track: Track, command) -> None:
    from .arrangement import CLIPS, track_clips
    from .crossfades import Crossfade, store_crossfades, track_crossfades
    from .freeze import FROZEN

    new_id = command.get("new_track_id", str(uuid4()))
    _validate_id(new_id, "new_track_id")
    if any(item.id == new_id for item in project.tracks):
        raise CommandError("Choose a new track ID for the duplicate.")

    duplicate = deepcopy(track)
    duplicate.id = new_id
    _rename(duplicate, command.get("name", f"{(track.name or 'Track')[:250]} copy"))
    # The original render/print remains attached only to its original track.
    duplicate.metadata.pop(FROZEN, None)
    # Neither the desktop mixer nor external MIDI playback should begin sounding
    # a new copy on the existing instrument/output without an explicit edit.
    duplicate.metadata["mixer"] = {**mixer_settings(track), "mute": True, "solo": False}
    if CLIPS in duplicate.metadata:
        copies = {}
        for clip in track_clips(track):
            copies[clip.id] = {**clip.to_dict(), "id": str(uuid4())}
        duplicate.metadata[CLIPS] = list(copies.values())
        store_crossfades(duplicate, (
            Crossfade(copies[link.outgoing_id]["id"], copies[link.incoming_id]["id"], link.curve)
            for link in track_crossfades(track)
        ))
    index = next(i for i, item in enumerate(project.tracks) if item.id == track.id)
    project.tracks.insert(index + 1, duplicate)


def _split_channels(project: Project, track: Track) -> None:
    channels: dict[int, list[tuple[int, MidiEvent]]] = defaultdict(list)
    retained = []
    for index, event in enumerate(track.events):
        if not event.is_meta and event.message["type"] in _CHANNEL_MESSAGES:
            channels[event.message.get("channel", 0)].append((index, event))
        else:
            retained.append(event)
    if not channels:
        raise CommandError("Track has no channel messages to split.")
    children = []
    for channel in sorted(channels):
        source = channels[channel]
        child = Track(name=f"{track.name or 'Track'} - channel {channel + 1}",
                      events=[event for _, event in source],
                      metadata=deepcopy(track.metadata), instrument=deepcopy(track.instrument))
        if child.instrument is not None:
            if child.instrument.get("kind") == "soundfont":
                child.instrument["channel"] = channel
            else:
                # Unknown instrument routing is not safe to infer or replicate.
                child.instrument = None
        provenance = {"source_track_id": track.id, "source_revision": project.revision,
                      "channel": channel, "source_event_indices": [index for index, _ in source]}
        if "channel_split" in child.metadata:
            provenance["previous"] = child.metadata["channel_split"]
        child.metadata["channel_split"] = provenance
        _rename(child, child.name)
        children.append(child)
    index = next(index for index, item in enumerate(project.tracks) if item.id == track.id)
    track.events = retained
    project.tracks[index + 1:index + 1] = children


def _execute(project: Project, command: dict) -> None:
    kind = command.get("type")
    if not isinstance(kind, str):
        raise CommandError("A command requires a string type discriminator.")
    if kind in {"add_audio_clip", "update_audio_clip", "remove_audio_clip", "move_audio_clip", "relink_audio",
                "split_audio_clip", "set_audio_crossfade", "remove_audio_crossfade"}:
        from .arrangement import apply_arrangement
        apply_arrangement(project, command)
    elif kind in {"import_audio_track", "import_recorded_audio"}:
        from .arrangement import AudioAsset, AudioClip, apply_arrangement, audio_assets

        _shape(command, {"type", "track_id", "name", "asset", "clip"})
        asset = AudioAsset.from_dict(command["asset"])
        clip = AudioClip.from_dict(command["clip"])
        if any(track.id == command["track_id"] for track in project.tracks):
            raise CommandError("Choose a new audio track ID.")
        locked_take = kind == "import_recorded_audio" and clip.sample_anchor is not None
        if (asset.id in audio_assets(project) or clip.asset_id != asset.id
                or clip.generated_take is not None
                or (not locked_take and (clip.source_start != 0 or clip.source_end != asset.frames))):
            raise CommandError("Audio import must reference a new full-length WAV; only a sample-locked recording may be trimmed.")
        if kind == "import_recorded_audio" and asset.encoding != "pcm16":
            raise CommandError("A recording must use PCM16 capture audio.")
        if clip.end_seconds(project.tempo_map, asset) > 604800:
            raise CommandError("The audio clip must end within seven days of project time.")
        _execute(project, {"type": "add_audio_track", "name": command["name"], "track_id": command["track_id"]})
        apply_arrangement(project, {"type": "add_audio_clip", "track_id": command["track_id"],
                                    "asset": command["asset"], "clip": command["clip"]})
        if kind == "import_recorded_audio":
            _track(project, command["track_id"]).metadata["recorded_audio"] = {
                "sample_rate": asset.sample_rate, "channels": asset.channels, "frames": asset.frames,
            }
    elif kind == "build_take_comp":
        from .arrangement import apply_arrangement
        from .take_comp import DEFAULT_EDGE_MS, plan_comp

        _shape(command, {"type", "track_id", "name", "picks"}, {"edge_ms"})
        if any(track.id == command["track_id"] for track in project.tracks):
            raise CommandError("Choose a new track for the comp.")
        placements = plan_comp(project, command["picks"], command.get("edge_ms", DEFAULT_EDGE_MS))
        _execute(project, {"type": "add_audio_track", "name": command["name"], "track_id": command["track_id"]})
        for candidate, clip in placements:
            apply_arrangement(project, {"type": "add_audio_clip", "track_id": command["track_id"],
                                        "clip": clip.to_dict()})
        _track(project, command["track_id"]).metadata["take_comp"] = [
            {**candidate.pick(), "comp_clip_id": clip.id, "source_sha256": candidate.asset.sha256}
            for candidate, clip in placements
        ]
    elif kind in {"freeze_track", "thaw_track", "relink_frozen"}:
        from .freeze import FROZEN, FrozenTrack, eligible, performance_signature

        _shape(command, {"type", "track_id"} | ({"record"} if kind != "thaw_track" else set()))
        track = _track(project, command["track_id"])
        original = FrozenTrack.from_track(track)
        if kind == "thaw_track":
            if original is None:
                raise CommandError("This track is not frozen.")
            del track.metadata[FROZEN]
        else:
            record = FrozenTrack.from_dict(command["record"])
            if kind == "freeze_track":
                eligible(track)
                if (record.signature != performance_signature(project, track)
                        or record.asset.sample_rate != project.sample_rate):
                    raise CommandError("The instrument print no longer matches this score revision.")
            else:
                from dataclasses import replace

                if original is None or replace(record, asset=replace(
                    record.asset, path=original.asset.path
                )) != original:
                    raise CommandError("A frozen print can only relink to identical audio.")
            track.metadata[FROZEN] = record.to_dict()
    elif kind in {"insert_bars", "remove_empty_bars"}:
        from .insert_bars import insert_bars

        insert_bars(project, command)
    elif kind == "clear_section_contents":
        from .section_clear import clear_section_contents

        clear_section_contents(project, command)
    elif kind in {"duplicate_section", "move_section_contents"}:
        from .section_copy import edit_section_contents

        edit_section_contents(project, command)
    elif kind in {"set_section", "remove_section"}:
        from .sections import edit_sections

        edit_sections(project, command)
    elif kind == "apply_note_patch":
        from .note_patch import apply_note_patch

        apply_note_patch(project, command)
    elif kind == "import_stemlab_midi":
        from tunemoves.integrations.stemlab_midi import CHANNEL, MAX_EVENTS, ORIGIN, validate_origin

        _shape(command, {"type", "tracks"})
        rows = command["tracks"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
            raise CommandError("Select one bounded StemLab MIDI candidate.")
        tracks = [Track.from_dict(row) for row in rows]
        ids = {row.id for row in project.tracks}
        count = sum(len(track.events) for track in tracks)
        if not 1 <= count <= MAX_EVENTS or not any(track.notes() for track in tracks):
            raise CommandError("A transcription must contain reviewed MIDI notes.")
        origin = tracks[0].metadata.get(ORIGIN)
        validate_origin(origin)
        for track in tracks:
            if (track.id in ids or track.instrument is not None or track.metadata != {ORIGIN: origin}
                    or not track.events or any(event.is_meta or event.message["type"] not in CHANNEL
                                               or event.tick < origin["start_tick"]
                                               for event in track.events)):
                raise CommandError("StemLab imports must use new, unassigned channel MIDI tracks.")
            ids.add(track.id)
        project.tracks.extend(tracks)
    elif kind == "import_recorded_midi":
        from tunemoves.midi.recording import MAX_EVENTS, _CHANNEL

        _shape(command, {"type", "track"})
        track = Track.from_dict(command["track"])
        if (track.instrument is not None or set(track.metadata) != {"midi_capture"}
                or not 1 <= len(track.events) <= MAX_EVENTS * 2 + 32
                or any(event.is_meta or event.message["type"] not in _CHANNEL for event in track.events)):
            raise CommandError("A recorded take must contain only channel MIDI in a new unassigned track.")
        if any(row.id == track.id for row in project.tracks):
            raise CommandError("Recorded MIDI must use a unique new track.")
        project.tracks.append(track)
    elif kind in {"add_mix_bus", "set_mix_bus", "remove_mix_bus"}:
        from .mix_routing import apply_bus

        apply_bus(project, command)
    elif kind == "batch_mix_automation":
        from .mix_batch import apply_automation_batch

        apply_automation_batch(project, command)
    elif kind == "set_mix_automation":
        from .mix_routing import apply_automation

        apply_automation(project, command)
    elif kind == "set_master_inserts":
        from .inserts import MASTER_INSERTS, insert_chain

        _shape(command, {"type", "inserts"})
        items = insert_chain(command["inserts"])
        if items:
            project.metadata[MASTER_INSERTS] = [item.to_dict() for item in items]
        else:
            project.metadata.pop(MASTER_INSERTS, None)
    elif kind == "set_track_strip":
        from .mix_routing import STRIP, StereoStrip

        _shape(command, {"type", "track_id", "strip"}, {"levels"})
        track = _track(project, command["track_id"])
        settings = command["strip"]
        if isinstance(settings, dict):
            existing = StereoStrip.from_track(track)
            settings = dict(settings)
            if existing.balance_keyframes and "balance_keyframes" not in settings:
                settings["balance_keyframes"] = existing.to_dict()["balance_keyframes"]
            for field in ("inserts", "sends"):
                items = getattr(existing, field)
                if items and field not in settings:
                    settings[field] = [item.to_dict() for item in items]
        strip = StereoStrip.from_dict(settings)
        if strip.active or strip.inserts or strip.sends:
            track.metadata[STRIP] = strip.to_dict()
        else:
            track.metadata.pop(STRIP, None)
        if "levels" in command:
            levels = command["levels"]
            if not isinstance(levels, dict) or not levels or levels.keys() - {"gain_db", "mute", "solo"}:
                raise CommandError("Invalid track level fields.")
            _execute(project, {"type": "set_mixer", "track_id": track.id, **levels})
    elif kind == "import_generated_take":
        from .arrangement import AudioAsset, AudioClip, apply_arrangement, audio_assets
        from .takes import ORIGIN, normalize_origin

        _shape(command, {"type", "name", "track_id", "asset", "clip", "origin"})
        if any(track.id == command["track_id"] for track in project.tracks):
            raise CommandError("Generated take must use a new track ID.")
        origin = normalize_origin(command["origin"])
        asset = AudioAsset.from_dict(command["asset"])
        clip = AudioClip.from_dict(command["clip"])
        if asset.id in audio_assets(project):
            raise CommandError("Generated take must use a new audio asset ID.")
        if (asset.sha256 != origin["audio_sha256"] or clip.asset_id != asset.id
                or clip.source_start != 0 or clip.source_end != asset.frames or asset.encoding != "pcm16"):
            raise CommandError("Generated take origin and full-length source do not match.")
        _execute(project, {"type": "add_track", "name": command["name"], "track_id": command["track_id"]})
        apply_arrangement(project, {"type": "add_audio_clip", "track_id": command["track_id"],
                                    "asset": command["asset"],
                                    "clip": {**clip.to_dict(), "generated_take": origin}})
        _track(project, command["track_id"]).metadata[ORIGIN] = origin
    elif kind == "set_spatial":
        from .spatial import SPATIAL, SpatialSettings
        _shape(command, {"type", "track_id", "spatial"})
        track = _track(project, command["track_id"])
        track.metadata[SPATIAL] = SpatialSettings.from_dict(command["spatial"]).to_dict()
    elif kind == "add_audio_track":
        from .arrangement import CLIPS

        _shape(command, {"type", "name"}, {"track_id"})
        track_id = command.get("track_id", str(uuid4()))
        _execute(project, {"type": "add_track", "name": command["name"], "track_id": track_id})
        _track(project, track_id).metadata[CLIPS] = []
    elif kind == "add_track":
        _shape(command, {"type", "name"}, {"track_id", "index"})
        track = Track(name=command["name"])
        if "track_id" in command:
            track.id = command["track_id"]
        _rename(track, command["name"])
        index = require_int(command.get("index", len(project.tracks)), "index", 0, len(project.tracks))
        project.tracks.insert(index, track)
    elif kind == "duplicate_track":
        _shape(command, {"type", "track_id"}, {"new_track_id", "name"})
        _duplicate_track(project, _track(project, command["track_id"]), command)
    elif kind == "move_track":
        _shape(command, {"type", "track_id", "index"})
        track = _track(project, command["track_id"])
        index = require_int(command["index"], "destination index", 0, len(project.tracks) - 1)
        project.tracks.remove(track)
        project.tracks.insert(index, track)
    elif kind in {"rename_track", "remove_track", "assign_instrument", "set_mixer", "split_track_channels"}:
        required = {"type", "track_id"}
        if kind == "rename_track":
            required.add("name")
        if kind == "assign_instrument":
            required.add("instrument")
        _shape(command, required, {"gain_db", "mute", "solo"} if kind == "set_mixer" else set())
        track = _track(project, command["track_id"])
        if kind == "rename_track":
            _rename(track, command["name"])
        elif kind == "remove_track":
            project.tracks.remove(track)
        elif kind == "assign_instrument":
            value = command["instrument"]
            if value is not None and not isinstance(value, dict):
                raise CommandError("instrument must be an object or null.")
            if isinstance(value, dict) and value.get("kind") == "soundfont":
                from tunemoves.instruments import SoundFontInstrument
                SoundFontInstrument.from_dict(value, verify_asset=False)
            if isinstance(value, dict) and value.get("kind") == "vst3":
                from tunemoves.instruments.vst3 import VST3Instrument
                VST3Instrument.from_dict(value, verify_asset=False)
            track.instrument = deepcopy(value)
        elif kind == "set_mixer":
            updates = {key: command[key] for key in ("gain_db", "mute", "solo") if key in command}
            if not updates:
                raise CommandError("set_mixer requires at least one of gain_db, mute or solo.")
            track.metadata["mixer"] = {**mixer_settings(track), **updates}
            track.metadata["mixer"] = mixer_settings(track)
        else:
            _split_channels(project, track)
    elif kind in {"add_note", "update_note", "delete_note"}:
        if kind == "add_note":
            _shape(command, {"type", "track_id", "start_tick", "end_tick", "pitch"},
                   {"velocity", "release_velocity", "channel"})
        else:
            _shape(command, {"type", "track_id", "note_id"}
                   | ({"changes"} if kind == "update_note" else set()))
        track = _track(project, command["track_id"])
        intended = _pairs(track)
        if kind == "add_note":
            values = {"velocity": 96, "release_velocity": 0, "channel": 0,
                      **{key: value for key, value in command.items() if key in _NOTE_FIELDS}}
            _note_values(values)
            on = MidiEvent(values["start_tick"], {"type": "note_on", "note": values["pitch"],
                           "velocity": values["velocity"], "channel": values["channel"]})
            off = MidiEvent(values["end_tick"], {"type": "note_off", "note": values["pitch"],
                            "velocity": values["release_velocity"], "channel": values["channel"]})
            pair = _Pair(len(track.events), len(track.events) + 1, on, off)
            intended.append(pair)
            track.events.extend((on, off))
        else:
            pair = _pair(track, command["note_id"])
            if kind == "delete_note":
                track.events = [event for event in track.events if id(event) not in pair.identity]
                intended = [item for item in intended if item.identity != pair.identity]
            else:
                changes = _shape(command["changes"], set(), _NOTE_FIELDS, name="note changes")
                if not changes:
                    raise CommandError("update_note changes cannot be empty.")
                values = {**pair.to_dict(), **changes}
                _note_values(values, allow_zero=not ({"start_tick", "end_tick"} & changes.keys()))
                _write_pair(pair, values)
        _finish_notes(track, intended, set(pair.identity))
    elif kind in {"transpose", "quantize"}:
        _shape(command, {"type", "selection", "semitones" if kind == "transpose" else "grid_ticks"},
               {"mode"} if kind == "quantize" else set())
        selection = _selection(project, command["selection"])
        if kind == "transpose":
            semitones = require_int(command["semitones"], "semitones", -127, 127)
        else:
            grid = require_int(command["grid_ticks"], "grid_ticks", 1)
            mode = command.get("mode", "start")
            if mode not in {"start", "both"}:
                raise CommandError("quantize mode must be 'start' or 'both'.")
        affected = {track.id: (track, _pairs(track), set()) for track, _ in selection}
        for track, pair in selection:
            values = pair.to_dict()
            if kind == "transpose":
                values["pitch"] += semitones
            else:
                # Exact integer nearest-grid rounding, with ties forward.
                start = ((2 * pair.on.tick + grid) // (2 * grid)) * grid
                end = (start + pair.off.tick - pair.on.tick if mode == "start" else
                       max(start + grid, ((2 * pair.off.tick + grid) // (2 * grid)) * grid))
                values.update(start_tick=start, end_tick=end)
            _note_values(values, allow_zero=True)
            _write_pair(pair, values)
            affected[track.id][2].update(pair.identity)
        for track, intended, changed in affected.values():
            _finish_notes(track, intended, changed)
    elif kind == "apply_reviewed_beat_grid":
        from .beat_grid import apply_grid
        _shape(command, {"type", "track_id", "clip_id", "source_sha256", "source_samples",
                         "detector", "report_sha256"},
               {"project_beat", "anchor_bar", "downbeat_source_samples", "beat_unit",
                "suggest_meter_unit", "allow_meter_changes"})
        apply_grid(project, command)
    elif kind == "set_meter_map":
        from .meter import authored_changes
        _shape(command, {"type", "changes"})
        meters = authored_changes(command["changes"], project.ticks_per_beat)
        provenance = project.metadata.get("reviewed_beat_grid")
        if meters != project.meter_changes and isinstance(provenance, dict):
            review = provenance.get("downbeat_review")
            if isinstance(review, dict):
                review["meter_changed_after_review"] = True
        project.meter_changes = meters
    elif kind == "set_tempo":
        _shape(command, {"type", "tick"}, {"bpm", "microseconds_per_beat"})
        tick = require_int(command["tick"], "tempo tick", 0)
        if ("bpm" in command) == ("microseconds_per_beat" in command):
            raise CommandError("set_tempo requires exactly one of bpm or microseconds_per_beat.")
        if "bpm" in command:
            bpm = command["bpm"]
            if (isinstance(bpm, bool) or not isinstance(bpm, (int, float))
                    or not math.isfinite(bpm) or bpm <= 0):
                raise CommandError("bpm must be a finite positive number.")
            value = 60_000_000 / bpm
            if not math.isfinite(value) or not 1 <= value <= 0xFFFFFF:
                raise CommandError("bpm must fit the MIDI 24-bit tempo field.")
            tempo = round(value)
        else:
            tempo = require_int(command["microseconds_per_beat"], "microseconds_per_beat", 1, 0xFFFFFF)
        changes = {change.tick: change for change in project.tempo_changes}
        changes[tick] = TempoChange(tick, tempo)
        project.tempo_changes = [changes[position] for position in sorted(changes)]
        project.metadata.pop("reviewed_beat_grid", None)
    else:
        raise CommandError(f"Unknown command type {kind!r}.")


@dataclass(frozen=True, slots=True)
class _History:
    project: Project
    size: int
    serial: int


def _state_size(project: Project) -> int:
    """Serialized history budget excluding the shared immutable source string."""
    data = asdict(project)
    source_size = 0
    if data["source_midi"] is not None:
        source_size = len(data["source_midi"]["data_base64"])
        data["source_midi"]["data_base64"] = ""
    size = len((json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8"))
    if size + source_size > MAX_PROJECT_BYTES:
        raise CommandError("The edited project would exceed the 64 MiB project document limit.")
    return size


class ProjectSession:
    """Own an isolated project, bounded undo/redo and monotonic revision guards.

    ``project`` and all operation return values are detached copies. History
    states share immutable strings (including embedded source MIDI), never live
    mutable objects. The byte cap is a serialized-content budget, not a claim
    about Python heap size. Pruning never makes an otherwise valid edit fail.
    """

    def __init__(self, project: Project, *, max_history: int = 100,
                 max_history_bytes: int = DEFAULT_HISTORY_BYTES):
        self._max_history = require_int(max_history, "max_history", 0)
        self._max_history_bytes = require_int(max_history_bytes, "max_history_bytes", 0)
        # A caller-built Project may reuse the same MidiEvent instance in two
        # list positions. Normalize through schema data so editing one raw
        # position cannot mutate another through a Python object alias.
        self._project = Project.from_dict(project.to_dict())
        self._size = _state_size(self._project)
        self._undo: list[_History] = []
        self._redo: list[_History] = []
        self._serial = 0
        self._lock = RLock()

    @property
    def project(self) -> Project:
        with self._lock:
            return deepcopy(self._project)

    @property
    def revision(self) -> int:
        with self._lock:
            return self._project.revision

    @property
    def can_undo(self) -> bool:
        with self._lock:
            return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        with self._lock:
            return bool(self._redo)

    @property
    def history_bytes(self) -> int:
        with self._lock:
            return sum(item.size for item in (*self._undo, *self._redo))

    def _guard(self, expected_revision: int) -> None:
        require_int(expected_revision, "expected_revision", 0)
        if expected_revision != self._project.revision:
            raise RevisionConflictError(expected_revision, self._project.revision)

    def _push(self, history: list[_History]) -> None:
        self._serial += 1
        history.append(_History(self._project, self._size, self._serial))

    def _prune(self) -> None:
        while (len(self._undo) + len(self._redo) > self._max_history
               or self.history_bytes > self._max_history_bytes):
            stacks = [stack for stack in (self._undo, self._redo) if stack]
            if not stacks:
                break
            oldest = min(stacks, key=lambda stack: stack[0].serial)
            oldest.pop(0)

    def apply(self, command: dict, expected_revision: int) -> Project:
        """Atomically validate and apply one command at the supplied revision."""
        with self._lock:
            self._guard(expected_revision)
            _shape(command, {"type"}, set(command) - {"type"} if isinstance(command, dict) else set())
            _json_value(command)
            if not isinstance(command["type"], str):
                raise CommandError("A command requires a string type discriminator.")
            if command["type"] in {"undo", "redo"}:
                _shape(command, {"type"})
                return (self.undo if command["type"] == "undo" else self.redo)(expected_revision)
            candidate = deepcopy(self._project)
            try:
                _execute(candidate, command)
                candidate.revision = self._project.revision + 1
                candidate.validate()
                size = _state_size(candidate)
            except CommandError:
                raise
            except (TypeError, ValueError, KeyError, OverflowError) as exc:
                raise CommandError(str(exc)) from exc
            result = deepcopy(candidate)
            self._redo.clear()
            self._push(self._undo)
            self._project, self._size = candidate, size
            self._prune()
            return result

    def _restore(self, source: list[_History], destination: list[_History],
                 expected_revision: int, direction: str) -> Project:
        self._guard(expected_revision)
        if not source:
            raise HistoryUnavailableError(f"No retained state is available to {direction}.")
        candidate = deepcopy(source[-1].project)
        candidate.revision = self._project.revision + 1
        size = _state_size(candidate)
        result = deepcopy(candidate)
        source.pop()
        self._push(destination)
        self._project, self._size = candidate, size
        self._prune()
        return result

    def undo(self, expected_revision: int) -> Project:
        """Restore the previous retained state with a fresh, increasing revision."""
        with self._lock:
            return self._restore(self._undo, self._redo, expected_revision, "undo")

    def redo(self, expected_revision: int) -> Project:
        """Reapply the next retained state with a fresh, increasing revision."""
        with self._lock:
            return self._restore(self._redo, self._undo, expected_revision, "redo")
