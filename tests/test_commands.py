"""Musical edit behavior, MIDI preservation and transactional session history."""

import base64
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

import jsonschema
import mido
import pytest

from tunemoves.core import (
    CommandError, HistoryUnavailableError, MidiEvent, MidiSource, ProjectSession,
    RevisionConflictError, Track, editable_notes, load_project, mixer_settings,
    new_project, save_project,
)
from tunemoves.integrations.timeline import project_snapshot
from tunemoves.midi import export_midi, import_midi


ROOT = Path(__file__).resolve().parents[1]


def project_with_notes(*notes):
    project = new_project("Session test")
    track = Track("Lead")
    for pitch, start, duration in notes:
        track.add_note(pitch, start, duration, velocity=91, release_velocity=17, channel=2)
    project.tracks.append(track)
    return project


def selected(project):
    return [{"track_id": track.id, "note_id": note["id"]}
            for track in project.tracks for note in editable_notes(track)]


def apply(session, kind, **values):
    return session.apply({"type": kind, **values}, expected_revision=session.revision)


def without_revision(project):
    result = project.to_dict()
    result.pop("revision")
    return result


def test_session_owns_detached_state_and_command_payloads():
    original = project_with_notes((60, 0, 480))
    session = ProjectSession(original)
    identity = original.tracks[0].id
    original.tracks[0].events.clear()
    session.project.tracks.clear()
    assert len(editable_notes(session.project.tracks[0])) == 1
    assignment = {"kind": "future-local-plugin", "state": {"preset": [1, 2]}}
    result = apply(session, "assign_instrument", track_id=identity, instrument=assignment)
    assignment["state"]["preset"].clear()
    result.tracks[0].instrument["state"]["preset"].append(3)
    assert session.project.tracks[0].instrument["state"]["preset"] == [1, 2]


def test_caller_reused_event_objects_do_not_alias_edit_targets():
    project = new_project()
    on = MidiEvent(0, {"type": "note_on", "note": 60, "velocity": 64})
    off = MidiEvent(0, {"type": "note_off", "note": 60, "velocity": 0})
    track = Track(events=[on, on, off, off])
    project.tracks.append(track)
    session = ProjectSession(project)
    apply(session, "update_note", track_id=track.id, note_id="note:0:2", changes={"velocity": 100})
    assert [note["velocity"] for note in editable_notes(session.project.tracks[0])] == [100, 64]
    assert on.message["velocity"] == 64


def test_track_commands_are_undoable_and_revisions_never_go_back():
    project = project_with_notes((60, 0, 480))
    session = ProjectSession(project)
    first = project.tracks[0].id
    second = str(uuid4())
    apply(session, "rename_track", track_id=first, name="Renamed")
    apply(session, "add_track", track_id=second, name="Bass", index=0)
    assert [track.id for track in session.project.tracks] == [second, first]
    apply(session, "remove_track", track_id=first)
    assert session.revision == 3
    session.undo(3)
    assert session.revision == 4 and len(session.project.tracks) == 2
    apply(session, "undo")
    assert session.revision == 5 and session.project.tracks[0].name == "Renamed"
    apply(session, "redo")
    assert session.revision == 6 and session.project.tracks[0].id == second
    apply(session, "rename_track", track_id=second, name="New branch")
    assert not session.can_redo
    state = session.project.to_dict()
    with pytest.raises(HistoryUnavailableError):
        session.redo(7)
    assert session.project.to_dict() == state


@pytest.mark.parametrize("command", [
    {}, {"type": []}, {"type": "missing"}, {"type": "undo", "extra": 1},
    {"type": "add_track", "name": 42}, {"type": "set_tempo", "tick": True, "bpm": 120},
    {"type": "set_tempo", "tick": 0, "bpm": float("nan")},
    {"type": "set_tempo", "tick": 0, "bpm": 120, "microseconds_per_beat": 500000},
])
def test_invalid_commands_leave_project_and_history_unchanged(command):
    session = ProjectSession(project_with_notes((60, 0, 480)))
    apply(session, "set_tempo", tick=0, bpm=100)
    session.undo(1)
    state, budget = session.project.to_dict(), session.history_bytes
    with pytest.raises(ValueError):
        session.apply(command, session.revision)
    assert session.project.to_dict() == state
    assert session.history_bytes == budget and session.can_redo and not session.can_undo


