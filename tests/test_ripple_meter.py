"""Authoritative mixed-meter bar/ripple behavior and native/CLI integration."""
import json

import mido
import pytest

from test_arrangement import read
from test_insert_bars import pcm_score
from test_section_copy import mark, sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, Track, load_project, new_project, save_project
from tunemoves.core.insert_bars import plan_insert_bars, plan_remove_bars
from tunemoves.core.meter import MeterMap
from tunemoves.core.sections import sections
from tunemoves.core.timing import MeterChange, TempoChange
from tunemoves.midi import export_midi
from tunemoves.render import render_project


def edit(bar=2, count=1, *, remove=False, opts=False):
    return {"type": "remove_empty_bars" if remove else "insert_bars",
            "first_bar" if remove else "before_bar": bar, "bars": count, "retime_automation": opts}


def meter_rows():
    return [MeterChange(), MeterChange(tick=1920, numerator=7, denominator=8,
                                      groups=[2, 2, 3], clocks_per_click=12),
            MeterChange(tick=5280, numerator=3, denominator=4)]


def score():
    p = new_project("Mixed meter")
    p.meter_changes = meter_rows()
    p.tempo_changes.append(TempoChange(1920, 600000))
    t = Track("Lead")
    t.add_note(60, 1440, 480)
    t.add_note(62, 1920, 240)
    t.add_note(63, 5280, 480)
    p.tracks = [t]
    s = ProjectSession(p)
    mark(s, start=1920, end=5280)
    return s


def test_at_change_hold_left_meter_move_groups_and_read_back_midi(tmp_path):
    s = score()
    before = s.project
    plan = plan_insert_bars(before, 2, 1)
    assert plan.to_dict()["meter"] == {"signature": "4/4", "changes": 3}
    assert (plan.first, plan.last) == (1920, 3840)
    after = s.apply(edit(), s.revision)
    m = MeterMap(after.meter_changes, after.ticks_per_beat)
    assert m.bars == (1, 3, 5) and m.starts == (0, 3840, 7200)
    assert m.changes[1].groups == [2, 2, 3]
    assert [at for at, _ in m.group_beats(3840, 5520)] == [3840, 4320, 4800]
    assert [(e.tick, e.message["type"]) for e in after.tracks[0].events[:3]] == [
        (1440, "note_on"), (1920, "note_off"), (3840, "note_on")]
    assert sections(after)[0].start_tick == 3840
    assert after.tempo_changes[1].tick == 3840
    exported = mido.MidiFile(export_midi(after, tmp_path / "moved.mid"))
    rows = []
    tick = 0
    for event in mido.merge_tracks(exported.tracks):
        tick += event.time
        if event.type == "time_signature":
            rows.append((tick, event.numerator, event.denominator, event.clocks_per_click))
    assert rows == [(0, 4, 4, 24), (3840, 7, 8, 12), (7200, 3, 4, 24)]
    closed = s.apply(edit(remove=True), s.revision)
    assert sessions_equal(before, closed)
    assert sessions_equal(after, s.undo(s.revision))


def test_insert_inside_grouped_meter_uses_grouped_bar_length():
    p = score().project
    p.metadata.pop("arrangement_sections")
    s = ProjectSession(p)
    plan = plan_insert_bars(s.project, 3, 1)
    assert (plan.first, plan.last, plan.meter_label) == (3600, 5280, "7/8")
    after = s.apply(edit(3), s.revision)
    assert MeterMap(after.meter_changes, 480).starts == (0, 1920, 6960)
    assert sessions_equal(p, s.apply(edit(3, remove=True), s.revision))


def test_remove_partial_meter_region_and_promote_opening_signature():
    p = score().project
    p.metadata.pop("arrangement_sections")
    s = ProjectSession(p)
    plan = plan_remove_bars(p, 3, 1)
    assert (plan.first, plan.last) == (3600, 5280)
    edited = s.apply(edit(3, remove=True), s.revision)
    assert MeterMap(edited.meter_changes, 480).starts == (0, 1920, 3600)
    # A partial removal starting exactly at the new meter keeps that marker
    # (here remove the first grouped bar, after removing the two notes earlier).
    p.tracks[0].events = p.tracks[0].events[4:]
    p.tempo_changes = [TempoChange()]
    s = ProjectSession(p)
    partial = s.apply(edit(2, remove=True), s.revision)
    assert MeterMap(partial.meter_changes, 480).starts == (0, 1920, 3600)
    promoted = s.undo(s.revision)
    promoted.tempo_changes.append(TempoChange(1920, 600000))
    s = ProjectSession(promoted)
    first = s.apply(edit(1, remove=True), s.revision)
    assert MeterMap(first.meter_changes, 480).starts == (0, 3360)
    assert first.meter_changes[0].groups == [2, 2, 3]
    assert first.tempo_changes[0] == TempoChange(0, 600000)


