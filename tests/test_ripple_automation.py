"""Whole-bar hold-only automation, using the actual sample interpolators."""
import json
from uuid import uuid4

import pytest

from test_arrangement import read
from test_insert_bars import pcm_score, score
from test_section_copy import sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, TempoChange, load_project, save_project
from tunemoves.core.insert_bars import plan_insert_bars, plan_remove_bars
from tunemoves.core.mix_routing import StereoStrip, master_gain_points, mix_buses
from tunemoves.core.spatial import SpatialSettings
from tunemoves.render import render_project
from tunemoves.render.mix_routing import GainCurve, SampleCurve


def rows(field, values):
    return [{"tick": tick, field: value} for tick, value in values]


def shaped(p):
    bus_id = str(uuid4())
    gain = rows("gain_db", [(0, -2), (1920, -7), (2160, -1)])
    balance = rows("balance", [(0, -0.2), (1920, 0.4), (2160, -0.3)])
    p.metadata.update({"master_gain_keyframes": gain, "mix_buses": [
        {"id": bus_id, "name": "FX", "gain_db": -6, "balance": -0.15, "keyframes": gain, "balance_keyframes": balance}
    ]})
    p.tracks[0].metadata["stereo_strip"] = {
        "balance": -0.25, "keyframes": gain, "balance_keyframes": balance,
        "sends": [{"bus_id": bus_id, "gain_db": -6, "tap": "pre", "enabled": False, "keyframes": gain}],
    }
    p.tracks[0].metadata["spatial"] = {"binaural_mode": "far", "keyframes": [
        {"tick": 0, "azimuth": 160, "elevation": -15, "spread": 85, "gain_db": -4},
        {"tick": 1920, "azimuth": -160, "elevation": 15, "spread": 44, "gain_db": -10},
        {"tick": 2160, "azimuth": 110, "elevation": 25, "spread": 50, "gain_db": -1},
    ]}
    return p


def insert():
    return {"type": "insert_bars", "before_bar": 2, "bars": 1, "retime_automation": True}


def remove():
    return {"type": "remove_empty_bars", "first_bar": 2, "bars": 1, "retime_automation": True}


def curves(project):
    clock, rate = project.tempo_map, project.sample_rate
    track = project.tracks[0]
    strip = StereoStrip.from_track(track)
    bus, = mix_buses(project).values()
    send, = strip.sends
    return (
        GainCurve(master_gain_points(project), clock, rate),
        GainCurve(bus.keyframes, clock, rate, bus.gain_db),
        GainCurve(strip.keyframes, clock, rate),
        GainCurve(send.keyframes, clock, rate, send.gain_db),
        SampleCurve(strip.balance_keyframes, clock, rate, strip.balance, lambda p: p.balance),
        SampleCurve(bus.balance_keyframes, clock, rate, bus.balance, lambda p: p.balance),
        SpatialSettings.from_track(track).sample_curve(clock, rate),
    )


def values(curve, sample):
    if isinstance(curve, SampleCurve):
        return next(curve.block(sample, 1))
    point = curve.at(sample)
    return point.azimuth, point.elevation, point.spread, point.gain_db


