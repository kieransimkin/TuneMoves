"""Suggest sustained changes from complete groups, never one-off bars."""
from itertools import accumulate
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import session_with_clip, wav
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.beat_audition import render_audition
from tunemoves.core.timing import MeterChange
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence

RUNS = [7, 7, 7, 5, 5, 5, 7, 7, 7]


@pytest.fixture
def mixed_project(tmp_path):
    audio = wav(tmp_path / "reference.wav", [0] * 144000, rate=8000)
    session, track = session_with_clip(audio)
    clip, = track_clips(session.project.tracks[0])
    project = session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                             "changes": {"sample_anchor": {"sample": 0, "sample_rate": 48000}}},
                            session.revision)
    asset = audio_assets(project)[clip.asset_id]
    report = tmp_path / "mixed-rhythm.json"
    return session, track, clip.id, asset, report


def evidence_for(mixed_project, runs=RUNS, *, tail=2, offset=0):
    session, track, clip, asset, report = mixed_project
    payload = {"format": "stemlab.rhythm-evidence.v1", "schema_version": 1,
               "input": {"kind": "saved_model_result", "name": "fixture",
                         "clock_basis": "original_audio_source_seconds_claimed_by_model",
                         "metadata": {"source_sha256": asset.sha256,
                                      "source_binding_status": "provided_by_detector"}},
               "hypotheses": [{"detector": "model",
                               "grid_seconds": [offset + i / 4 for i in range(sum(runs) + tail + 1)],
                               "downbeats": [offset + i / 4 for i in [0, *accumulate(runs)]]}]}
    report.write_text(json.dumps(payload), encoding="utf-8")
    return read_evidence(session.project, track, clip, report)


def test_suggests_three_sustained_runs_and_auditions_the_transition(mixed_project):
    session, track, clip, _, _ = mixed_project
    p = session.project
    evidence = evidence_for(mixed_project)
    args = (p, track, clip, evidence, 0, 0, None)
    with pytest.raises(ValueError, match="constant meter"):
        preview_grid(*args, project_bar=1, suggest_meter_unit=8)
    result, command = preview_grid(*args, project_bar=1, suggest_meter_unit=8, allow_meter_changes=True)
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_bytes()))
    validator.validate(command)
    assert not validator.is_valid({k: v for k, v in command.items() if k != "suggest_meter_unit"})
    assert result["meter_suggestion"]["complete_groups"] == 9
    segments = result["meter_suggestion"]["segments"]
    assert [(s["start_bar"], s["numerator"], s["start_tick"]) for s in segments] == [
        (1, 7, 0), (4, 5, 5040), (7, 7, 8640)
    ]
    assert result["downbeat_review"]["aligned_bar_starts"] == 10
    assert result["minimum_bpm"] == result["maximum_bpm"] == 120
    assert p.meter_changes == [MeterChange()]
    proposed = render_audition(p, track, clip, 0, "proposed", command, meter_clicks=True)
    assert proposed.accented_samples == (0, 14000, 28000, 42000)
    after = session.apply(command, p.revision)
    assert after.meter_changes == [MeterChange(0, 7, 8), MeterChange(5040, 5, 8), MeterChange(8640, 7, 8)]
    assert track_clips(after.tracks[0]) == track_clips(p.tracks[0])
    assert after.metadata["reviewed_beat_grid"]["meter_suggestion"]["segments"] == segments
    undone = session.undo(after.revision)
    assert undone.meter_changes == p.meter_changes and undone.tempo_changes == p.tempo_changes


def test_later_anchor_extends_the_first_signature_into_the_lead_in(mixed_project):
    session, track, clip, _, _ = mixed_project
    evidence = evidence_for(mixed_project, offset=1.75)
    result, command = preview_grid(session.project, track, clip, evidence, 0, 0, None, project_bar=2,
                                   suggest_meter_unit=8, allow_meter_changes=True)
    assert result["first_project_tick"] == 1680
    assert [(s["start_bar"], s["first_evidence_bar"], s["start_tick"])
            for s in result["meter_suggestion"]["segments"]] == [
        (1, 2, 0), (5, 5, 6720), (8, 8, 10320)
    ]
    edited = session.apply(command, session.revision)
    assert edited.tempo_map.to_samples(1680, 8000) == 14000
    assert edited.tempo_map.to_samples(6720, 8000) == 56000


@pytest.mark.parametrize(("runs", "tail", "message"), [
    ([7, 7, 7, 5, 7, 7, 7], 0, "three complete bars"),
    ([7, 7, 7, 5, 5], 0, "three complete bars"),
    ([7, 7, 7, 5, 5, 5], 5, "after its last reported downbeat"),
])
def test_rejects_one_off_runs_and_unmatched_complete_tail(mixed_project, runs, tail, message):
    session, track, clip, _, _ = mixed_project
    evidence = evidence_for(mixed_project, runs, tail=tail)
    with pytest.raises(ValueError, match=message):
        preview_grid(session.project, track, clip, evidence, 0, 0, None, project_bar=1,
                     suggest_meter_unit=8, allow_meter_changes=True)
    assert session.project.meter_changes == [MeterChange()]


def test_cli_requires_explicit_mode_and_fingerprints_segments(mixed_project, capsys):
    session, track, clip, _, report = mixed_project
    evidence_for(mixed_project)
    p = save_project(session.project, report.parent / "song.json")
    output = report.parent / "suggested.json"
    args = [str(p), str(report), "--track", track, "--clip", clip,
            "--candidate", "0", "--start-index", "0", "--project-bar", "1"]
    assert main(["beat-grid-review", *args, "--allow-meter-changes"]) == 2
    assert main(["beat-grid-review", *args, "--suggest-meter-unit", "8"]) == 2
    assert main(["beat-grid-review", *args, "--suggest-meter-unit", "8", "--allow-meter-changes"]) == 0
    expected = json.loads(capsys.readouterr().out)["preview_sha256"]
    assert main(["beat-grid-apply", *args, "--suggest-meter-unit", "8", "--allow-meter-changes",
                 "--expected-preview", expected, "--output", str(output)]) == 0
    assert [m.numerator for m in load_project(output).meter_changes] == [7, 5, 7]


def test_native_review_shows_all_runs_before_apply(mixed_project):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication(["mixed-meter-review-test"])
    session, track, clip, _, _ = mixed_project
    evidence = evidence_for(mixed_project)
    dialog = BeatGridDialog(None, session.project, track, clip, evidence)
    dialog.bar_mode.setChecked(True)
    dialog.suggest_meter.setChecked(True)
    dialog.detector_unit.setCurrentIndex(dialog.detector_unit.findData(8))
    assert not dialog.apply_button.isEnabled()
    dialog.allow_meter_changes.setChecked(True)
    assert dialog.apply_button.isEnabled()
    assert dialog.meter_segments.toPlainText().splitlines() == [
        "Bar 1: 7/8, 3 complete observed bars",
        "Bar 4: 5/8, 3 complete observed bars",
        "Bar 7: 7/8, 3 complete observed bars",
    ]
    dialog.apply_button.click()
    assert dialog.command["allow_meter_changes"] and session.project.meter_changes == [MeterChange()]
    assert app is QApplication.instance()
