"""Reviewed mixed-meter fitting uses exact authored beat starts."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_reviewed_downbeats import downbeat_project as downbeat_project
from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import track_clips
from tunemoves.core.beat_audition import render_audition
from tunemoves.core.commands import ProjectSession
from tunemoves.core.timing import MeterChange
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence


def mixed_fixture(original, track, clip, report):
    session = ProjectSession(original)
    project = session.apply({"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 7, "denominator": 8},
        {"tick": 1680, "numerator": 4, "denominator": 4},
    ]}, session.revision)
    data = json.loads(report.read_bytes())
    data["source_reports"][0]["hypotheses"][0]["downbeats"] = [0, 3.5, 5.5, 7.5, 9.5]
    report.write_text(json.dumps(data), encoding="utf-8")
    return session, project, read_evidence(project, track, clip, report)


def test_mixed_eighths_and_quarters_align_without_retiming_reference(downbeat_project):
    original, track, clip, report = downbeat_project
    session, project, evidence = mixed_fixture(original.project, track, clip, report)
    summary, command = preview_grid(project, track, clip, evidence, 0, 0, None,
                                    project_bar=1, notated_beats=True)
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_bytes()))
    validator.validate(command)
    assert not validator.is_valid({**command, "project_beat": 0})
    assert summary["first_project_tick"] == 0
    assert summary["minimum_bpm"] == 60 and summary["maximum_bpm"] == 120
    assert summary["max_timing_error_us"] == 0
    assert summary["downbeat_review"]["aligned_bar_starts"] == 5
    after = session.apply(command, project.revision)
    assert after.meter_changes == project.meter_changes
    assert track_clips(after.tracks[0]) == track_clips(project.tracks[0])
    assert [after.tempo_map.to_samples(tick,8000) for tick in (0, 240, 1440, 1680, 2160)] == [
        0, 4000, 24000, 28000, 32000
    ]
    assert after.metadata["reviewed_beat_grid"]["beat_unit"] == "notated"
    audition = render_audition(project, track, clip, 0, "proposed", command, meter_clicks=True)
    assert audition.accented_samples == (0, 28000, 44000)
    assert audition.click_samples[:10] == tuple(range(0,40000,4000))
    assert session.undo(after.revision).tempo_changes == project.tempo_changes


def test_off_quarter_integer_anchors_are_supported_but_not_fractional_ticks(downbeat_project):
    session, track, clip, report = downbeat_project
    project = session.apply({"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 7, "denominator": 8}
    ]}, session.revision)
    evidence = read_evidence(project, track, clip, report)
    result, _ = preview_grid(project, track, clip, evidence, 0, 4, None, project_bar=2, notated_beats=True)
    assert result["first_project_tick"] == 1680 and result["minimum_bpm"] == 60
    with pytest.raises(ValueError, match="between quarter notes"):
        preview_grid(project, track, clip, evidence, 0, 4, None, project_bar=2)
    with pytest.raises(ValueError, match="requires a reported downbeat"):
        preview_grid(project, track, clip, evidence, 0, 4, 4, notated_beats=True)
    project.ticks_per_beat = 7
    project.meter_changes = [MeterChange(0, 7, 8)]
    with pytest.raises(ValueError, match="between MIDI ticks"):
        preview_grid(project, track, clip, evidence, 0, 0, None, project_bar=1, notated_beats=True)


def test_cli_fits_notated_units_and_fingerprints_the_mode(downbeat_project, capsys):
    original, track, clip, report = downbeat_project
    _, project, _ = mixed_fixture(original.project, track, clip, report)
    source = save_project(project, report.parent / "mixed.json")
    output = report.parent / "fitted.json"
    common = [str(source), str(report), "--track", track, "--clip", clip,
              "--candidate", "0", "--start-index", "0", "--project-bar", "1"]
    assert main(["beat-grid-review", *common, "--notated-beats"]) == 0
    new = json.loads(capsys.readouterr().out)
    assert main(["beat-grid-review", *common]) == 0
    old = json.loads(capsys.readouterr().out)
    assert old["preview_sha256"] != new["preview_sha256"]
    assert main(["beat-grid-apply",*common,"--notated-beats","--expected-preview",old["preview_sha256"],
                 "--output",str(output)]) == 2
    assert not output.exists()
    assert main(["beat-grid-apply",*common,"--notated-beats","--expected-preview",new["preview_sha256"],
                 "--output",str(output)]) == 0
    assert load_project(output).tempo_map.to_samples(1680,8000) == 28000


def test_native_dialog_enables_meter_audition_when_notated_fit_selected(downbeat_project):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication(["notated-fit-test"])
    original, track, clip, report = downbeat_project
    _, project, evidence = mixed_fixture(original.project, track, clip, report)
    dialog = BeatGridDialog(None, project, track, clip, evidence)
    dialog.bar_mode.setChecked(True)
    dialog.notated_beats.setChecked(True)
    assert dialog.audition.meter_clicks.isChecked()
    assert dialog.apply_button.isEnabled()
    assert "20 notated beats" in dialog.summary.text()
    dialog.apply_button.click()
    assert dialog.result() == 1 and dialog.command["beat_unit"] == "notated"
    assert app is QApplication.instance()
