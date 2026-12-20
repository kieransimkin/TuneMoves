"""Authored compound/additive pulses through editing, audition and grid fit."""
from fractions import Fraction
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from test_mixed_meter_suggestion import mixed_project as mixed_project
from tunemoves.cli import main
from tunemoves.core import create_demo_project, load_project, save_project
from tunemoves.core.beat_audition import render_audition
from tunemoves.core.commands import ProjectSession
from tunemoves.core.freeze import performance_signature
from tunemoves.core.meter import MeterMap
from tunemoves.core.timing import MeterChange
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence
from tunemoves.midi import export_midi, import_midi


def schema(name):
    return Draft202012Validator(json.loads((Path(__file__).parents[1] / "schemas" / f"{name}.schema.json").read_bytes()))


def test_group_starts_seek_exactly_and_restart_at_mid_bar_change():
    meter = MeterMap([MeterChange(0, 7, 8, groups=[2, 2, 3]),
                      MeterChange(20, 6, 8, groups=[3, 3]),
                      MeterChange(41, 4, 4)], 7)
    assert list(meter.group_beats(0, 49)) == [
        (0, True), (7, False), (14, False), (20, True),
        (Fraction(61, 2), False), (41, True), (48, False),
    ]
    assert list(meter.group_beats(8, 20)) == [(14, False)]
    assert list(meter.group_beats(20, 20)) == []
    group = MeterMap([MeterChange(0, 6, 8, groups=[3, 3])], 7)
    bar_tick = group.bar_start(100_000)
    assert list(group.group_beats(bar_tick, bar_tick + 21)) == [
        (bar_tick, True), (bar_tick + Fraction(21, 2), False),
    ]


@pytest.mark.parametrize("groups", [[], [2, 3], [0, 6], [True, 5], [3.0, 3], "3+3", [8, -2]])
def test_invalid_grouping_is_atomic(groups):
    session = ProjectSession(create_demo_project())
    revision = session.revision
    with pytest.raises(ValueError, match="group"):
        session.apply({"type": "set_meter_map", "changes": [
            {"tick": 0, "numerator": 6, "denominator": 8, "groups": groups}
        ]}, revision)
    assert session.revision == revision


def test_groups_survive_project_save_and_undo_but_are_not_standard_midi(tmp_path):
    session = ProjectSession(create_demo_project())
    row = {"tick": 0, "numerator": 6, "denominator": 8, "clocks_per_click": 36}
    plain = session.apply({"type": "set_meter_map", "changes": [row]}, session.revision)
    assert "groups" not in plain.to_dict()["meter_changes"][0]
    command = {"type": "set_meter_map", "changes": [{**row, "groups": [3, 3]}]}
    schema("command").validate(command)
    grouped = session.apply(command, plain.revision)
    schema("project").validate(grouped.to_dict())
    assert load_project(save_project(grouped, tmp_path / "song.json")).meter_changes == grouped.meter_changes
    assert plain.tracks == grouped.tracks and plain.tempo_changes == grouped.tempo_changes
    assert performance_signature(plain, plain.tracks[0]) == performance_signature(grouped, grouped.tracks[0])
    midi = import_midi(export_midi(grouped, tmp_path / "song.mid"))
    assert midi.meter_changes == plain.meter_changes
    assert session.undo(grouped.revision).meter_changes == plain.meter_changes


def test_compound_fit_desktop_audition_and_cli(mixed_project, capsys):
    session, track, clip, asset, report = mixed_project
    samples = [0, 3600, 7600, 13600, 19600, 25600, 31600, 37600]
    report.write_text(json.dumps({
        "format": "stemlab.rhythm-evidence.v1", "schema_version": 1,
        "input": {"kind": "saved_model_result", "name": "synthetic grouped beats",
                  "clock_basis": "original_audio_source_seconds_claimed_by_model",
                  "metadata": {"source_sha256": asset.sha256, "source_binding_status": "provided_by_detector"}},
        "hypotheses": [{"detector": "fixture", "grid_seconds": [sample / 8000 for sample in samples],
                        "downbeats": [0, 1.7, 3.2]}],
    }), encoding="utf-8")
    evidence = read_evidence(session.project, track, clip, report)
    with pytest.raises(ValueError, match="Author beat groups"):
        preview_grid(session.project, track, clip, evidence, 0, 0, None, project_bar=1, grouped_beats=True)
    p = session.apply({"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 7, "denominator": 8, "groups": [2, 2, 3]},
        {"tick": 1680, "numerator": 6, "denominator": 8, "groups": [3, 3]},
    ]}, session.revision)
    result, command = preview_grid(p, track, clip, evidence, 0, 0, None, project_bar=1, grouped_beats=True)
    assert result["downbeat_review"]["aligned_bar_starts"] == 3
    assert result["beat_unit"] == "grouped" and result["last_project_tick"] == 4560
    schema("command").validate(command)
    assert not schema("command").is_valid({**command, "suggest_meter_unit": 8})
    before = render_audition(p, track, clip, 0, "current", grouped_clicks=True)
    after = render_audition(p, track, clip, 0, "proposed", command, grouped_clicks=True)
    assert before.click_samples[:4] == (0, 4000, 8000, 14000)
    assert after.click_samples[:8] == tuple(samples)
    assert after.accented_samples == (0, 13600, 25600, 37600)
    regular = render_audition(p, track, clip, 0, "current", meter_clicks=True)
    assert regular.click_samples[:4] == (0, 2000, 4000, 6000)
    assert before.frames == after.frames == regular.frames and before.wav != after.wav

    saved = save_project(p, report.parent / "project.json")
    output = report.parent / "fit.json"
    args = [str(saved), str(report), "--track", track, "--clip", clip, "--candidate", "0",
            "--start-index", "0", "--project-bar", "1", "--grouped-beats"]
    assert main(["beat-grid-review", *args]) == 0
    assert json.loads(capsys.readouterr().out)["preview_sha256"] == result["preview_sha256"]
    assert main(["beat-grid-apply", *args, "--expected-preview", result["preview_sha256"], "--output", str(output)]) == 0
    fit = load_project(output)
    assert fit.meter_changes == p.meter_changes and fit.tracks == p.tracks
    assert fit.tempo_map.to_samples(1680, 8000) == 13600

    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    app = QApplication.instance() or QApplication([])
    dialog = BeatGridDialog(None, p, track, clip, evidence)
    try:
        dialog.bar_mode.setChecked(True)
        dialog.notated_beats.setChecked(True)
        dialog.grouped_beats.setChecked(True)
        assert dialog.command == command and dialog.audition.grouped_clicks.isChecked()
        assert "8 beat groups" in dialog.summary.text()
        dialog.grouped_beats.setChecked(False)
        assert not dialog.audition.grouped_clicks.isChecked()
        dialog.grouped_beats.setChecked(True)
        dialog.apply_button.click()
    finally:
        dialog.close()
    assert app is QApplication.instance()
    assert session.project.revision == p.revision