def test_refusals_are_transactional():
    p = score().project
    p.metadata.pop("arrangement_sections")
    p.tracks[0].events = p.tracks[0].events[4:]
    s = ProjectSession(p)
    with pytest.raises(ValueError, match="entire authored meter region"):
        s.apply(edit(2, 2, remove=True), s.revision)
    with pytest.raises(ValueError, match="cross a time-signature"):
        s.apply(edit(2, 3, remove=True), s.revision)
    assert s.project.to_dict() == p.to_dict()

    p.meter_changes = [MeterChange(), MeterChange(tick=1600, numerator=7, denominator=8)]
    s = ProjectSession(p)
    with pytest.raises(ValueError, match="truncated bar"):
        s.apply(edit(2), s.revision)
    with pytest.raises(ValueError, match="cross a time-signature"):
        s.apply(edit(1, remove=True), s.revision)
    assert s.project.to_dict() == p.to_dict()
    p.ticks_per_beat = 101
    p.meter_changes = [MeterChange(numerator=7, denominator=32)]
    with pytest.raises(ValueError, match="fractional bar ticks"):
        plan_insert_bars(p, 1, 1)
    with pytest.raises(ValueError, match="whole project tick"):
        plan_insert_bars(p, 2, 1)


def test_mixed_meter_and_automation_pcm_shift(tmp_path):
    s, source = pcm_score(tmp_path, 3600)
    p = s.project
    p.meter_changes = meter_rows()
    p.tempo_changes.append(TempoChange(1920, 600000))
    p.metadata["master_gain_keyframes"] = [
        {"tick": 0, "gain_db": -2}, {"tick": 3600, "gain_db": -10}, {"tick": 3610, "gain_db": -4},
    ]
    original = source.read_bytes()
    s = ProjectSession(p)
    base = render_project(p, tmp_path / "base.wav", sample_rate=8000, tail_seconds=0)
    changed = s.apply(edit(3, opts=True), s.revision)
    moved = render_project(changed, tmp_path / "moved.wav", sample_rate=8000, tail_seconds=0)
    assert read(moved.path) == [(0, 0)] * 16800 + read(base.path)
    restored = s.apply(edit(3, remove=True, opts=True), s.revision)
    reverted = render_project(restored, tmp_path / "reverted.wav", sample_rate=8000, tail_seconds=0)
    assert read(reverted.path) == read(base.path)
    assert source.read_bytes() == original


def test_cli_preview_and_new_output_use_same_grid(tmp_path, capsys):
    p = score().project
    source = save_project(p, tmp_path / "score.json")
    target = tmp_path / "expanded.json"
    args = ["insert-bars", str(source), "--before-bar", "2", "--bars", "1"]
    assert cli([*args, "--preview"]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["meter"]["signature"] == "4/4"
    assert cli([*args, "-o", str(target), "--expected-revision", str(p.revision)]) == 0
    saved = load_project(target)
    assert saved.meter_changes[1].tick == 3840 and saved.meter_changes[1].groups == [2, 2, 3]
    assert load_project(source).to_dict() == p.to_dict()


def test_native_meter_preflight_cancel_apply_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p = score().project
    original = save_project(p, tmp_path / "native.json")
    nums = iter((2, 1, 2, 1))
    answers = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (next(nums), True))

    def review(box):
        assert "Selected bars use 4/4" in box.informativeText()
        return next(answers)

    def native(dialog):
        dialog.gap.click()
        assert dialog.current().revision == p.revision
        dialog.gap.click()
        assert "Empty bars inserted" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(QMessageBox, "exec", review)
    monkeypatch.setattr(SectionDialog, "exec", native)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            assert window.controller.project.meter_changes[1].tick == 3840
            actions["Undo"].trigger()
            assert sessions_equal(p, window.controller.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
