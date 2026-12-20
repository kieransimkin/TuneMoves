"""Conservative report-driven meter suggestions remain explicit and reversible."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_reviewed_downbeats import downbeat_project as downbeat_project
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import track_clips
from tunemoves.core.beat_audition import render_audition
from tunemoves.core.timing import MeterChange
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence


def evidence_with(session, track, clip, report, estimates):
    contents = json.loads(report.read_bytes())
    contents["source_reports"][0]["hypotheses"][0]["downbeats"] = estimates
    report.write_text(json.dumps(contents), encoding="utf-8")
    return read_evidence(session.project, track, clip, report)


def test_suggestion_uses_explicit_beat_unit_and_applies_meter_with_tempo(downbeat_project):
    session, track, clip, report = downbeat_project
    p = session.project
    evidence = evidence_with(session, track, clip, report, [0, 3, 6, 9])
    assert session.project.meter_changes == [MeterChange()]
    result, command = preview_grid(p, track, clip, evidence, 0, 0, None, project_bar=1, suggest_meter_unit=8)
    assert result["meter_suggestion"] == {
        "numerator": 6, "denominator": 8, "complete_groups": 3, "replaces_entire_meter_map": True
    }
    other, _ = preview_grid(p, track, clip, evidence, 0, 0, None, project_bar=1, suggest_meter_unit=4)
    assert other["meter_suggestion"]["denominator"] == 4
    assert other["preview_sha256"] != result["preview_sha256"]
    assert result["downbeat_review"]["aligned_bar_starts"] == 4
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(command)
    current = render_audition(p, track, clip, 0, "current", meter_clicks=True)
    proposed = render_audition(p, track, clip, 0, "proposed", command, meter_clicks=True)
    assert current.accented_samples == (0, 16000, 32000)
    assert proposed.accented_samples == (0, 24000)
    assert session.project.meter_changes == [MeterChange()]
    after = session.apply(command, p.revision)
    assert after.meter_changes == [MeterChange(0, 6, 8)]
    assert after.tempo_map.to_samples(1440, 8000) == 24000
    assert track_clips(p.tracks[0]) == track_clips(after.tracks[0])
    assert after.metadata["reviewed_beat_grid"]["meter_suggestion"] == result["meter_suggestion"]
    undone = session.undo(after.revision)
    assert undone.meter_changes == p.meter_changes and undone.tempo_changes == p.tempo_changes


@pytest.mark.parametrize(("estimates", "message"), [
    ([0, 3, 6], "at least four"),
    ([0, 2, 5, 7], "equal groups"),
    ([0, 2.12, 4, 6], "do not match"),
    ([0, 2, 2.01, 4, 6], "equal groups"),
])
def test_sparse_mixed_unmatched_and_ambiguous_evidence_does_not_suggest_meter(downbeat_project, estimates, message):
    session, track, clip, report = downbeat_project
    evidence = evidence_with(session, track, clip, report, estimates)
    with pytest.raises(ValueError, match=message):
        preview_grid(session.project, track, clip, evidence, 0, 0, None, project_bar=1, suggest_meter_unit=8)
    assert session.project.meter_changes == [MeterChange()]


def test_cli_rejects_unreviewed_meter_choice_and_applies_exact_report(downbeat_project, capsys):
    session, track, clip, report = downbeat_project
    evidence_with(session, track, clip, report, [0, 3, 6, 9])
    source = save_project(session.project, report.parent / "source.json")
    out = report.parent / "meter.json"
    args = [str(source), str(report), "--track",track,"--clip",clip,
            "--candidate","0","--start-index","0","--project-bar","1"]
    assert main(["beat-grid-review",*args,"--suggest-meter-unit","8"]) == 0
    review = json.loads(capsys.readouterr().out)
    common = ["beat-grid-apply",*args,"--expected-preview",review["preview_sha256"],"--output",str(out)]
    assert main([*common,"--suggest-meter-unit","4"]) == 2 and not out.exists()
    assert main([*common,"--suggest-meter-unit","8"]) == 0
    assert load_project(out).meter_changes == [MeterChange(0,6,8)]


def test_native_review_waits_for_a_deliberate_beat_unit_choice(downbeat_project):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication(["meter-suggestion-test"])
    session, track, clip, report = downbeat_project
    p = session.project
    evidence = evidence_with(session, track, clip, report, [0, 3, 6, 9])
    dialog = BeatGridDialog(None, p, track, clip, evidence)
    dialog.bar_mode.setChecked(True)
    dialog.suggest_meter.setChecked(True)
    assert not dialog.apply_button.isEnabled()
    dialog.detector_unit.setCurrentIndex(dialog.detector_unit.findData(8))
    assert dialog.apply_button.isEnabled()
    assert "Suggested 6/8" in dialog.summary.text() and dialog.audition.meter_clicks.isChecked()
    assert dialog.apply_button.text() == "Apply tempo and replace meter"
    dialog.apply_button.click()
    assert dialog.command["suggest_meter_unit"] == 8 and dialog.result() == 1
    assert session.project.meter_changes == [MeterChange()]
    assert app is QApplication.instance()
