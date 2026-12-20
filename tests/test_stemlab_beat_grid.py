"""Source identity, reviewed phase, precise tempo and undo for StemLab grids."""
from fractions import Fraction
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import session_with_clip, wav
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.commands import RevisionConflictError
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence


@pytest.fixture
def review(tmp_path):
    path = wav(tmp_path / "clock.wav", [0] * 24_000, rate=8000)
    session, track = session_with_clip(path)
    clip, = track_clips(session.project.tracks[0])
    session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                   "changes": {"sample_anchor": {"sample": 23999, "sample_rate": 48000},
                               "source_start": 800, "source_end": 20_000}}, session.revision)
    asset = audio_assets(session.project)[clip.asset_id]
    evidence = {"format": "stemlab.rhythm-evidence.v1", "schema_version": 1,
                "input": {"kind": "audio", "clock_basis": "audio_source_seconds", "sha256": asset.sha256,
                          "name": "click", "metadata": {"sample_rate": 8000, "channels": asset.channels,
                                                       "frames": 24000}},
                "hypotheses": [{"detector": "peak", "bpm": 99, "grid_seconds": [0, .1, .6, 1.08, 1.6, 2.7]}]}
    report = tmp_path / "rhythm.json"
    report.write_text(json.dumps({"format": "stemlab.rhythm-comparison.v1", "schema_version": 1,
                                  "source_reports": [evidence], "offsets_confirmed_by_user": {"click": 90}}))
    return session, track, clip.id, report, evidence, path


def test_exact_trimmed_grid_is_one_undoable_edit(review):
    session, track, clip, report, _, _ = review
    before = session.project
    evidence = read_evidence(before, track, clip, report)
    summary, command = preview_grid(before, track, clip, evidence, 0, 1, 1)
    assert summary["beats"] == 4 and summary["max_timing_error_us"] <= .5
    assert command["source_samples"] == [800, 4800, 8640, 12800]
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(command)
    after = session.apply(command, before.revision)
    timeline = after.tempo_map
    for quarter, sample in enumerate(command["source_samples"], 1):
        when = Fraction(23999, 48000) + Fraction(sample - 800, 8000)
        assert abs(timeline.seconds_fraction(quarter * after.ticks_per_beat) - when) <= Fraction(1, 2_000_000)
    assert track_clips(after.tracks[0]) == track_clips(before.tracks[0])
    assert after.meter_changes == before.meter_changes
    assert after.metadata["reviewed_beat_grid"]["report_sha256"] == summary["report_sha256"]
    assert timeline.seconds_fraction(5 * after.ticks_per_beat) - timeline.seconds_fraction(
        4 * after.ticks_per_beat) == Fraction(52, 100)
    with pytest.raises(RevisionConflictError):
        session.apply(command, before.revision)
    undone = session.undo(after.revision)
    assert undone.tempo_changes == before.tempo_changes
    assert "reviewed_beat_grid" not in undone.metadata
    redone = session.redo(undone.revision)
    edited = session.apply({"type": "set_tempo", "tick": 0, "bpm": 100}, redone.revision)
    assert "reviewed_beat_grid" not in edited.metadata


def test_invalid_evidence_and_phase_leave_project_untouched(review):
    session, track, clip, report, source, path = review
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    with pytest.raises(ValueError, match="trim"):
        preview_grid(project, track, clip, evidence, 0, 0, 1)
    with pytest.raises(ValueError, match="time zero"):
        preview_grid(project, track, clip, evidence, 0, 1, 0)
    with pytest.raises(ValueError, match="between 3"):
        preview_grid(project, track, clip, evidence, 0, 3, 2)
    report.write_text('{"format": 1, "format": 2}')
    with pytest.raises(ValueError, match="Duplicate"):
        read_evidence(project, track, clip, report)
    report.write_text(json.dumps({**source, "input": {**source["input"], "sha256": "0" * 64}}))
    with pytest.raises(ValueError, match="bound"):
        read_evidence(project, track, clip, report)
    report.write_text(json.dumps(source))
    path.write_bytes(path.read_bytes()[:-1] + b"x")
    with pytest.raises(ValueError, match="changed"):
        read_evidence(project, track, clip, report)
    assert session.project.to_dict() == project.to_dict()


