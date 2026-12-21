"""Track variations preserve source media and keep authored edits independent."""
import json
from pathlib import Path
import time
from uuid import uuid4

from jsonschema import Draft202012Validator
import pytest

from test_arrangement import render, session_with_clip, wav
from test_track_freeze import printed as frozen_fixture
from tunemoves.cli import main
from tunemoves.core import MidiEvent, ProjectSession, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import AudioClip, audio_assets, track_clips
from tunemoves.core.commands import CommandError, editable_notes, mixer_settings
from tunemoves.core.crossfades import track_crossfades
from tunemoves.midi.playback import plan_playback

printed = frozen_fixture


def variant_score():
    project = new_project("Variations")
    project.tracks = [
        Track("Lead", events=[
            MidiEvent(0, dict(type="note_on", channel=3, note=60, velocity=76)),
            MidiEvent(480, dict(type="note_off", channel=3, note=60, velocity=29)),
        ], metadata={"mixer": {"gain_db": -4, "solo": True}}),
        Track("Bass"),
    ]
    return project


def apply(session, kind, **data):
    return session.apply({"type": kind, **data}, session.revision)


def test_midi_copy_preserves_playback_and_changes_independently_with_undo():
    project = variant_score()
    session = ProjectSession(project)
    original_id = project.tracks[0].id
    duplicate_id = str(uuid4())
    duplicated = apply(session, "duplicate_track", track_id=original_id, new_track_id=duplicate_id)
    original, duplicate, bass = duplicated.tracks
    assert (duplicate.name, duplicate.id, bass.name) == ("Lead copy", duplicate_id, "Bass")
    assert original.to_dict() == project.tracks[0].to_dict()
    assert mixer_settings(duplicate) == {"gain_db": -4, "mute": True, "solo": False}
    assert plan_playback(duplicated).events == plan_playback(project).events
    note, = editable_notes(duplicate)
    edited = apply(session, "update_note", track_id=duplicate.id, note_id=note["id"], changes={"pitch": 65})
    assert editable_notes(edited.tracks[0])[0]["pitch"] == 60
    assert editable_notes(edited.tracks[1])[0]["pitch"] == 65
    assert apply(session, "undo").tracks[1].id == duplicate_id
    assert len(apply(session, "undo").tracks) == 2
    assert apply(session, "redo").tracks[1].id == duplicate_id


def test_audio_copy_remaps_links_retains_asset_and_matches_the_audible_render(tmp_path):
    source = wav(tmp_path / "source.wav", [2000] * 40)
    before = source.read_bytes()
    session, track_id = session_with_clip(source)
    original, = track_clips(session.project.tracks[0])
    incoming = AudioClip(str(uuid4()), original.asset_id, 2, 0, 40)
    apply(session, "add_audio_clip", track_id=track_id, clip=incoming.to_dict())
    apply(session, "set_audio_crossfade", track_id=track_id, outgoing_id=original.id,
          incoming_id=incoming.id, curve="equal-power")
    baseline = render(session.project, tmp_path).path.read_bytes()
    duplicated = apply(session, "duplicate_track", track_id=track_id)
    originals, copies = [track_clips(t) for t in duplicated.tracks]
    assert {clip.id for clip in originals}.isdisjoint(clip.id for clip in copies)
    assert all(a.asset_id == b.asset_id for a, b in zip(originals, copies, strict=True))
    assert len(audio_assets(duplicated)) == 1
    pair, = track_crossfades(duplicated.tracks[1])
    assert (pair.outgoing_id, pair.incoming_id, pair.curve) == (copies[0].id, copies[1].id, "equal-power")
    assert render(duplicated, tmp_path, overwrite=True).path.read_bytes() == baseline
    assert load_project(save_project(duplicated, tmp_path / "copy.json")).to_dict() == duplicated.to_dict()
    assert source.read_bytes() == before


