"""Clear section contents with read-only previews and one undo transaction."""
import json
from pathlib import Path
from uuid import uuid4
import wave

from jsonschema import Draft202012Validator
import pytest

from test_section_copy import apply, audio_score, mark, sessions_equal
from test_track_freeze import printed as frozen_fixture
from tunemoves.cli import main as cli
from tunemoves.core import MidiEvent, ProjectSession, load_project, save_project
from tunemoves.core.arrangement import AudioClip, audio_assets, track_clips
from tunemoves.core.commands import editable_notes
from tunemoves.core.crossfades import track_crossfades
from tunemoves.core.section_clear import plan_section_clear
from tunemoves.core.sections import sections
from tunemoves.render import render_project

printed = frozen_fixture


def request(session, remove_marker=False):
    return {"type": "clear_section_contents", "section_id": sections(session.project)[0].id,
            "remove_marker": remove_marker}


@pytest.mark.parametrize("remove_marker", (False, True))
def test_preview_clear_and_undo_preserve_media_and_non_note_state(tmp_path, remove_marker):
    session, source = audio_score(tmp_path, midi=True)
    track = session.project.tracks[0]
    apply(session, "set_track_strip", track_id=track.id, strip={"keyframes": [{"tick": 40, "gain_db": -6}]})
    before = session.project
    raw = source.read_bytes()
    command = request(session, remove_marker)
    planned = plan_section_clear(session.project, command["section_id"], remove_marker=remove_marker)
    assert (planned.to_dict()["notes"], planned.to_dict()["clips"], planned.to_dict()["crossfades"]) == (2, 2, 1)
    assert [row["notes"] for row in planned.to_dict()["tracks"]] == [1, 1, 0]
    assert sessions_equal(before, session.project)

    cleared = session.apply(command, session.revision)
    assert cleared.revision == before.revision + 1
    assert cleared.tempo_changes == before.tempo_changes and cleared.meter_changes == before.meter_changes
    assert cleared.assets == before.assets and source.read_bytes() == raw
    assert len(sections(cleared)) == (0 if remove_marker else 1)
    if not remove_marker:
        assert sections(cleared) == sections(before)
    lead, bass, audio = cleared.tracks
    assert lead.metadata == before.tracks[0].metadata
    assert [(note["start_tick"], note["end_tick"]) for note in editable_notes(lead)] == [(360, 400)]
    assert [event.tick for event in lead.events if event.message["type"] == "control_change"] == [0]
    assert not editable_notes(bass) and not track_clips(audio) and not track_crossfades(audio)
    assert sessions_equal(session.undo(session.revision), before)
    assert sessions_equal(session.redo(session.revision), cleared)


