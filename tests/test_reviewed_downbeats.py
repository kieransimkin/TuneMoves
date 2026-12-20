"""Source-bound downbeat placement is reviewed, not inferred meter."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import session_with_clip, wav
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.meter import MeterMap
from tunemoves.core.timing import MeterChange
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence


@pytest.fixture
def downbeat_project(tmp_path):
    audio = wav(tmp_path / "reference.wav", [0] * 80000, rate=8000)
    session, track = session_with_clip(audio)
    clip, = track_clips(session.project.tracks[0])
    project = session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                             "changes": {"sample_anchor": {"sample": 0, "sample_rate": 48000}}},
                            session.revision)
    asset = audio_assets(project)[clip.asset_id]
    payload = {"format": "stemlab.rhythm-comparison.v1", "schema_version": 1,
               "offsets_confirmed_by_user": {"candidate": 3},
               "source_reports": [{"format": "stemlab.rhythm-evidence.v1", "schema_version": 1,
                                   "input": {"kind": "saved_model_result", "name": "candidate",
                                             "clock_basis": "original_audio_source_seconds_claimed_by_model",
                                             "metadata": {"source_sha256": asset.sha256,
                                                          "source_binding_status": "provided_by_detector"}},
                                   "hypotheses": [{"detector": "model", "grid_seconds": [i / 2 for i in range(20)],
                                                   "downbeats": [0, 2.01, 4, 5.5, 6, 6.11, 8]}]}]}
    report = tmp_path / "evidence.json"
    report.write_text(json.dumps(payload), encoding="utf-8")
    return session, track, clip.id, report


def test_placement_reports_disagreement_and_preserves_meter(downbeat_project):
    session, track, clip, report = downbeat_project
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    summary, command = preview_grid(project, track, clip, evidence, 0, 4, None, project_bar=2)
    schema = Path(__file__).parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(command)
    assert command["project_beat"] == 4 and command["source_samples"][0] == 16000
    assert summary["downbeat_review"] == {
        "anchor_bar": 2, "anchor_downbeat_source_sample": 16080, "anchor_delta_samples": 80,
        "reported_downbeats": 6, "aligned_bar_starts": 4, "off_bar_estimates": 1,
        "unmatched_estimates": 1, "authored_bar_starts_without_match": 0,
    }
    after = session.apply(command, session.revision)
    assert after.meter_changes == project.meter_changes
    assert after.tempo_map.to_samples(1920, 8000) == 16000
    assert track_clips(after.tracks[0]) == track_clips(project.tracks[0])
    assert after.metadata["reviewed_beat_grid"]["downbeat_review"] == summary["downbeat_review"]
    edited = session.apply({"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 3, "denominator": 4}]}, session.revision)
    assert edited.metadata["reviewed_beat_grid"]["downbeat_review"]["meter_changed_after_review"]
    restored = session.undo(edited.revision)
    assert restored.metadata["reviewed_beat_grid"]["downbeat_review"] == summary["downbeat_review"]
    assert "reviewed_beat_grid" not in session.undo(restored.revision).metadata


def test_rejects_bad_phase_ambiguous_and_unbound(downbeat_project):
    session, track, clip, report = downbeat_project
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    with pytest.raises(ValueError, match="uniquely matches"):
        preview_grid(project, track, clip, evidence, 0, 5, None, project_bar=2)
    _, command = preview_grid(project, track, clip, evidence, 0, 4, None, project_bar=2)
    with pytest.raises(ValueError, match="starts the reviewed"):
        session.apply({**command, "anchor_bar": 3}, session.revision)
    with pytest.raises(ValueError, match="both"):
        session.apply({k: v for k, v in command.items() if k != "downbeat_source_samples"}, session.revision)
    with pytest.raises(ValueError, match="unambiguous"):
        session.apply({**command, "downbeat_source_samples": [16000, *command["downbeat_source_samples"]]},
                      session.revision)
    mixed = session.apply({"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 7, "denominator": 8}]}, session.revision)
    assert MeterMap([MeterChange(0, 7, 8)], 480).bar_start(2) == 1680
    with pytest.raises(ValueError, match="between quarter notes"):
        preview_grid(mixed, track, clip, evidence, 0, 4, None, project_bar=2)
    data = json.loads(report.read_bytes())
    data["source_reports"][0]["input"]["metadata"]["source_binding_status"] = "unverified"
    report.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="bound"):
        read_evidence(project, track, clip, report)


def test_cli_fingerprints_downbeat_review(downbeat_project, capsys):
    session, track, clip, report = downbeat_project
    source = save_project(session.project, report.parent / "song.json")
    target = report.parent / "reviewed.json"
    args = [str(source), str(report), "--track", track, "--clip", clip]
    assert main(["beat-grid-candidates", *args]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert {"event_index": 4, "downbeat_source_sample": 16080} in listing["candidates"][0]["downbeat_anchors"]
    args += ["--candidate", "0", "--start-index", "4", "--project-bar", "2"]
    assert main(["beat-grid-review", *args]) == 0
    value = json.loads(capsys.readouterr().out)
    assert value["downbeat_review"]["anchor_bar"] == 2
    apply = ["beat-grid-apply", *args, "--expected-preview", value["preview_sha256"], "--output", str(target)]
    report.write_text(report.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert main(apply) == 2 and not target.exists()
    assert main(["beat-grid-review", *args]) == 0
    new = json.loads(capsys.readouterr().out)
    apply[-3] = new["preview_sha256"]
    assert main(apply) == 0
    assert load_project(target).metadata["reviewed_beat_grid"]["downbeat_review"]["aligned_bar_starts"] == 4


def test_native_review_selects_a_bar_without_modifying_meter(downbeat_project):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication(["downbeat-review-test"])
    session, track, clip, report = downbeat_project
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    dialog = BeatGridDialog(None, project, track, clip, evidence)
    assert dialog.bar_mode.isEnabled()
    dialog.bar_mode.setChecked(True)
    dialog.downbeat.setCurrentIndex(dialog.downbeat.findData(4))
    dialog.bar.setValue(2)
    assert dialog.apply_button.isEnabled()
    assert "Bar 2, beat 1" in dialog.meter_label.text()
    assert "4/6 reported downbeats align" in dialog.summary.text()
    dialog.apply_button.click()
    assert dialog.result() == 1 and dialog.command["anchor_bar"] == 2
    assert session.project.meter_changes == project.meter_changes
    assert app is QApplication.instance()