def test_track_order_rejects_invalid_indices_and_colliding_id():
    project = variant_score()
    session = ProjectSession(project)
    lead, bass = project.tracks
    for command in (
        {"type": "move_track", "index": 2},
        {"type": "move_track", "index": True},
        {"type": "duplicate_track", "new_track_id": bass.id},
    ):
        with pytest.raises(ValueError):
            apply(session, track_id=lead.id, kind=command["type"],
                  **{k: v for k, v in command.items() if k != "type"})
    assert session.revision == 0
    assert [item.id for item in apply(session, "move_track", track_id=lead.id, index=1).tracks] == [bass.id, lead.id]
    assert [item.id for item in apply(session, "undo").tracks] == [lead.id, bass.id]
    with pytest.raises(CommandError):
        session.apply({"type": "duplicate_track", "track_id": lead.id}, expected_revision=0)


def test_cli_creates_new_saved_variant_without_mutating_input(tmp_path):
    score = variant_score()
    source = save_project(score, tmp_path / "source.json")
    before = source.read_bytes()
    commands = tmp_path / "edits.json"
    new_id = str(uuid4())
    edits = [
        {"type": "duplicate_track", "track_id": score.tracks[0].id, "new_track_id": new_id, "name": "Alt"},
        {"type": "move_track", "track_id": new_id, "index": 0},
    ]
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
    for command in edits:
        validator.validate(command)
    commands.write_text(json.dumps(edits), encoding="utf-8")
    output = tmp_path / "edited.json"
    assert main(["edit", str(source), "--commands", str(commands), "--output", str(output)]) == 0
    result = load_project(output)
    assert [item.name for item in result.tracks] == ["Alt", "Lead", "Bass"]
    assert result.tracks[0].id == new_id and source.read_bytes() == before


def test_frozen_print_stays_on_original_and_routing_can_diverge(printed):
    project, track, output, command = printed
    session = ProjectSession(project)
    session.apply(command, session.revision)
    bus = str(uuid4())
    apply(session, "add_mix_bus", bus_id=bus, name="Keys")
    apply(session, "set_track_strip", track_id=track.id, strip={
        "bus_id": bus, "balance": -0.5, "keyframes": [{"tick": 0, "gain_db": -3}],
    })
    frozen = session.project.tracks[0]
    first, second = apply(session, "duplicate_track", track_id=track.id).tracks
    assert first.to_dict() == frozen.to_dict()
    assert second.instrument == first.instrument and "instrument_freeze" not in second.metadata
    assert second.metadata["stereo_strip"] == first.metadata["stereo_strip"]
    data = output.read_bytes()
    revised = apply(session, "set_track_strip", track_id=second.id, strip={"balance": 0.7})
    assert revised.tracks[0].to_dict() == first.to_dict()
    assert revised.tracks[1].metadata["stereo_strip"] != first.metadata["stereo_strip"]
    assert output.read_bytes() == data


def test_desktop_menus_duplicate_reorder_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    original = save_project(variant_score(), tmp_path / "desk.json")
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kwargs: (args[3][0], True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Desktop alt", True))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (3, True))

    def exercise(_):
        window, = [widget for widget in app.topLevelWidgets() if isinstance(widget, QMainWindow) and widget.isVisible()]
        actions = {action.text().replace("&", ""): action for action in window.findChildren(QAction)}
        finished = []

        def read(script):
            finished.clear()
            window.page.runJavaScript(script, finished.append)
            deadline = time.monotonic() + 6
            while not finished:
                assert time.monotonic() < deadline
                QTest.qWait(25)
            return finished[0]

        try:
            actions["Duplicate track..."].trigger()
            assert [track.name for track in window.controller.project.tracks] == ["Lead", "Desktop alt", "Bass"]
            assert mixer_settings(window.controller.project.tracks[1])["mute"] is True
            actions["Move track..."].trigger()
            assert [track.name for track in window.controller.project.tracks] == ["Desktop alt", "Bass", "Lead"]
            end = time.monotonic() + 7
            while not read("document.body.innerText.includes('Desktop alt')"):
                assert time.monotonic() < end
                QTest.qWait(25)
            actions["Undo"].trigger()
            assert [track.name for track in window.controller.project.tracks] == ["Lead", "Desktop alt", "Bass"]
            actions["Undo"].trigger()
            assert [track.name for track in window.controller.project.tracks] == ["Lead", "Bass"]
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert desktop([str(original)]) == 0
