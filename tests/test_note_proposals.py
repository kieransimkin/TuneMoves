"""Scoped MIDI proposal acceptance through CLI, Qt and native render."""
import json
import os
from pathlib import Path
import wave

import pytest

from tunemoves.cli import main as cli
from tunemoves.core import MidiEvent, Track, load_project, new_project, save_project
from tunemoves.core.commands import ProjectSession
from tunemoves.core.note_patch import (
    PROPOSAL, deterministic_proposal, make_context, preview, read_json,
)


def score():
    p = new_project("Private title")
    t = Track("Lead containing a private label")
    other = Track("Unselected")
    t.add_note(60, 120, 100, channel=1)
    t.add_note(62, 240, 85, channel=1)
    t.add_note(64, 400, 200, channel=1)
    t.add_note(65, 240, 85, channel=0)
    t.events.insert(0, MidiEvent(0, {"type": "control_change", "channel": 1, "control": 64, "value": 0}))
    other.add_note(69, 240, 100)
    p.tracks = [t, other]
    return p, t


def proposal(context, *operations):
    return {"schema": PROPOSAL, "pin": context["pin"], "operations": list(operations)}


def test_patch_uses_original_refs_and_commits_as_one_undoable_edit():
    p, t = score()
    context = make_context(p, t.id, 100, 480, 1)
    full_before = p.to_dict()
    a, b = context["notes"]
    result = preview(p, context, proposal(context,
        {"op": "remove", "id": a["id"]},
        {"op": "change", "id": b["id"], "set": {"pitch": 66, "start_tick": 230}},
        {"op": "add", "note": {"pitch": 70, "start_tick": 350, "end_tick": 400}},
    ))
    assert p.to_dict() == full_before
    assert [row["op"] for row in result.changes] == ["remove", "change", "add"]
    assert len(result.review_sha256) == 64
    assert [n.pitch for n in result.candidate.tracks[0].notes()] == [66, 65, 70, 64]
    assert result.candidate.tracks[0].events[0] == t.events[0]
    assert result.candidate.tracks[1].to_dict() == p.tracks[1].to_dict()
    session = ProjectSession(p)
    actual = session.apply(result.command, expected_revision=0)
    assert actual.to_dict() == result.candidate.to_dict()
    assert session.undo(expected_revision=1).tracks == p.tracks
    assert session.redo(expected_revision=2).tracks == actual.tracks


def test_unknown_operations_bad_values_and_forged_scope_are_rejected_atomically():
    p, t = score()
    context = make_context(p, t.id, 100, 480, 1)
    a, b = context["notes"]
    invalid = [
        {"op": "set_tempo", "bpm": 85},
        {"op": "change", "id": a["id"], "set": {"channel": 3}},
        {"op": "change", "id": a["id"], "set": {"pitch": True}},
        {"op": "add", "note": {"pitch": 70, "start_tick": 480, "end_tick": 500}},
        {"op": "change", "id": b["id"], "set": {"start_tick": 50}},
        {"op": "remove", "id": "note:96:97"},
    ]
    saved = p.to_dict()
    for operation in invalid:
        with pytest.raises(ValueError):
            preview(p, context, proposal(context, operation))
        assert p.to_dict() == saved
    first = {"op": "change", "id": a["id"], "set": {"velocity": 110}}
    for extra in (invalid[0], first):
        with pytest.raises(ValueError):
            preview(p, context, proposal(context, first, extra))
        assert p.to_dict() == saved
    with pytest.raises(ValueError, match="stale"):
        preview(p, {**context, "scope": {**context["scope"], "end_tick": 600}},
                proposal(context, {"op": "remove", "id": a["id"]}))
    altered = ProjectSession(p).apply({"type": "set_tempo", "tick": 0, "bpm": 130}, expected_revision=0)
    with pytest.raises(ValueError, match="stale"):
        preview(altered, context, proposal(context, {"op": "remove", "id": a["id"]}))
    with pytest.raises(ValueError, match="nested"):
        preview(p, context, proposal(context, {"op": "add", "note": {
            "pitch": 60, "start_tick": 150, "end_tick": 200,
        }}))