def test_stale_revision_and_partial_transpose_rollback():
    session = ProjectSession(project_with_notes((60, 0, 480), (127, 480, 480)))
    selection = selected(session.project)
    initial = session.project.to_dict()
    with pytest.raises(CommandError, match="pitch"):
        apply(session, "transpose", selection=selection, semitones=1)
    assert session.project.to_dict() == initial and not session.can_undo
    apply(session, "transpose", selection=selection, semitones=-1)
    after = session.project.to_dict()
    for action in (
        lambda: session.apply({"type": "delete_note", **selection[0]}, 0),
        lambda: session.undo(0), lambda: session.redo(0),
    ):
        with pytest.raises(RevisionConflictError) as error:
            action()
        assert error.value.actual_revision == 1
        assert session.project.to_dict() == after


def test_note_edit_updates_both_events_and_preserves_termination_form():
    project = project_with_notes((60, 0, 480))
    track = project.tracks[0]
    track.events[-1].message.update(type="note_on", velocity=0)
    session = ProjectSession(project)
    note_id = editable_notes(track)[0]["id"]
    apply(session, "update_note", track_id=track.id, note_id=note_id,
          changes={"start_tick": 120, "end_tick": 600, "pitch": 67, "channel": 4, "velocity": 110})
    events = session.project.tracks[0].events
    assert [(event.tick, event.message["type"], event.message["note"], event.message["channel"])
            for event in events] == [(120, "note_on", 67, 4), (600, "note_on", 67, 4)]
    note = editable_notes(session.project.tracks[0])[0]
    apply(session, "update_note", track_id=track.id, note_id=note["id"],
          changes={"release_velocity": 32})
    assert session.project.tracks[0].events[-1].message["type"] == "note_off"
    assert editable_notes(session.project.tracks[0])[0]["release_velocity"] == 32
    apply(session, "delete_note", track_id=track.id,
          note_id=editable_notes(session.project.tracks[0])[0]["id"])
    assert not session.project.tracks[0].events
    apply(session, "add_note", track_id=track.id, start_tick=0, end_tick=240, pitch=55)
    note = editable_notes(session.project.tracks[0])[0]
    assert (note["pitch"], note["velocity"], note["release_velocity"], note["channel"]) == (55, 96, 0, 0)


def test_fifo_repeated_pitch_and_ambiguous_nested_edit_rejected():
    project = project_with_notes((60, 0, 200), (60, 100, 200))
    notes = editable_notes(project.tracks[0])
    assert [(note["start_tick"], note["end_tick"]) for note in notes] == [(0, 200), (100, 300)]
    session = ProjectSession(project)
    before = session.project.to_dict()
    with pytest.raises(CommandError, match="nested"):
        apply(session, "update_note", track_id=project.tracks[0].id,
              note_id=notes[0]["id"], changes={"end_tick": 400})
    assert session.project.to_dict() == before
    apply(session, "update_note", track_id=project.tracks[0].id,
          note_id=notes[0]["id"], changes={"pitch": 62})
    assert [(n["pitch"], n["end_tick"]) for n in editable_notes(session.project.tracks[0])] == [(62, 200), (60, 300)]


def test_unmatched_messages_cannot_steal_an_added_notes_release():
    project = new_project()
    track = Track(events=[MidiEvent(30, {"type": "note_off", "channel": 0, "note": 60, "velocity": 9})])
    project.tracks.append(track)
    session = ProjectSession(project)
    with pytest.raises(CommandError, match="rematch"):
        apply(session, "add_note", track_id=track.id, start_tick=10, end_tick=50, pitch=60)
    assert session.project.to_dict() == project.to_dict()
    apply(session, "add_note", track_id=track.id, start_tick=40, end_tick=80, pitch=60)
    assert session.project.tracks[0].events[0].to_dict() == track.events[0].to_dict()


