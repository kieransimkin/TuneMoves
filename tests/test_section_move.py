"""Named section moves keep identities while relocating only their contents."""
import json
from pathlib import Path
from uuid import uuid4
import wave

from jsonschema import Draft202012Validator
import pytest

from test_arrangement import wav
from test_section_copy import apply, audio_score, mark, midi_score, sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, TempoChange, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import AudioClip, SampleAnchor, audio_assets, import_command, track_clips
from tunemoves.core.commands import editable_notes
from tunemoves.core.crossfades import track_crossfades
from tunemoves.core.sections import sections
from tunemoves.render import render_project


def request(session, target=240, source=None):
    return {"type": "move_section_contents", "section_id": (source or sections(session.project)[0].id),
            "start_tick": target}


def remove_lead_cc(session):
    project = session.project
    project.tracks[0].events = [event for event in project.tracks[0].events
                                 if event.message["type"] != "control_change"]
    return ProjectSession(project)


def test_move_keeps_ids_and_crossfade_and_undoes_all_tracks(tmp_path):
    session, source = audio_score(tmp_path, midi=True)
    session = remove_lead_cc(session)
    original = session.project
    section, = sections(original)
    source_bytes = source.read_bytes()
    original_clips = track_clips(original.tracks[-1])
    moved = session.apply(request(session), session.revision)
    lead, bass, audio = moved.tracks
    target, = sections(moved)
    assert (target.id, target.name, target.start_tick, target.end_tick) == (section.id, section.name, 240, 360)
    assert moved.revision == original.revision + 1 and moved.assets == original.assets
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(lead)] == [(240, 360), (360, 400)]
    assert [e.message["type"] for e in lead.events if e.tick == 360] == ["note_off", "note_on"]
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(bass)] == [(275, 295)]
    first, second = track_clips(audio)
    assert (first.id, second.id) == tuple(clip.id for clip in original_clips)
    assert (first.start_tick, second.start_tick) == (240, 280)
    assert first.sample_anchor is None and second.sample_anchor == SampleAnchor(14000, 48000)
    assert track_crossfades(audio) == track_crossfades(original.tracks[-1])
    assert source.read_bytes() == source_bytes
    assert sessions_equal(original, session.undo(session.revision))
    assert sessions_equal(moved, session.redo(session.revision))


def test_section_can_move_back_into_adjacent_clear_range():
    project = new_project("Earlier move")
    track = Track("Piano")
    track.add_note(65, 120, 120)
    track.add_note(65, 240, 20)
    project.tracks = [track]
    session = ProjectSession(project)
    mark(session, start=120, end=240)
    # The second note starts exactly at the old exclusive end and stays there.
    moved = session.apply(request(session, target=0), session.revision)
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(moved.tracks[0])] == [(0, 120), (240, 260)]
    assert sections(moved)[0].start_tick == 0


def test_absolute_track_and_master_automation_do_not_shift_with_section():
    project = new_project("Automation stays in score time")
    track = Track("Keys")
    track.add_note(70, 0, 30)
    project.tracks = [track]
    session = ProjectSession(project)
    mark(session)
    apply(session, "set_track_strip", track_id=track.id, strip={"keyframes": [{"tick": 40, "gain_db": -6}]})
    apply(session, "set_mix_automation", target="master", parameter="gain", points=[{"tick": 70, "value": -3}])
    before = session.project
    moved = session.apply(request(session), session.revision)
    assert moved.tracks[0].metadata == before.tracks[0].metadata
    assert {k: v for k, v in moved.metadata.items() if k != "arrangement_sections"} == {
        k: v for k, v in before.metadata.items() if k != "arrangement_sections"}
    assert editable_notes(moved.tracks[0])[0]["start_tick"] == 240


def test_cross_rate_anchor_is_exact_or_rejected_without_quantization(tmp_path):
    project = new_project("Anchor on a different clock")
    track = Track("WAV")
    project.tracks = [track]
    session = ProjectSession(project)  # 48 kHz project, source/anchor at 44.1 kHz.
    src = wav(tmp_path / "anchor.wav", [900] * 60, rate=44100)
    session.apply(import_command(src, track.id), session.revision)
    clip, = track_clips(session.project.tracks[0])
    apply(session, "update_audio_clip", track_id=track.id, clip_id=clip.id,
          changes={"sample_anchor": {"sample": 200, "sample_rate": 44100}})
    mark(session)
    original = session.project
    with pytest.raises(ValueError, match="not an exact shift"):
        session.apply(request(session, target=121), session.revision)
    assert sessions_equal(session.project, original)
    result = session.apply(request(session), session.revision)
    moved, = track_clips(result.tracks[0])
    assert moved.id == clip.id and moved.sample_anchor == SampleAnchor(11225, 44100)