def test_every_owner_preserves_actual_sample_curves_and_options():
    p = shaped(score().project)
    s = ProjectSession(p)
    plan = plan_insert_bars(p, 2, 1, retime_automation=True)
    assert len(plan.curves) == 7 and plan.to_dict()["automation"]["mode"] == "hold at cut"
    assert p.to_dict() == s.project.to_dict()
    edited = s.apply(insert(), s.revision)
    a, b = (edited.tempo_map.to_samples(t, p.sample_rate) for t in (1920, 3840))
    for old, new in zip(curves(p), curves(edited), strict=True):
        for sample in (0, a // 2, a - 1, a, a + 12, a + 10000, a + 30000):
            moved = sample if sample < a else sample + b - a
            assert values(new, moved) == pytest.approx(values(old, sample))
        assert values(new, (a + b) // 2) == pytest.approx(values(old, a))
    gain = curves(p)[0]
    assert values(gain, a // 2) == pytest.approx((10 ** (-2 / 20) + 10 ** (-7 / 20)) / 2)
    assert values(gain, a // 2) != pytest.approx(10 ** (-4.5 / 20))
    assert not StereoStrip.from_track(edited.tracks[0]).sends[0].enabled
    assert SpatialSettings.from_track(edited.tracks[0]).binaural_mode == "far"
    assert StereoStrip.from_track(edited.tracks[0]).balance == -0.25
    closing = plan_remove_bars(edited, 2, 1, retime_automation=True)
    assert closing.to_dict()["automation"]["mode"] == "close flat span"
    restored = s.apply(remove(), s.revision)
    for old, again in zip(curves(p), curves(restored), strict=True):
        for sample in (0, a // 2, a - 1, a, a + 12, a + 10000, a + 30000):
            assert values(old, sample) == pytest.approx(values(again, sample))
    assert sessions_equal(edited, s.undo(s.revision))
    assert sessions_equal(restored, s.redo(s.revision))


def test_actual_wav_samples_preserved_when_ripple_moves_automation(tmp_path):
    s, source = pcm_score(tmp_path, 1920)
    p = s.project
    old_bytes = source.read_bytes()
    p.metadata["master_gain_keyframes"] = rows("gain_db", [(0, -1), (1920, -12), (1930, -4)])
    s = ProjectSession(p)
    expected = render_project(p, tmp_path / "old.wav", sample_rate=8000, tail_seconds=0)
    moved = s.apply(insert(), s.revision)
    actual = render_project(moved, tmp_path / "new.wav", sample_rate=8000, tail_seconds=0)
    assert read(actual.path) == [(0, 0)] * 16000 + read(expected.path)
    restored = s.apply(remove(), s.revision)
    again = render_project(restored, tmp_path / "closed.wav", sample_rate=8000, tail_seconds=0)
    assert read(again.path) == read(expected.path)
    assert source.read_bytes() == old_bytes


def test_flat_segment_and_master_defaults_can_be_retimed_at_opening():
    p = score().project
    p.metadata["master_gain_keyframes"] = rows("gain_db", [(1920, -8), (2160, -8)])
    s = ProjectSession(p)
    changed = s.apply({**insert(), "before_bar": 1}, s.revision)
    assert changed.metadata["master_gain_keyframes"][:2] == rows("gain_db", [(0, 0), (1920, 0)])
    restored = s.apply({**remove(), "first_bar": 1}, s.revision)
    assert [p.tick for p in master_gain_points(restored)] == [0, 1920, 2160]

    p.metadata["master_gain_keyframes"] = rows("gain_db", [(0, -8), (2160, -8)])
    changed = ProjectSession(p).apply(insert(), p.revision)
    assert master_gain_points(changed)[1].tick == 1920
    assert master_gain_points(changed)[2].tick == 3840


def test_refuses_without_optin_or_cut_in_middle_of_ramp_transactionally():
    p = score().project
    p.metadata["master_gain_keyframes"] = rows("gain_db", [(0, -12), (2160, -8)])
    s = ProjectSession(p)
    with pytest.raises(ValueError, match="Enable retiming"):
        plan_insert_bars(p, 2, 1)
    with pytest.raises(ValueError, match="changing at tick 1920"):
        s.apply(insert(), s.revision)
    assert s.project.to_dict() == p.to_dict()


def test_removal_rejects_variation_inside_otherwise_flat_span():
    p = shaped(score().project)
    changed = ProjectSession(p).apply(insert(), p.revision)
    changed.metadata["master_gain_keyframes"].insert(2, {"tick": 2200, "gain_db": -8})
    s = ProjectSession(changed)
    with pytest.raises(ValueError, match="not flat"):
        s.apply(remove(), s.revision)
    assert s.project.to_dict() == changed.to_dict()


def test_same_render_sample_and_fractional_shifts_are_rejected():
    p = score().project
    p.tempo_changes = [TempoChange(0, 1000)]
    p.metadata["master_gain_keyframes"] = rows("gain_db", [(0, -1), (1920, -12), (1921, -4)])
    with pytest.raises(ValueError, match="collapse onto the same"):
        plan_insert_bars(p, 2, 1, retime_automation=True)
    p.tempo_changes = [TempoChange(0, 499999)]
    with pytest.raises(ValueError, match="exact shift"):
        plan_insert_bars(p, 2, 1, retime_automation=True)


def test_cli_optin_reports_hold_and_saves_separate(tmp_path, capsys):
    p = shaped(score().project)
    source = save_project(p, tmp_path / "original.json")
    output = tmp_path / "retimed.json"
    args = ["insert-bars", str(source), "--before-bar", "2", "--bars", "1", "--retime-automation"]
    assert cli([*args, "--preview"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["automation"]["curves"]) == 7
    assert cli([*args, "-o", str(output), "--expected-revision", str(p.revision)]) == 0
    saved = load_project(output)
    assert saved.metadata["master_gain_keyframes"][2]["tick"] == 3840
    assert load_project(source).to_dict() == p.to_dict()


def test_native_previews_hold_cancels_and_undoes_all_curves(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p = shaped(score().project)
    original = save_project(p, tmp_path / "native.json")
    numbers = iter((2, 1, 2, 1))
    options = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (next(numbers), True))

    def review(box):
        assert "Hold the automation value" in box.informativeText() and "master gain" in box.detailedText()
        return next(options)

    def run(dialog):
        assert not dialog.retime_automation.isChecked()
        dialog.retime_automation.click()
        dialog.gap.click()
        assert dialog.current().revision == p.revision
        dialog.gap.click()
        assert "Empty bars inserted" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(QMessageBox, "exec", review)
    monkeypatch.setattr(SectionDialog, "exec", run)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            assert master_gain_points(window.controller.project)[2].tick == 3840
            actions["Undo"].trigger()
            assert sessions_equal(p, window.controller.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