def test_quantize_nearest_ties_forward_and_end_ordering():
    project = project_with_notes((62, 60, 10), (60, 90, 80))
    track = project.tracks[0]
    control = MidiEvent(120, {"type": "control_change", "channel": 2, "control": 64, "value": 127})
    track.events += [control, MidiEvent(170, {"type": "end_of_track"}, True)]
    track.events.sort(key=lambda event: event.tick)
    session = ProjectSession(project)
    # The first tie rounds to 120, so start-only preserves ten ticks.
    apply(session, "quantize", selection=selected(session.project)[:1], grid_ticks=120)
    assert (editable_notes(session.project.tracks[0])[1]["start_tick"],
            editable_notes(session.project.tracks[0])[1]["end_tick"]) == (120, 130)
    session.undo(1)
    # Quantize two separate attacks to an adjacent grid boundary.
    notes = selected(session.project)
    apply(session, "update_note", **notes[0], changes={"start_tick": 10, "pitch": 60})
    apply(session, "quantize", selection=selected(session.project), grid_ticks=120, mode="both")
    result = session.project.tracks[0]
    assert [(note["start_tick"], note["end_tick"]) for note in editable_notes(result)] == [(0, 120), (120, 240)]
    same_tick = [event.message["type"] for event in result.events
                 if event.tick == 120 and event.message["type"] in {"note_on", "note_off"}]
    assert same_tick == ["note_off", "note_on"]
    assert result.events[-1].message["type"] == "end_of_track" and result.events[-1].tick == 240
    assert control.to_dict() in [event.to_dict() for event in result.events]


def test_zero_duration_import_and_implicit_mido_defaults_remain_visible():
    project = new_project()
    track = Track(events=[MidiEvent(0, {"type": "note_on"}),
                          MidiEvent(0, {"type": "note_off"})])
    project.tracks.append(track)
    assert editable_notes(track)[0] == {"id": "note:0:1", "start_tick": 0, "end_tick": 0,
                                      "pitch": 0, "velocity": 64, "release_velocity": 64, "channel": 0}
    session = ProjectSession(project)
    apply(session, "update_note", track_id=track.id, note_id="note:0:1", changes={"velocity": 90})
    apply(session, "add_note", track_id=track.id, start_tick=0, end_tick=120, pitch=0)
    assert [(note["start_tick"], note["end_tick"]) for note in editable_notes(session.project.tracks[0])] == [(0, 0), (0, 120)]
    assert project_snapshot(session.project)["lanes"][0]["content"]["items"][0]["end"] == 0


def test_raw_events_original_bytes_and_save_reopen_survive_editing(tmp_path):
    project = project_with_notes((60, 0, 240), (64, 240, 240))
    track = project.tracks[0]
    track.events += [
        MidiEvent(0, {"type": "program_change", "channel": 2, "program": 33}),
        MidiEvent(0, {"type": "control_change", "channel": 2, "control": 64, "value": 127}),
        MidiEvent(80, {"type": "lyrics", "text": "preserved"}, True),
        MidiEvent(240, {"type": "sysex", "data": [125, 1, 2]}),
        MidiEvent(250, {"type": "unknown_meta", "type_byte": 113, "data": [0, 255]}, True),
        MidiEvent(480, {"type": "set_tempo", "tempo": 500000}, True),
        MidiEvent(960, {"type": "end_of_track"}, True),
    ]
    track.events.sort(key=lambda event: event.tick)
    original_file = export_midi(project, tmp_path / "source.mid")
    project = import_midi(original_file)
    source = deepcopy(project.source_midi)
    unchanged = [event.to_dict() for event in project.tracks[0].events
                 if event.message["type"] not in {"note_on", "note_off", "track_name"}]
    session = ProjectSession(project)
    apply(session, "transpose", selection=selected(session.project), semitones=12)
    apply(session, "rename_track", track_id=project.tracks[0].id, name="Edited lead")
    apply(session, "set_tempo", tick=240, bpm=100)
    result = session.project
    assert [event.to_dict() for event in result.tracks[0].events
            if event.message["type"] not in {"note_on", "note_off", "track_name"}] == unchanged
    assert result.source_midi == source and result.source_midi.bytes() == original_file.read_bytes()
    saved = save_project(result, tmp_path / "edited.tunemoves.json")
    assert load_project(saved).to_dict() == result.to_dict()
    midi = mido.MidiFile(export_midi(result, tmp_path / "edited.mid"), charset="utf-8")
    assert midi.tracks[0].name == "Edited lead"
    assert any(message.type == "set_tempo" and message.tempo == 600000 for message in midi.tracks[0])
    for _ in range(3):
        session.undo(session.revision)
    assert without_revision(session.project) == without_revision(project)