def test_cli_review_fingerprint_rejects_changed_proposal(tmp_path, capsys):
    p, t = score()
    project_path = save_project(p, tmp_path / "original.tunemoves.json")
    original = project_path.read_bytes()
    context_path = tmp_path / "context.json"
    args = [str(project_path), "--track", t.id, "--start-tick", "100", "--end-tick", "480",
            "--channel", "2", "-o", str(context_path)]
    assert cli(["note-context", *args]) == 0
    capsys.readouterr()
    raw = context_path.read_text(encoding="utf-8")
    assert "Private title" not in raw and "private label" not in raw and "instrument" not in raw
    context = json.loads(raw)
    proposal_path = tmp_path / "proposal.json"
    proposal_path.write_text(json.dumps(deterministic_proposal(context, transpose=3, velocity=5)), encoding="utf-8")
    shared = [str(project_path), str(context_path), str(proposal_path)]
    assert cli(["note-preview", *shared]) == 0
    viewed = json.loads(capsys.readouterr().out)
    out = tmp_path / "new.tunemoves.json"
    approved = proposal_path.read_bytes()
    changed = json.loads(approved)
    changed["operations"][0]["set"]["pitch"] += 1
    proposal_path.write_text(json.dumps(changed), encoding="utf-8")
    apply = ["note-apply", *shared, "--review-sha", viewed["review_sha256"], "-o", str(out)]
    assert cli(apply) == 2 and not out.exists()
    proposal_path.write_bytes(approved)
    assert cli(apply) == 0
    assert cli(apply) == 2
    assert load_project(out).revision == 1 and project_path.read_bytes() == original


def test_local_grid_is_region_relative_and_preserves_duration():
    p, track = score()
    context = make_context(p, track.id, 100, 480, 1)
    local = deterministic_proposal(context, grid=80, velocity=8)
    result = preview(p, context, local)
    assert [(row["after"]["start_tick"], row["after"]["end_tick"], row["after"]["velocity"])
            for row in result.changes] == [(100, 200, 104), (260, 345, 104)]
    assert [note.start_tick for note in result.candidate.tracks[0].notes() if note.channel == 0] == [240]
    with pytest.raises(ValueError, match="1-64"):
        preview(p, context, deterministic_proposal(context))


def test_json_rejects_duplicates_nan_and_unbounded_files(tmp_path):
    file = tmp_path / "proposal.json"
    for raw in (b'{"pin":"first","pin":"second"}', b'{"x":NaN}', b"x" * 131073, b"[]"):
        file.write_bytes(raw)
        with pytest.raises(ValueError):
            read_json(file)


def test_windows_native_menu_previews_and_saves_a_separate_audition_copy(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.note_proposal import NoteProposalDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["note-proposal-test"])
    p, _ = score()
    path = save_project(p, tmp_path / "original.tunemoves.json")
    audition = tmp_path / "audition.tunemoves.json"
    before = path.read_bytes()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(audition), ""))
    errors = []

    def interact():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, NoteProposalDialog) and w.isVisible()]
        try:
            assert not dialog.apply.isEnabled()
            dialog.channel.setValue(2)
            dialog.end.setValue(480)
            dialog.semitones.setValue(2)
            dialog.local_preview()
            assert "pitch 60" in dialog.diff.toPlainText() and "pitch 62" in dialog.diff.toPlainText()
            dialog.save_audition()
            detached = load_project(audition)
            assert detached.id != p.id and detached.revision == 0
            assert before == path.read_bytes()
            dialog.apply.click()
        except Exception as error:
            errors.append(error)
            dialog.reject()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "note proposal" in a.text().replace("&", "")]
            QTimer.singleShot(5, interact)
            action.trigger()
            if errors:
                raise errors[0]
            assert window.controller.session.revision == 1
            assert window.controller.session.can_undo
            assert path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0


def test_optional_real_vst_renders_reviewed_note_variation(tmp_path):
    installed = os.environ.get("TUNEMOVES_TEST_VST3")
    if not installed:
        pytest.skip("Set TUNEMOVES_TEST_VST3 to the portable instrument")
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin
    from tunemoves.render import render_project

    plugin = Path(installed)
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    name = inspect_plugin(plugin, python=python)["names"][0]
    p = new_project("Native proposal")
    track = Track("OB-Xf", instrument=capture_instrument(plugin, name, python=python))
    track.add_note(60, 120, 480)
    track.add_note(64, 720, 480)
    p.tracks = [track]
    context = make_context(p, track.id, 0, 1440, 0)
    result = preview(p, context, deterministic_proposal(context, transpose=7))
    render = render_project(result.candidate, tmp_path / "reviewed-variation.wav",
                            cache_dir=tmp_path / "cache", vst_python=python, tail_seconds=0.3)
    receipt = json.loads(render.track_receipts[0].receipt_path.read_bytes())
    assert [data[1][1] for data in receipt["identity"]["events"] if data[1][0] == 0x90] == [67, 71]
    with wave.open(str(render.path), "rb") as audio:
        assert audio.getnchannels() == 2 and audio.getnframes() == 74400
        audio.setpos(6000)
        assert any(audio.readframes(8192))
