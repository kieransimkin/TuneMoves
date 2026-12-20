"""Instrument freeze acceptance across project state, native UI and offline output."""
from array import array
import json
import os
from pathlib import Path
import shutil
import time
from types import SimpleNamespace
import wave

import pytest

from tunemoves.cli import main as cli
from tunemoves.core import Track, load_project, new_project, save_project
from tunemoves.core.commands import ProjectSession
from tunemoves.core.freeze import FROZEN, FrozenTrack
from tunemoves.instruments.soundfont import file_sha256
from tunemoves.render import freeze, render_project


def score():
    project = new_project("Freeze test")
    track = Track("Assigned keys", instrument={"kind": "vst3", "test": True})
    track.add_note(60, 480, 480)
    track.metadata["mixer"] = {"gain_db": -6, "mute": False}
    project.tracks = [track]
    return project, track


def print_pcm(project, staged, **options):
    track, = project.tracks
    assert not track.metadata and not project.metadata and not project.assets
    rate = options["sample_rate"]
    frames = project.duration_samples(rate) + round(options["tail_seconds"] * rate)
    with wave.open(str(staged), "wb") as stream:
        stream.setparams((2, 2, rate, frames, "NONE", "not compressed"))
        stream.writeframes(array("h", [1200, -600] * frames).tobytes())
    return SimpleNamespace(sha256=file_sha256(staged), backend="vst3")


@pytest.fixture
def printed(tmp_path, monkeypatch):
    project, track = score()
    monkeypatch.setattr(freeze, "render_project", print_pcm)
    output = tmp_path / "print.wav"
    command = freeze.print_instrument(project, track.id, output, tail_seconds=0.25)
    return project, track, output, command


def first_samples(path):
    with wave.open(str(path), "rb") as stream:
        return stream.getnframes(), tuple(array("h", stream.readframes(1)))


