"""Scoped, reviewable note proposals. Never interpret model output as commands."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from .arrangement import CLIPS
from .commands import (
    CommandError, ProjectSession, _finish_notes, _note_values, _Pair, _pairs,
    _shape, _track, _write_pair,
)
from .freeze import FROZEN
from .project import MidiEvent, Project
from .timing import require_int

CONTEXT = "tunemoves.note-context.v1"
PROPOSAL = "tunemoves.note-proposal.v1"
MAX_BYTES = 128 * 1024
MAX_NOTES = 256
MAX_OPERATIONS = 64
MAX_TICK = 2**31 - 1
EDITABLE = {"pitch", "start_tick", "end_tick", "velocity", "release_velocity"}


def _digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def read_json(path: Path) -> dict:
    def pairs(entries):
        obj = {}
        for key, val in entries:
            if key in obj:
                raise ValueError(f"Duplicate proposal/context field: {key}.")
            obj[key] = val
        return obj

    def reject(value):
        raise ValueError(f"Non-finite JSON number: {value}.")

    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("The note proposal/context must be a nonempty JSON file of at most 128 KiB.")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)
    except RecursionError as error:
        raise ValueError("The note proposal/context contains too many nested objects.") from error
    if not isinstance(data, dict):
        raise ValueError("The note proposal/context must be a JSON object.")
    return data


def _scope(project, raw):
    fields = {"track_id", "channel", "start_tick", "end_tick"}
    _shape(raw, fields, name="note scope")
    track = _track(project, raw["track_id"])
    if CLIPS in track.metadata:
        raise CommandError("Select a MIDI track, not an audio clip track.")
    if FROZEN in track.metadata:
        raise CommandError("Thaw this instrument before proposing MIDI changes.")
    start = require_int(raw["start_tick"], "region start tick", 0, MAX_TICK - 1)
    end = require_int(raw["end_tick"], "region end tick", start + 1, MAX_TICK)
    channel = require_int(raw["channel"], "MIDI channel", 0, 15)
    return track, start, end, channel


def _inside(values, start, end):
    return start <= values["start_tick"] < end and values["end_tick"] <= end


def _context(project, scope):
    track, start, end, channel = _scope(project, scope)
    pairs = _pairs(track)
    selected = {}
    for pair in pairs:
        value = pair.to_dict()
        if value["channel"] == channel and _inside(value, start, end):
            selected[value["id"]] = pair
            if len(selected) > MAX_NOTES:
                raise CommandError("Choose a smaller region: at most 256 notes can be shared.")
    # Bind raw events, not just the pretty projection: a reordered raw index
    # or changed controller event invalidates the old note IDs and context.
    pin = _digest({"scope": scope, "project_id": project.id, "revision": project.revision,
                   "events": [e.to_dict() for e in track.events], "ppq": project.ticks_per_beat,
                   "tempo": [item.to_dict() for item in project.tempo_changes],
                   "meter": [item.to_dict() for item in project.meter_changes]})
    context = {"schema": CONTEXT, "pin": pin, "scope": dict(scope), "ticks_per_beat": project.ticks_per_beat,
               "notes": [pair.to_dict() for pair in selected.values()]}
    return context, track, pairs, selected


def make_context(project, track_id, start_tick, end_tick, channel) -> dict:
    """Return only the selected notes and clock metadata, never media or credentials."""
    return _context(project, {"track_id": track_id, "start_tick": start_tick,
                              "end_tick": end_tick, "channel": channel})[0]


def _valid_context(project, context):
    _shape(context, {"schema", "pin", "scope", "ticks_per_beat", "notes"}, name="note context")
    if context.get("schema") != CONTEXT:
        raise CommandError("Open a TuneMoves note context, not a project or proposal.")
    current = _context(project, context["scope"])
    if _digest(current[0]) != _digest(context):
        raise CommandError("This note context is stale or has changed. Export the selected region again.")
    return current


def _operations(proposal, pin):
    _shape(proposal, {"schema", "pin", "operations"}, name="note proposal")
    if proposal["schema"] != PROPOSAL or proposal["pin"] != pin:
        raise CommandError("This proposal doesn't match the selected note context.")
    items = proposal["operations"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_OPERATIONS:
        raise CommandError("A proposal must contain 1-64 note operations.")
    return items


def _apply(project, scope, pin, operations):
    current, track, pairs, selected = _context(project, scope)
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin) or current["pin"] != pin:
        raise CommandError("The reviewed notes or score revision have changed. Re-create the proposal.")
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
        raise CommandError("A proposal must contain 1-64 note operations.")
    start, end, channel = scope["start_tick"], scope["end_tick"], scope["channel"]
    seen, deleted, changed, added, changes = set(), set(), set(), [], []
    for raw in operations:
        kind = raw.get("op") if isinstance(raw, dict) else None
        if kind == "add":
            _shape(raw, {"op", "note"}, name="add operation")
            note = _shape(raw["note"], {"start_tick", "end_tick", "pitch"},
                          {"velocity", "release_velocity"}, name="new note")
            after = {"velocity": 96, "release_velocity": 0, **note, "channel": channel}
            _note_values(after)
            if not _inside(after, start, end):
                raise CommandError("An added note must stay entirely inside the selected tick range.")
            on = MidiEvent(after["start_tick"], {"type": "note_on", "channel": channel,
                                                "note": after["pitch"], "velocity": after["velocity"]})
            off = MidiEvent(after["end_tick"], {"type": "note_off", "channel": channel,
                                               "note": after["pitch"], "velocity": after["release_velocity"]})
            added.append(_Pair(-1, -1, on, off))
            changed.update((id(on), id(off)))
            changes.append({"op": kind, "before": None, "after": after})
            continue
        if kind not in ("change", "remove"):
            raise CommandError("Only add, change and remove note operations are allowed.")
        _shape(raw, {"op", "id"} | ({"set"} if kind == "change" else set()), name="targeted operation")
        note_id = raw["id"]
        if not isinstance(note_id, str) or note_id not in selected or note_id in seen:
            raise CommandError("Each existing note must be targeted once and belong to the selected region.")
        seen.add(note_id)
        pair = selected[note_id]
        before = pair.to_dict()
        if kind == "remove":
            deleted.update(pair.identity)
            changes.append({"op": kind, "before": before, "after": None})
            continue
        values = _shape(raw["set"], set(), EDITABLE, name="changed note fields")
        if not values:
            raise CommandError("A changed note needs at least one field.")
        after = {**before, **values}
        _note_values(after, allow_zero=not ({"start_tick", "end_tick"} & values.keys()))
        if not _inside(after, start, end):
            raise CommandError("A changed note must stay entirely inside the selected tick range.")
        if before != after:
            _write_pair(pair, after)
            changed.update(pair.identity)
            changes.append({"op": kind, "before": before, "after": after})
    if not changes:
        raise CommandError("This proposal makes no musical changes.")
    track.events = [event for event in track.events if id(event) not in deleted]
    for pair in added:
        track.events.extend((pair.on, pair.off))
    intended = [p for p in pairs if id(p.on) not in deleted] + added
    _finish_notes(track, intended, changed)
    return changes


def apply_note_patch(project, command):
    _shape(command, {"type", "scope", "pin", "operations"})
    _apply(project, command["scope"], command["pin"], command["operations"])


@dataclass(frozen=True)
class NotePreview:
    command: dict
    changes: list[dict]
    candidate: Project

    @property
    def review_sha256(self):
        return _digest(self.command)


def preview(project, context, proposal):
    current, _, _, _ = _valid_context(project, context)
    items = deepcopy(_operations(proposal, current["pin"]))
    command = {"type": "apply_note_patch", "scope": current["scope"],
               "pin": current["pin"], "operations": items}
    # Use the exact transaction engine for all limits and event validation,
    # then derive the human-facing diff from the same mapping. Nothing saved.
    candidate = ProjectSession(project, max_history=0).apply(command, expected_revision=project.revision)
    working = Project.from_dict(project.to_dict())
    changes = _apply(working, current["scope"], current["pin"], items)
    return NotePreview(command, changes, candidate)


def deterministic_proposal(context, *, transpose=0, grid=0, velocity=0):
    """Create the same typed proposal locally, without using a model or the network."""
    require_int(transpose, "transpose semitones", -127, 127)
    require_int(velocity, "velocity offset", -126, 126)
    require_int(grid, "quantize grid ticks", 0, MAX_TICK)
    start = context["scope"]["start_tick"]
    result = []
    for note in context["notes"]:
        fields = {}
        if transpose:
            fields["pitch"] = note["pitch"] + transpose
        if velocity:
            level = min(127, max(1, note["velocity"] + velocity))
            if level != note["velocity"]:
                fields["velocity"] = level
        if grid:
            shifted = note["start_tick"] - start
            tick = start + ((2 * shifted + grid) // (2 * grid)) * grid
            if tick != note["start_tick"]:
                fields.update(start_tick=tick, end_tick=tick + note["end_tick"] - note["start_tick"])
        if fields:
            result.append({"op": "change", "id": note["id"], "set": fields})
    return {"schema": PROPOSAL, "pin": context["pin"], "operations": result}