def test_adjacent_clips_and_timestamped_midi_are_untouched(tmp_path):
    session, source = audio_score(tmp_path)
    audio = session.project.tracks[-1]
    asset, = audio_assets(session.project).values()
    adjacent = AudioClip(str(uuid4()), asset.id, 120, 0, 20)
    apply(session, "add_audio_clip", track_id=audio.id, clip=adjacent.to_dict())
    cleared = session.apply(request(session), session.revision)
    assert track_clips(cleared.tracks[-1]) == [adjacent]
    output = render_project(cleared, tmp_path / "clear.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    with wave.open(str(output.path), "rb") as audio:
        assert audio.readframes(6000) == bytes(6000 * 4)
        assert any(audio.readframes(20))
    assert source.is_file()


@pytest.mark.parametrize("kind,reason", [
    ("note-straddles", "MIDI note crosses"),
    ("unpaired-note", "Unpaired MIDI"),
    ("clip-straddles", "audio clip crosses"),
    ("dormant-crossfade", "crossfade links across"),
])
def test_unsafe_clear_preview_and_apply_are_atomic(tmp_path, kind, reason):
    session, _ = audio_score(tmp_path, midi=True)
    modified = session.project
    if kind == "note-straddles":
        modified.tracks[1].add_note(80, 110, 30)
    elif kind == "unpaired-note":
        modified.tracks[1].events.append(MidiEvent(65, dict(type="note_on", channel=1, note=71, velocity=77)))
    elif kind == "clip-straddles":
        modified.tracks[-1].metadata["audio_clips"][1]["source_end"] = 7100
    else:
        track = modified.tracks[-1]
        _, clip = track_clips(track)
        apply(session, "update_audio_clip", track_id=track.id, clip_id=clip.id,
              changes={"start_tick": 150, "sample_anchor": None})
        modified = session.project
    session = ProjectSession(modified)
    before = session.project
    command = request(session, remove_marker=True)
    with pytest.raises(ValueError, match=reason):
        plan_section_clear(session.project, command["section_id"])
    with pytest.raises(ValueError, match=reason):
        session.apply(command, session.revision)
    assert session.revision == before.revision and sessions_equal(session.project, before)


def test_frozen_note_track_requires_thaw_and_keeps_the_print(printed):
    project, _, output, freeze = printed
    session = ProjectSession(project)
    session.apply(freeze, session.revision)
    mark(session, start=480, end=960)
    before = session.project
    pcm = output.read_bytes()
    with pytest.raises(ValueError, match="Thaw"):
        session.apply(request(session), session.revision)
    assert sessions_equal(session.project, before) and output.read_bytes() == pcm


def test_cli_dry_run_counts_and_revision_then_write_new_output(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    session, _ = audio_score(tmp_path, midi=True)
    command = request(session, True)
    schema_path = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(command)
    original = save_project(session.project, tmp_path / "original.json")
    old = original.read_bytes()
    dest = tmp_path / "cleared.json"
    baseline = {p.name for p in tmp_path.iterdir()}
    base = ["section-clear", str(original), "--id", command["section_id"], "--remove-marker"]
    assert cli([*base, "--preview"]) == 0
    reported = json.loads(capsys.readouterr().out)
    assert reported["notes"] == reported["clips"] == 2 and reported["crossfades"] == 1
    assert reported["revision"] == session.revision and reported["remove_marker"] is True
    assert {p.name for p in tmp_path.iterdir()} == baseline and old == original.read_bytes()
    assert cli([*base, "-o", str(dest), "--expected-revision", str(session.revision - 1)]) != 0
    assert not dest.exists()
    assert cli([*base, "-o", str(dest), "--expected-revision", str(reported["revision"])]) == 0
    after = dest.read_bytes()
    assert not sections(load_project(dest))
    assert cli([*base, "-o", str(dest)]) != 0 and after == dest.read_bytes()
    assert cli([*base, "-o", str(original)]) != 0 and old == original.read_bytes()


def test_empty_section_suggests_marker_only_command(tmp_path):
    session, _ = audio_score(tmp_path)
    before = mark(session, start=240, end=360, name="Empty")
    empty = sections(before)[1]
    with pytest.raises(ValueError, match="Remove section"):
        plan_section_clear(before, empty.id, remove_marker=True)
    assert sessions_equal(session.project, before)


def test_desktop_review_cancel_confirm_remove_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, _ = audio_score(tmp_path, midi=True)
    original = save_project(session.project, tmp_path / "desktop.json")
    selections = iter(("Cancel", "Clear, keep marker", "Clear and remove marker"))
    real_review = QMessageBox.exec

    def review(box):
        assert box.text().startswith("Clear 2 MIDI notes and 2 audio clips")
        assert "Two crossfaded clips: 0 notes, 2 clips, 1 crossfades" in box.detailedText()
        assert box.defaultButton().text() == "Cancel"
        clicked = next(x for x in box.buttons() if x.text() == next_choice)
        QTimer.singleShot(0, clicked.click)
        return real_review(box)

    def dialog_run(dialog):
        assert not dialog.clear_media.isEnabled()
        dialog.list.setCurrentRow(0)
        assert dialog.clear_media.isEnabled()
        dialog.clear_media.click()
        if next_choice.startswith("Clear"):
            assert "Section contents cleared" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(SectionDialog, "exec", dialog_run)
    monkeypatch.setattr(QMessageBox, "exec", review)
    next_choice = None

    def exercise(_):
        nonlocal next_choice
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            for next_choice in selections:
                actions["Arrangement sections..."].trigger()
                updated = window.controller.project
                if next_choice == "Cancel":
                    assert updated.revision == session.revision and sessions_equal(updated, session.project)
                    continue
                assert not track_clips(updated.tracks[-1])
                assert len(sections(updated)) == (0 if next_choice == "Clear and remove marker" else 1)
                actions["Undo"].trigger()
                assert sessions_equal(window.controller.project, session.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