def test_moved_audio_renders_same_samples_and_leaves_silence_behind(tmp_path):
    session, source = audio_score(tmp_path)
    project = session.project
    original_bytes = source.read_bytes()
    original = render_project(project, tmp_path / "before.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    moved = session.apply(request(session), session.revision)
    result = render_project(moved, tmp_path / "after.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    with wave.open(str(original.path), "rb") as a, wave.open(str(result.path), "rb") as b:
        length = a.getnframes()
        assert length == 6000
        assert b.readframes(12000) == bytes(12000 * 4)
        assert a.readframes(length) == b.readframes(length)
    assert source.read_bytes() == original_bytes


@pytest.mark.parametrize("kind,reason", [
    ("unchanged", "does not overlap"),
    ("partial-overlap", "does not overlap"),
    ("other-section", "sections cannot overlap"),
    ("source-controller", "other than complete notes"),
    ("occupied-audio", "Destination contains audio clips"),
    ("tempo-mismatch", "matching tempo maps"),
])
def test_rejects_without_moving_anything(tmp_path, kind, reason):
    session, _ = audio_score(tmp_path, midi=True)
    if kind != "source-controller":
        session = remove_lead_cc(session)
    target = 240
    if kind == "unchanged":
        target = 0
    elif kind == "partial-overlap":
        target = 50
    elif kind == "other-section":
        mark(session, start=250, end=400, name="Keep")
    elif kind == "occupied-audio":
        track = session.project.tracks[-1]
        asset, = audio_assets(session.project).values()
        clip = AudioClip(str(uuid4()), asset.id, 256, 0, 10)
        apply(session, "add_audio_clip", track_id=track.id, clip=clip.to_dict())
    elif kind == "tempo-mismatch":
        project = session.project
        project.tempo_changes.append(TempoChange(240, 700000))
        session = ProjectSession(project)
    before = session.project
    with pytest.raises(ValueError, match=reason):
        session.apply(request(session, target), session.revision)
    assert session.revision == before.revision and sessions_equal(session.project, before)


def test_midi_only_move_follows_destination_tempo_but_does_not_copy_controller_outside_range():
    project = midi_score()
    project.tracks[0].events[1].tick = 150
    project.tracks[0].events.sort(key=lambda event: event.tick)
    project.tempo_changes.append(TempoChange(240, 700000))
    session = ProjectSession(project)
    mark(session)
    moved = session.apply(request(session), session.revision)
    assert moved.tempo_changes == project.tempo_changes
    assert [e.tick for e in moved.tracks[0].events if e.message["type"] == "control_change"] == [150]


def test_move_dedicated_cli_saves_new_file_and_cannot_overwrite(tmp_path):
    project = new_project("CLI project")
    source_track = Track("Keys")
    source_track.add_note(72, 20, 50)
    project.tracks = [source_track]
    session = ProjectSession(project)
    mark(session)
    command = request(session)
    schema_path = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(command)
    original = save_project(session.project, tmp_path / "original.json")
    old_bytes = original.read_bytes()
    moved = tmp_path / "moved.json"
    args = ["section-move", str(original), "--id", command["section_id"], "--start-tick", "240", "-o"]
    assert cli([*args, str(moved)]) == 0
    assert sections(load_project(moved))[0].id == command["section_id"]
    assert editable_notes(load_project(moved).tracks[0])[0]["start_tick"] == 260
    after = moved.read_bytes()
    assert cli([*args, str(moved)]) != 0
    assert cli([*args, str(original)]) != 0
    assert moved.read_bytes() == after and original.read_bytes() == old_bytes


def test_native_section_move_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, _ = audio_score(tmp_path)
    original = save_project(session.project, tmp_path / "gui.json")
    old_ids = [c.id for c in track_clips(session.project.tracks[-1])]

    def dialog_run(dialog):
        assert not dialog.move.isEnabled()
        dialog.list.setCurrentRow(0)
        assert dialog.move.isEnabled()
        dialog.move.click()
        assert "Moved the section" in dialog.status.text()
        assert dialog.list.count() == 1
        dialog.done(0)

    monkeypatch.setattr(SectionDialog, "exec", dialog_run)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (240, True))

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            updated = window.controller.project
            assert sections(updated)[0].start_tick == 240
            assert [c.id for c in track_clips(updated.tracks[-1])] == old_ids
            actions["Undo"].trigger()
            assert sessions_equal(window.controller.project, session.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
