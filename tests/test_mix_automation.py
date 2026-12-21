"""Offline automation shares the same project clock in playback and delivery."""
from array import array
import json
from pathlib import Path
import time
from uuid import uuid4
import wave

from jsonschema import Draft202012Validator
import pytest

from test_mix_routing import HALF_DB, commands, render, sample, setup_mix
from test_mix_stems import float_samples
from tunemoves.core import load_project, save_project
from tunemoves.core.commands import RevisionConflictError
from tunemoves.core.mix_routing import StereoStrip, master_gain_points, mix_buses
from tunemoves.core.sections import sections
from tunemoves.render.stems import export_mix_stems


def curve(target, parameter, points, **ids):
    return {"type": "set_mix_automation", "target": target, "parameter": parameter, **ids,
            "points": [{"tick": tick, "value": value} for tick, value in points]}


def pcm(path):
    with wave.open(str(path), "rb") as reader:
        return array("h", reader.readframes(reader.getnframes()))


def test_routed_curves_share_clock_and_taps(tmp_path):
    session, (track, _), original = setup_mix(tmp_path, frames=16001)
    baseline_bytes = original.read_bytes()
    group, pre, post = (str(uuid4()) for _ in range(3))
    mappings = [
        curve("track", "gain", [(0, HALF_DB), (960, 0)], track_id=track),
        curve("track", "balance", [(0, -1), (960, 1)], track_id=track),
        curve("bus", "balance", [(960, 1)], bus_id=group),
        curve("send", "gain", [(0, HALF_DB), (960, 0)], track_id=track, bus_id=pre),
        curve("master", "gain", [(0, HALF_DB), (960, 0)]),
    ]
    validator = Draft202012Validator(json.loads(
        (Path(__file__).resolve().parents[1] / "schemas/command.schema.json").read_bytes()))
    for item in mappings:
        validator.validate(item)
    commands(session,
             {"type": "set_tempo", "tick": 480, "bpm": 60},
             *({"type": "add_mix_bus", "bus_id": id_, "name": name}
               for id_, name in zip((group, pre, post), ("Group", "Pre", "Post"), strict=True)),
             {"type": "set_track_strip", "track_id": track, "strip": {
                 "bus_id": group, "sends": [{"bus_id": pre, "gain_db": 0, "tap": "pre"},
                                           {"bus_id": post, "gain_db": 0, "tap": "post"}]}},
             *mappings,
             {"type": "set_section", "name": "Bridge", "start_tick": 720, "end_tick": 960})
    result = render(session, tmp_path, "automated", master_gain_db=HALF_DB)
    for f in (0, 4000, 6000, 7999, 8000, 8191, 8192, 12000, 16000):
        t = min(1, f / 12000)
        gain = 0.5 + t / 2
        pan = -1 + 2 * t
        track_left = 8000 * gain * (1 - max(0, pan))
        track_right = 8000 * gain * (1 + min(0, pan))
        expected = (gain / 2 * (500 + 8000 * gain + track_left * (2 - t)),
                    gain / 2 * (500 + 8000 * gain + 2 * track_right))
        assert sample(result.path, f) == tuple(map(round, expected))
    record = json.loads(result.receipt_path.read_bytes())["stereo_routing"]
    assert record["master_gain_keyframes"][-1]["tick"] == 960
    assert record["strips"][track]["balance_keyframes"][0]["balance"] == -1
    assert record["balance_interpolation"] == "linear balance in output samples"
    section, = sections(session.project)
    cut = render(session, tmp_path, "cut", section_id=section.id, master_gain_db=HALF_DB)
    assert pcm(cut.path) == pcm(result.path)[16000:24000]
    saved = save_project(session.project, tmp_path / "automated.tunemoves.json")
    assert load_project(saved).to_dict() == session.project.to_dict()
    assert original.read_bytes() == baseline_bytes


@pytest.mark.parametrize("rack", [False, True])
def test_master_curve_stems_reconstruct_and_slice(tmp_path, rack):
    session, (track, _), _ = setup_mix(tmp_path, frames=16001)
    commands(session,
             curve("master", "gain", [(0, HALF_DB), (960, 4)]),
             curve("track", "balance", [(0, -1), (960, 1)], track_id=track),
             {"type": "set_section", "name": "Tail", "start_tick": 550, "end_tick": 960})
    if rack:
        commands(session, {"type": "set_master_inserts", "inserts": [
            {"kind": "delay", "ms": 24, "feedback": 0.33, "wet": 0.6},
            {"kind": "limiter", "ceiling_db": -12, "release_ms": 80}]})
    project = session.project
    common = dict(sample_rate=8000, tail_seconds=0, cache_dir=tmp_path / "cache", master_gain_db=HALF_DB)
    bundle = export_mix_stems(project, tmp_path / "stems", **common)
    manifest = json.loads(bundle.manifest.read_bytes())
    assert manifest["master_gain_keyframes"][0]["gain_db"] == HALF_DB
    members = manifest["stems"]
    assert any(m["kind"] == "master_delta" for m in members) == rack
    tracks = [float_samples(bundle, item) for item in members]
    summed = [round(sum(values) * 32768) for values in zip(*tracks, strict=True)]
    assert max(abs(a - b) for a, b in zip(summed, pcm(bundle.path), strict=True)) <= 1
    section, = sections(project)
    start, stop = section.sample_range(project, 8000)
    cut = export_mix_stems(project, tmp_path / "sliced", section_id=section.id, **common)
    assert pcm(cut.path) == pcm(bundle.path)[2 * start:2 * stop]
    rows = json.loads(cut.manifest.read_bytes())["stems"]
    for row, original in zip(rows, tracks, strict=True):
        assert float_samples(cut, row) == original[2 * start:2 * stop]