def test_tempo_insertion_replacement_and_exact_midi_values():
    session = ProjectSession(new_project())
    apply(session, "set_tempo", tick=480, bpm=60)
    apply(session, "set_tempo", tick=240, microseconds_per_beat=750000)
    apply(session, "set_tempo", tick=480, microseconds_per_beat=600000)
    assert [(change.tick, change.microseconds_per_beat) for change in session.project.tempo_changes] == [
        (0, 500000), (240, 750000), (480, 600000)]
    assert session.project.tempo_map.to_seconds(960) == pytest.approx(1.225)


def test_mixer_and_known_instrument_assignment_validate_without_loading_asset(tmp_path):
    project = project_with_notes((60, 0, 480))
    track = project.tracks[0]
    track.metadata["author_note"] = "keep"
    session = ProjectSession(project)
    apply(session, "set_mixer", track_id=track.id, gain_db=-6, solo=True)
    assert mixer_settings(session.project.tracks[0]) == {"gain_db": -6.0, "mute": False, "solo": True}
    assert session.project.tracks[0].metadata["author_note"] == "keep"
    instrument = {"kind": "soundfont", "schema_version": 1, "path": str(tmp_path / "missing.sf2"),
                  "sha256": "a" * 64, "bank": 128, "program": 40, "channel": 2}
    apply(session, "assign_instrument", track_id=track.id, instrument=instrument)
    assert session.project.tracks[0].instrument == instrument
    before = session.project.to_dict()
    for command in [
        {"type": "set_mixer", "track_id": track.id, "gain_db": 13},
        {"type": "set_mixer", "track_id": track.id, "mute": 1},
        {"type": "set_mixer", "track_id": track.id},
        {"type": "assign_instrument", "track_id": track.id, "instrument": {**instrument, "channel": 16}},
    ]:
        with pytest.raises(CommandError):
            session.apply(command, session.revision)
        assert session.project.to_dict() == before


def test_history_count_and_byte_caps_prune_without_blocking_edits():
    project = project_with_notes((60, 0, 480))
    session = ProjectSession(project, max_history=2)
    for bpm in (100, 90, 80):
        apply(session, "set_tempo", tick=0, bpm=bpm)
    session.undo(3)
    session.undo(4)
    assert session.project.tempo_changes[0].bpm == 100 and not session.can_undo
    tiny = ProjectSession(project, max_history_bytes=1)
    apply(tiny, "set_tempo", tick=0, bpm=90)
    assert tiny.revision == 1 and tiny.history_bytes == 0 and not tiny.can_undo
    # A valid large original SMF stays shared and does not consume the repeated-state budget.
    midi = mido.MidiFile()
    midi.tracks.append(mido.MidiTrack([mido.MetaMessage("text", text="x" * 100000)]))
    stream = BytesIO()
    midi.save(file=stream)
    data = stream.getvalue()
    project.source_midi = MidiSource("large.mid", hashlib.sha256(data).hexdigest(),
                                     base64.b64encode(data).decode("ascii"), 1)
    bounded = ProjectSession(project, max_history_bytes=10000)
    apply(bounded, "set_tempo", tick=0, bpm=90)
    assert bounded.can_undo and bounded.history_bytes < 10000
    bounded.undo(1)
    assert bounded.project.source_midi.bytes() == data