def test_saved_model_uses_bound_events_not_nominal_bpm(review):
    session, track, clip, report, source, _ = review
    digest = source["input"]["sha256"]
    source["input"] = {"kind": "saved_model_result",
                       "clock_basis": "original_audio_source_seconds_claimed_by_model",
                       "sha256": "1" * 64, "metadata": {"source_sha256": digest}}
    report.write_text(json.dumps(source))
    with pytest.raises(ValueError, match="bound"):
        read_evidence(session.project, track, clip, report)
    source["input"]["metadata"]["source_binding_status"] = "provided_by_detector"
    report.write_text(json.dumps(source))
    evidence = read_evidence(session.project, track, clip, report)
    preview, _ = preview_grid(session.project, track, clip, evidence, 0, 1, 1)
    assert preview["minimum_bpm"] < 120 < preview["maximum_bpm"]


def test_cli_applies_only_exact_review_and_new_output(review, capsys):
    session, track, clip, report, _, _ = review
    project = save_project(session.project, report.parent / "mix.json")
    out = report.parent / "reviewed.json"
    args = [str(project), str(report), "--track", track, "--clip", clip]
    assert main(["beat-grid-candidates", *args]) == 0
    assert json.loads(capsys.readouterr().out)["candidates"][0]["source_samples"][1] == 800
    args += ["--candidate", "0", "--start-index", "1", "--project-beat", "1"]
    assert main(["beat-grid-review", *args]) == 0
    preview = json.loads(capsys.readouterr().out)
    apply = ["beat-grid-apply", *args, "--output", str(out), "--expected-preview"]
    assert main([*apply, "bad"]) == 2 and not out.exists()
    assert main([*apply, preview["preview_sha256"]]) == 0
    assert load_project(out).metadata["reviewed_beat_grid"]["beats"] == 4
    assert main([*apply, preview["preview_sha256"]]) == 2
    assert load_project(project).to_dict() == session.project.to_dict()


def test_review_dialog_disables_apply_on_invalid_phase(review):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication

    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication([])
    session, track, clip, report, _, _ = review
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    dialog = BeatGridDialog(None, project, track, clip, evidence)
    assert dialog.event.value() == 1 and dialog.apply_button.isEnabled()
    dialog.quarter.setValue(0)
    assert not dialog.apply_button.isEnabled()
    assert "time zero" in dialog.summary.text()
    dialog.quarter.setValue(1)
    dialog.apply_button.click()
    assert dialog.command["project_beat"] == dialog.result() == 1
    assert app is QApplication.instance()


def test_desktop_action_verifies_then_commits_one_reviewed_edit(review, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    import time

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow

    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    session, _, _, report, _, _ = review
    app = QApplication.instance() or QApplication(["beat-grid-action-test"])
    project = session.project
    saved = save_project(project, report.parent / "native.json")
    original = saved.read_bytes()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(report), ""))

    def confirm(dialog):
        assert dialog.apply_button.isEnabled()
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(BeatGridDialog, "exec", confirm)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            window.beat_grid_action.trigger()
            assert window.job_kind == "beat-grid"
            limit = time.monotonic() + 8
            while window.controller.project.revision == project.revision:
                assert time.monotonic() < limit, window.statusBar().currentMessage()
                QTest.qWait(20)
            assert window.controller.project.revision == project.revision + 1
            assert window.controller.project.metadata["reviewed_beat_grid"]["beats"] == 4
            assert track_clips(window.controller.project.tracks[0]) == track_clips(project.tracks[0])
            assert saved.read_bytes() == original
            window.edit({"type": "undo"})
            assert window.controller.project.tempo_changes == project.tempo_changes
        finally:
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert desktop_main([str(saved)]) == 0
