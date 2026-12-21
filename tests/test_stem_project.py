"""Verified stems become an independent source-linked editable audio project."""
import json
from pathlib import Path
import time

import pytest

from test_arrangement import read
from test_mixer_sends import HALF, bus_edit, sent, set_strip  # noqa: F401
from test_section_copy import mark
from test_stem_restore import package
from test_stem_verify import capture, handoff
from tunemoves.cli import main as cli
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.commands import mixer_settings
from tunemoves.core.sections import sections
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project
from tunemoves.render.stem_archive import restore_stem_archive
from tunemoves.render.stem_project import plan_stem_project, save_stem_project
from tunemoves.render.stems import export_mix_stems


def test_mixed_direct_bus_stems_remain_exactly_aligned_and_at_unity(sent, tmp_path):  # noqa: F811
    session, left, right, main, bus = sent
    bus_edit(session, main, mute=True)
    bus_edit(session, bus, inserts=[{"kind": "delay", "ms": 50, "feedback": 0.5, "wet": 1}])
    set_strip(session, left, strip={"bus_id": main, "sends": [{"bus_id": bus, "tap": "pre", "gain_db": HALF}]})
    set_strip(session, right, strip={"balance": 0.75})
    mark(session, start=400, end=700)
    p = session.project
    result = export_mix_stems(p, tmp_path / "routed", section_id=sections(p)[0].id, tail_seconds=0)

    original = capture(result)
    plan = plan_stem_project(result.directory)
    assert [kind for _, kind in plan.tracks] == ["track", "bus"]
    saved = save_stem_project(plan, tmp_path / "edit.tunemoves.json")
    loaded = load_project(saved.path)
    assert loaded.id != p.id and loaded.revision == 0
    assert loaded.sample_rate == 48000 and not loaded.tempo_map.changes[0].tick
    assert len(loaded.tracks) == len(audio_assets(loaded)) == 2
    for track in loaded.tracks:
        clip, = track_clips(track)
        asset = audio_assets(loaded)[clip.asset_id]
        assert Path(asset.path).parent == result.directory and Path(asset.path).name != "master.wav"
        assert (clip.sample_anchor.sample, clip.sample_anchor.sample_rate) == (plan.start_sample, 48000)
        assert clip.source_start == 0 and clip.source_end == result.frames and clip.gain_db == 0
        assert mixer_settings(track)["gain_db"] == 0 and not mixer_settings(track)["mute"]
    replay = render_project(loaded, tmp_path / "new.wav", sample_rate=48000, tail_seconds=0)
    assert read(replay.path) == [(0, 0)] * plan.start_sample + read(result.path)
    assert capture(result) == original


def test_restored_section_rebase_excludes_master_and_delta(tmp_path):
    p, _, archive = package(tmp_path)
    rendered = restore_stem_archive(archive, tmp_path / "restored")
    old = archive.read_bytes()
    plan = plan_stem_project(rendered.directory, start_at_zero=True)
    assert plan.start_sample == 0 and plan.verification.start_sample == 16000
    assert plan.to_dict()["excluded_master_delta"] and not plan.to_dict()["master_match_expected"]
    saved = save_stem_project(plan, tmp_path / "rerack.tunemoves.json")
    rebuilt = load_project(saved.path)
    assert rebuilt.metadata["stem_handoff"]["source_project_id"] == p.id
    track, = rebuilt.tracks
    clip, = track_clips(track)
    assert clip.sample_anchor.sample == 0
    asset, = audio_assets(rebuilt).values()
    assert "master" not in Path(asset.path).name
    preview = render_project(rebuilt, tmp_path / "pre_rack.wav", sample_rate=8000, tail_seconds=0)
    assert preview.frames == plan.verification.frames
    assert read(preview.path) != read(rendered.directory / "master.wav")
    assert read(preview.path)[0] == (3000, 3000)
    assert archive.read_bytes() == old


def test_cli_preview_then_exclusive_save_and_source_protection(tmp_path, capsys):
    _, result = handoff(tmp_path, rack=False)
    argv = ["stem-project", str(result.directory), "--start-at-zero"]
    assert cli([*argv, "--preview"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["start_sample"] == 0 and data["source_start_sample"] == 16000 and len(data["tracks"]) == 1
    inside = result.directory / "no.json"
    assert cli([*argv, "-o", str(inside)]) == 2 and not inside.exists()
    outside = tmp_path / "edit.json"
    assert cli([*argv, "-o", str(outside)]) == 0
    prior = outside.read_bytes()
    assert cli([*argv, "-o", str(outside)]) == 2 and outside.read_bytes() == prior


def test_cancel_and_reverify_changed_handoff_after_preview(tmp_path):
    _, result = handoff(tmp_path)
    plan = plan_stem_project(result.directory)
    target = tmp_path / "output.json"
    with pytest.raises(ProcessCancelled):
        save_stem_project(plan, target, cancelled=lambda: True)
    data = json.loads(result.manifest.read_bytes())
    data["project_revision"] += 1  # All audio remains valid; provenance identity changed.
    result.manifest.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="changed after preview"):
        save_stem_project(plan, target)
    assert not target.exists()


def test_native_review_cancel_then_save_does_not_switch_open_project(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p, result = handoff(tmp_path)
    original = save_project(p, tmp_path / "original.json")
    target = tmp_path / "separate.tunemoves.json"
    responses = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    before = capture(result)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(result.directory))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **kw: ("Place the stems at sample zero", True))

    def review(dialog):
        assert "at sample 0" in dialog.text() and "pre-rack" in dialog.informativeText()
        assert "track:" in dialog.detailedText()
        return next(responses)

    monkeypatch.setattr(QMessageBox, "exec", review)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}

        def wait_for_job():
            end = time.monotonic() + 8
            while window.job is not None and time.monotonic() < end:
                QTest.qWait(30)
            assert window.job is None

        try:
            actions["Create editable stem project..."].trigger()
            wait_for_job()
            assert "cancelled" in window.statusBar().currentMessage() and not target.exists()
            actions["Create editable stem project..."].trigger()
            wait_for_job()
            assert "Saved editable stem project" in window.statusBar().currentMessage()
            assert load_project(target).tracks and window.controller.project.to_dict() == p.to_dict()
            assert capture(result) == before
        finally:
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