def test_channel_split_moves_only_channel_events_and_is_exactly_undoable(tmp_path):
    project = project_with_notes((60, 0, 480))
    track = project.tracks[0]
    track.metadata = {"mixer": {"gain_db": -4, "solo": True}, "original": {"keep": 1}}
    track.instrument = {"kind": "soundfont", "schema_version": 1, "path": str(tmp_path / "missing.sf2"),
                        "sha256": "b" * 64, "bank": 0, "program": 10, "channel": 2}
    track.add_note(48, 0, 240, channel=5)
    track.events += [MidiEvent(0, {"type": "sysex", "data": [125, 3]}),
                     MidiEvent(20, {"type": "control_change", "channel": 5, "control": 11, "value": 80}),
                     MidiEvent(30, {"type": "program_change", "program": 2}),
                     MidiEvent(960, {"type": "end_of_track"}, True)]
    track.events.sort(key=lambda event: event.tick)
    before = project.to_dict()
    session = ProjectSession(project)
    apply(session, "split_track_channels", track_id=track.id)
    result = session.project
    assert len(result.tracks) == 4  # implicit channel 0, channel 2, channel 5
    assert result.tracks[0].id == track.id
    assert [event.to_dict() for event in result.tracks[0].events] == [
        event.to_dict() for event in track.events if event.is_meta or event.message["type"] == "sysex"]
    for child, channel in zip(result.tracks[1:], (0, 2, 5), strict=True):
        actual = [event.to_dict() for event in child.events if not event.is_meta]
        expected = [event.to_dict() for event in track.events if not event.is_meta
                    and event.message["type"] != "sysex" and event.message.get("channel", 0) == channel]
        assert actual == expected
        assert child.instrument["channel"] == channel
        assert mixer_settings(child) == {"gain_db": -4.0, "mute": False, "solo": True}
        indices = child.metadata["channel_split"]["source_event_indices"]
        assert [track.events[index].to_dict() for index in indices] == actual
    assert sum(event.message["type"] == "sysex" for child in result.tracks for event in child.events) == 1
    session.undo(1)
    restored = session.project.to_dict()
    restored["revision"] = 0
    assert restored == before


def test_timeline_contract_and_command_schema_accept_real_edits():
    session = ProjectSession(project_with_notes((60, 0, 480), (64, 480, 480)))
    apply(session, "set_tempo", tick=480, bpm=60)
    snapshot = project_snapshot(session.project, editable=True, can_undo=True, can_redo=False)
    assert snapshot["ticks_per_beat"] == 480
    assert snapshot["tempo_changes"] == [{"tick": 0, "microseconds_per_beat": 500000},
                                        {"tick": 480, "microseconds_per_beat": 1000000}]
    assert snapshot["editing"] == {"enabled": True, "can_undo": True, "can_redo": False}
    notes = snapshot["lanes"][0]["content"]["items"]
    assert (notes[1]["start"], notes[1]["end"]) == (0.5, 1.5)
    assert notes[1]["channel"] == 2 and notes[1]["velocity"] == 91
    assert notes[1]["id"] == editable_notes(session.project.tracks[0])[1]["id"]
    assert not project_snapshot(session.project)["editing"]["enabled"]
    snapshot_schema = json.loads((ROOT / "schemas/timeline-snapshot.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(snapshot_schema)
    jsonschema.validate(snapshot, snapshot_schema)
    command_schema = json.loads((ROOT / "schemas/command.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(command_schema)
    track_id = session.project.tracks[0].id
    commands = [
        {"type": "add_track", "name": "New"},
        {"type": "rename_track", "track_id": track_id, "name": "Edited"},
        {"type": "set_mixer", "track_id": track_id, "mute": True},
        {"type": "assign_instrument", "track_id": track_id, "instrument": None},
        {"type": "set_tempo", "tick": 0, "bpm": 100},
        {"type": "quantize", "selection": selected(session.project), "grid_ticks": 120, "mode": "both"},
        {"type": "transpose", "selection": selected(session.project), "semitones": 2},
        {"type": "update_note", **selected(session.project)[0], "changes": {"velocity": 100}},
        {"type": "delete_note", **selected(session.project)[0]},
        {"type": "add_note", "track_id": track_id, "start_tick": 0, "end_tick": 480, "pitch": 60},
        {"type": "split_track_channels", "track_id": track_id}, {"type": "undo"}, {"type": "redo"},
    ]
    for command in commands:
        jsonschema.validate(command, command_schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"type": "undo", "unexpected": True}, command_schema)