def test_project_render_preserves_fader_routing_tail_and_undo(printed, tmp_path):
    project, track, print_path, command = printed
    session = ProjectSession(project)
    frozen = session.apply(command, expected_revision=0)
    assert frozen.tracks[0].events == track.events and frozen.tracks[0].instrument == track.instrument
    assert FROZEN not in project.tracks[0].metadata
    restored = load_project(save_project(frozen, tmp_path / "project.tunemoves.json"))
    result = render_project(restored, tmp_path / "master.wav", cache_dir=tmp_path / "cache", tail_seconds=0,
                            vst_python=tmp_path / "missing-python.exe")
    assert first_samples(result.path) == (60000, (601, -301))
    assert not result.track_receipts
    receipt = json.loads(result.receipt_path.read_bytes())
    assert receipt["frozen_tracks"][0]["asset"]["sha256"] == file_sha256(print_path)
    assert receipt["frozen_tracks"][0]["backend"] == "vst3"
    assert receipt["frozen_tracks"][0]["track_id"] == track.id

    routed = session.apply({"type": "set_track_strip", "track_id": track.id,
                            "strip": {"balance": -1}}, expected_revision=1)
    result = render_project(routed, tmp_path / "routed.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    assert first_samples(result.path) == (60000, (601, 0))

    thawed = session.apply({"type": "thaw_track", "track_id": track.id}, expected_revision=2)
    assert FROZEN not in thawed.tracks[0].metadata and print_path.exists()
    session.undo(expected_revision=3)
    assert FROZEN in session.project.tracks[0].metadata


def test_stale_mutated_wrong_rate_and_output_overwrite_fail_closed(printed, tmp_path):
    project, track, print_path, command = printed
    session = ProjectSession(project)
    frozen = session.apply(command, expected_revision=0)
    previous = print_path.read_bytes()
    out = tmp_path / "cache"
    with pytest.raises(ValueError, match="must not replace"):
        render_project(frozen, print_path, cache_dir=out, overwrite=True)
    assert print_path.read_bytes() == previous
    with pytest.raises(ValueError, match="48000 Hz"):
        render_project(frozen, tmp_path / "wrong-rate.wav", cache_dir=out, sample_rate=44100)
    revised = session.apply({"type": "set_tempo", "tick": 0, "bpm": 100}, expected_revision=1)
    destination = tmp_path / "existing.wav"
    destination.write_bytes(b"keep me")
    with pytest.raises(ValueError, match="stale"):
        render_project(revised, destination, cache_dir=out, overwrite=True)
    assert destination.read_bytes() == b"keep me"
    thawed = session.apply({"type": "thaw_track", "track_id": track.id}, expected_revision=2)
    with pytest.raises(ValueError, match="no longer matches"):
        ProjectSession(thawed).apply(command, expected_revision=3)
    print_path.write_bytes(previous[:-3])
    with pytest.raises(ValueError, match="source changed"):
        render_project(frozen, destination, cache_dir=out, overwrite=True)
    assert destination.read_bytes() == b"keep me"


def test_cli_freeze_thaw_and_relink_do_not_change_original(tmp_path, monkeypatch, capsys):
    project, track = score()
    monkeypatch.setattr(freeze, "render_project", print_pcm)
    src = save_project(project, tmp_path / "original.tunemoves.json")
    before = src.read_bytes()
    frozen = tmp_path / "frozen.tunemoves.json"
    print_path = tmp_path / "print.wav"
    args = ["freeze-track", str(src), "--track", track.id, "--output", str(frozen),
            "--wav", str(print_path)]
    assert cli(args) == 0
    assert cli(args) == 2
    capsys.readouterr()
    clone = shutil.copyfile(print_path, tmp_path / "copy.wav")
    relinked = tmp_path / "relinked.tunemoves.json"
    assert cli(["relink-frozen", str(frozen), "--track", track.id, "-o", str(relinked),
                "--wav", str(clone)]) == 0
    assert FrozenTrack.from_track(load_project(relinked).tracks[0]).asset.path == str(clone.resolve())
    thawed = tmp_path / "thawed.tunemoves.json"
    assert cli(["thaw-track", str(relinked), "--track", track.id, "-o", str(thawed)]) == 0
    assert FROZEN not in load_project(thawed).tracks[0].metadata
    assert src.read_bytes() == before and print_path.read_bytes() == clone.read_bytes()


def test_insufficient_space_or_cancel_never_leaves_a_partial_print(tmp_path, monkeypatch):
    from tunemoves.platform.process import ProcessCancelled

    project, track = score()
    out = tmp_path / "print.wav"
    with pytest.raises(ProcessCancelled):
        freeze.print_instrument(project, track.id, out, cancelled=lambda: True)
    monkeypatch.setattr(freeze.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(ValueError, match="Not enough free space"):
        freeze.print_instrument(project, track.id, out)
    assert not out.exists()


def test_menu_freeze_and_thaw(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["freeze-test"])
    project, track = score()
    original = save_project(project, tmp_path / "original.tunemoves.json")
    target = tmp_path / "native-print.wav"
    picks = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (picks.append(a[3][0]) or a[3][0], True))
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a: (0.25, True))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    monkeypatch.setattr(freeze, "render_project", print_pcm)

    def run(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            actions = window.findChildren(QAction)
            next(a for a in actions if "Freeze instrument track" in a.text().replace("&", "")).trigger()
            until = time.monotonic() + 8
            while window.controller.session.revision == 0:
                assert time.monotonic() < until, window.statusBar().currentMessage()
                QTest.qWait(30)
            assert FrozenTrack.from_track(window.controller.project.tracks[0]).asset.frames == 60000
            next(a for a in actions if "Thaw instrument track" in a.text().replace("&", "")).trigger()
            assert picks[-1].endswith("[frozen]")
            assert FROZEN not in window.controller.project.tracks[0].metadata
            assert target.exists()
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", run)
    assert main([str(original)]) == 0


def test_real_vst_print_survives_missing_plugin(tmp_path):
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin

    installed = os.environ.get("TUNEMOVES_TEST_VST3")
    if not installed:
        pytest.skip("Set TUNEMOVES_TEST_VST3 to a portable native instrument")
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    original = Path(installed)
    portable = tmp_path / original.name
    if original.is_dir():
        shutil.copytree(original, portable)
    else:
        shutil.copyfile(original, portable)
    name = inspect_plugin(portable, python=python)["names"][0]
    project, track = score()
    track.instrument = capture_instrument(portable, name, python=python)
    live = render_project(project, tmp_path / "live.wav", cache_dir=tmp_path / "cache",
                          vst_python=python, tail_seconds=0.25)
    command = freeze.print_instrument(project, track.id, tmp_path / "print.wav",
                                      tail_seconds=0.25, vst_python=python)
    session = ProjectSession(project)
    frozen = session.apply(command, expected_revision=0)
    moved = tmp_path / ("unavailable-" + portable.name)
    assert portable.resolve().is_relative_to(tmp_path.resolve())
    assert moved.resolve().is_relative_to(tmp_path.resolve()) and not moved.exists()
    portable.rename(moved)
    saved = save_project(frozen, tmp_path / "frozen.tunemoves.json")
    restored = load_project(saved)
    result = render_project(restored, tmp_path / "recovered.wav", cache_dir=tmp_path / "other-cache",
                            vst_python=tmp_path / "not-installed.exe", tail_seconds=0.25)
    # Native synth instances may produce different samples on separate renders.
    # The frozen export must equal the verified print through the same track fader.
    with wave.open(str(tmp_path / "print.wav"), "rb") as dry, wave.open(str(result.path), "rb") as wet:
        dry_samples = array("h", dry.readframes(dry.getnframes()))
        wet_samples = array("h", wet.readframes(wet.getnframes()))
    assert wet_samples == array("h", (round(sample * 10 ** (-6 / 20)) for sample in dry_samples))
    assert result.frames == live.frames
    spatial = render_project(restored, tmp_path / "spatial.wav", cache_dir=tmp_path / "other-cache",
                             tail_seconds=0.25, spatial_format="adm")
    assert spatial.spatial["channel_order"] == [f"{track.id}:L", f"{track.id}:R"]
    assert spatial.frames == result.frames
    assert first_samples(result.path)[0] == 60000
    with wave.open(str(result.path), "rb") as stream:
        stream.setpos(24000)
        assert any(stream.readframes(8192))
    assert FrozenTrack.from_track(restored.tracks[0]).to_dict() == command["record"]