def test_curve_validation_atomic_and_existing_strip_controls_safe(tmp_path):
    session, (track, _), _ = setup_mix(tmp_path, frames=8)
    bus = str(uuid4())
    commands(session, {"type": "add_mix_bus", "bus_id": bus, "name": "Echo"},
             {"type": "set_track_strip", "track_id": track, "strip": {
                 "balance": 0.2, "sends": [{"bus_id": bus, "gain_db": -12, "enabled": False}]}},
             curve("track", "balance", [(0, -0.5)], track_id=track),
             curve("send", "gain", [(0, -3)], track_id=track, bus_id=bus))
    before = session.project.to_dict()
    revision = session.revision
    for bad in (
        curve("master", "balance", [(0, 0)]),
        curve("master", "gain", [(0, float("nan"))]),
        curve("master", "gain", [(0, 1), (0, 2)]),
        curve("track", "balance", [(0, -1.1)], track_id=track),
        curve("bus", "gain", [(True, 0)], bus_id=bus),
        curve("send", "gain", [(0, 0)], track_id=track, bus_id=str(uuid4())),
        curve("master", "gain", [(0, 0)], track_id=track),
    ):
        with pytest.raises(ValueError):
            session.apply(bad, expected_revision=revision)
        assert session.project.to_dict() == before
    with pytest.raises(RevisionConflictError):
        session.apply(curve("master", "gain", []), expected_revision=revision - 1)
    commands(session, {"type": "set_track_strip", "track_id": track, "strip": {"balance": 0.4}})
    new = StereoStrip.from_track(session.project.tracks[0])
    assert new.balance == 0.4 and new.balance_keyframes[0].balance == -0.5
    assert new.sends[0].tap == "post" and not new.sends[0].enabled and new.sends[0].keyframes[0].gain_db == -3
    commands(session, curve("track", "balance", [], track_id=track))
    assert not StereoStrip.from_track(session.project.tracks[0]).balance_keyframes
    session.undo(expected_revision=session.revision)
    assert StereoStrip.from_track(session.project.tracks[0]).balance_keyframes == new.balance_keyframes
    assert bus in mix_buses(session.project)


def test_master_only_automation_selects_offline_stereo_path(tmp_path):
    session, _, _ = setup_mix(tmp_path, frames=8)
    commands(session, curve("master", "gain", [(0, HALF_DB)]))
    result = render(session, tmp_path, "master-only")
    assert sample(result.path, 0) == (4250, 4250)
    with pytest.raises(ValueError, match="ordinary stereo WAV"):
        render(session, tmp_path, "must-not-drop-automation", spatial_format="5.1")


def test_desktop_menu_authors_discards_undoes_and_renders(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mix_automation import MixAutomationDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("TUNEMOVES_RECOVERY_DIR", str(tmp_path / "recovery"))
    monkeypatch.setenv("TUNEMOVES_CACHE_DIR", str(tmp_path / "preview"))
    session, (track, _), _ = setup_mix(tmp_path, frames=16001)
    commands(session, {"type": "set_section", "name": "Verse", "start_tick": 480, "end_tick": 960})
    source = save_project(session.project, tmp_path / "source.tunemoves.json")
    before = source.read_bytes()
    app = QApplication.instance() or QApplication(["mix-automation"])

    def automate(dialog):
        dialog.add.click()
        assert not dialog.target.isEnabled()
        dialog.table.item(0, 1).setText("garbage")
        dialog.apply_button.click()
        assert not master_gain_points(dialog.current_project()) and dialog.notice.text()
        dialog.reset.click()
        assert dialog.target.isEnabled() and dialog.table.rowCount() == 0
        dialog.add.click()
        dialog.table.item(0, 1).setText(str(HALF_DB))
        dialog.at_section.click()
        assert dialog.table.item(1, 0).text() == "480" and dialog.table.item(1, 2).text() == "0.500"
        dialog.apply_button.click()
        assert len(master_gain_points(dialog.current_project())) == 2
        index, = [i for i in range(dialog.target.count())
                  if dialog.target.itemData(i) == ("track", "balance", track, None)]
        dialog.target.setCurrentIndex(index)
        dialog.add.click()
        dialog.table.item(0, 1).setText("1")
        dialog.apply_button.click()
        assert dialog.target.isEnabled()
        return 0

    def interact(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Mix automation" in a.text().replace("&", "")]
            action.trigger()
            project = window.controller.project
            assert project.revision == session.revision + 2
            assert StereoStrip.from_track(project.tracks[0]).balance_keyframes[0].balance == 1
            copy = tmp_path / "arranged.tunemoves.json"
            assert window.write_project(copy)
            window.read_project(str(copy))
            assert window.controller.project.to_dict() == project.to_dict()
            output = tmp_path / "rendered.wav"
            window.start_render(output, overwrite=False)
            deadline = time.monotonic() + 12
            while window.job is not None and not window.job.done():
                assert time.monotonic() < deadline
                QTest.qWait(20)
            if window.job is not None:
                window.job.result()
                window.poll_render()
            assert sample(output, 0) == (250, 4250)
            assert source.read_bytes() == before
            window.controller.open(source)
            action.trigger()
            assert window.edit({"type": "undo"})
            assert not StereoStrip.from_track(window.controller.project.tracks[0]).balance_keyframes
        finally:
            window.controller.open(source)
            window.close()
        return 0

    monkeypatch.setattr(MixAutomationDialog, "exec", automate)
    monkeypatch.setattr(QApplication, "exec", interact)
    assert main([str(source)]) == 0
