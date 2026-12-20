"""Authored meter round trips, exact bar addressing, and optional meter clicks."""
from fractions import Fraction
import json
from pathlib import Path

import mido
import pytest
from jsonschema import Draft202012Validator

from test_stemlab_beat_grid import review as review
from tunemoves.core import create_demo_project, load_project, save_project
from tunemoves.core.arrangement import track_clips
from tunemoves.core.beat_audition import render_audition
from tunemoves.core.commands import ProjectSession
from tunemoves.core.meter import BarPosition, MeterMap
from tunemoves.core.timing import MeterChange, TempoChange, TempoMap
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence
from tunemoves.midi import export_midi, import_midi


def command():
    return {"type": "set_meter_map", "changes": [
        {"tick": 0, "numerator": 4, "denominator": 4},
        {"tick": 720, "numerator": 7, "denominator": 8,
         "clocks_per_click": 36, "notated_32nd_notes_per_beat": 8},
    ]}


def test_mid_bar_changes_and_nondivisible_ppq_are_exact():
    meter = MeterMap([MeterChange(0, 4, 4), MeterChange(720, 7, 8),
                      MeterChange(2400, 3, 4)], 480)
    assert meter.position(719) == BarPosition(1, 2, Fraction(239, 480), 4, 4)
    assert meter.position(720) == BarPosition(2, 1, Fraction(0), 7, 8)
    assert meter.position(2399) == BarPosition(2, 7, Fraction(239, 240), 7, 8)
    assert meter.position(2400) == BarPosition(3, 1, Fraction(0), 3, 4)
    odd = MeterMap([MeterChange(0, 3, 8)], 7)
    assert list(odd.beats(Fraction(7, 2), 15)) == [
        (Fraction(7, 2), False), (7, False), (Fraction(21, 2), True), (14, False)
    ]
    tempo = TempoMap([TempoChange(0, 498001), TempoChange(7, 613333)], 7)
    for tick in (0, Fraction(7, 2), 7, Fraction(21, 2), 14):
        assert tempo.tick_fraction(tempo.seconds_fraction(tick)) == tick


def test_map_command_roundtrips_midi_and_undo_without_retiming(tmp_path):
    source = export_midi(create_demo_project(), tmp_path / "source.mid")
    original = import_midi(source)
    session = ProjectSession(original)
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(command())
    result = session.apply(command(), original.revision)
    assert result.source_midi == original.source_midi
    assert result.tracks == original.tracks
    assert result.tempo_changes == original.tempo_changes
    assert result.duration_samples(48000) == original.duration_samples(48000)
    edited = export_midi(result, tmp_path / "edited.mid")
    roundtrip = import_midi(edited)
    assert roundtrip.meter_changes == result.meter_changes
    assert roundtrip.tempo_changes == original.tempo_changes

    def notes(path):
        positions = []
        for track in mido.MidiFile(path).tracks:
            at = 0
            for event in track:
                at += event.time
                if event.type in ("note_on", "note_off"):
                    positions.append((at, event.type, event.channel, event.note, event.velocity))
        return positions

    assert notes(source) == notes(edited)
    assert load_project(save_project(result, tmp_path / "score.json")).meter_changes == result.meter_changes
    undone = session.undo(result.revision)
    assert undone.meter_changes == original.meter_changes
    assert session.redo(undone.revision).meter_changes == result.meter_changes
    for bad in ([], [command()["changes"][1]], [*command()["changes"], command()["changes"][1]],
                [{"tick": 0, "numerator": 4, "denominator": 0}],
                [{"tick": 0, "numerator": 4, "denominator": 5}]):
        revision = session.revision
        with pytest.raises(ValueError):
            session.apply({"type": "set_meter_map", "changes": bad}, revision)
        assert session.revision == revision


def test_meter_audition_accents_actual_mixed_meter_and_leaves_quarter_default(review):
    session, track, clip, report, _, _ = review
    original = session.project
    project = session.apply(command(), original.revision)
    assert track_clips(project.tracks[0]) == track_clips(original.tracks[0])
    evidence = read_evidence(project, track, clip, report)
    _, proposal = preview_grid(project, track, clip, evidence, 0, 1, 1)
    normal = render_audition(project, track, clip, 800, "current")
    meter = render_audition(project, track, clip, 800, "current", meter_clicks=True)
    changed = render_audition(project, track, clip, 800, "proposed", proposal, meter_clicks=True)
    assert normal.click_samples == (0, 4000, 8000, 12000, 16000)
    assert normal.accented_samples == ()
    assert meter.click_samples == tuple(range(0, 19200, 2000))
    assert meter.accented_samples == (2000, 16000)
    assert changed.accented_samples[0] == 2000
    assert changed.click_samples != meter.click_samples
    assert meter.frames == changed.frames == normal.frames


@pytest.mark.parametrize("grouped", [False, True])
def test_native_menu_stages_then_applies_meter_once(tmp_path, monkeypatch, grouped):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtWidgets import QApplication, QMainWindow

    from tunemoves.desktop.app import main
    from tunemoves.desktop.meter import MeterDialog

    app = QApplication.instance() or QApplication(["meter-review-test"])
    project = create_demo_project()
    saved = save_project(project, tmp_path / "meter.json")

    def review(dialog):
        assert not dialog.apply_button.isEnabled()
        dialog.clear_selection()
        dialog.tick.setText("720")
        dialog.num.setValue(7)
        dialog.den.setCurrentIndex(dialog.den.findData(8))
        if grouped:
            dialog.groups.setText("2+3")
            dialog.stage()
            assert not dialog.apply_button.isEnabled()
            dialog.groups.setText("2 + 2 + 3")
        dialog.stage()
        assert dialog.command is None and dialog.apply_button.isEnabled()
        feel = " (2+2+3)" if grouped else ""
        assert dialog.rows_view.item(1).text() == f"Bar 2  |  7/8{feel}  |  Tick 720"
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(MeterDialog, "exec", review)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            window.meter_action.trigger()
            changed = window.controller.project
            assert changed.revision == project.revision + 1
            assert changed.meter_changes[-1] == MeterChange(720, 7, 8, groups=[2, 2, 3] if grouped else None)
            assert changed.tracks == project.tracks
            assert load_project(saved).meter_changes == project.meter_changes
            window.edit({"type": "undo"})
            assert window.controller.project.meter_changes == project.meter_changes
        finally:
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(saved)]) == 0
