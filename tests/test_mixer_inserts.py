"""Offline insert behavior, real timing and the Windows rack entry point."""
from array import array
import json
import math
import os
from pathlib import Path
import struct
import wave

import pytest

from tunemoves.core import Track, load_project, new_project, save_project
from tunemoves.core.arrangement import import_command
from tunemoves.core.commands import ProjectSession
from tunemoves.core.inserts import Insert, insert_chain
from tunemoves.core.mix_routing import StereoStrip, mix_buses
from tunemoves.core.sections import sections
from tunemoves.render import render_project
from tunemoves.render.inserts import InsertChain


def delay(ms=50, wet=1):
    return {"kind": "delay", "ms": ms, "feedback": 0.5, "wet": wet}


def gain(db):
    return {"kind": "gain", "db": db}


def test_filter_band_and_delay_cross_block_state():
    rate = 48000
    one = [math.sin(2 * math.pi * 100 * frame / rate) for frame in range(24000)]
    two = [math.sin(2 * math.pi * 6000 * frame / rate) for frame in range(24000)]
    for kind, keep in (("lowpass", 0), ("highpass", 1)):
        stereo = array("d", [v for pair in zip(one, two, strict=True) for v in pair])
        chain = InsertChain([Insert.from_dict({"kind": kind, "hz": 800})], rate)
        chain.apply(stereo)
        energy = [sum(x*x for x in stereo[4800 + c::2]) for c in range(2)]
        assert energy[keep] > 20 * energy[1 - keep]
    chain = InsertChain(insert_chain([delay(1), gain(6.020599913279624)]), rate)
    before = array("d", [12, 0] + [0, 0] * 31)
    after = array("d", [0, 0] * 80)
    chain.apply(before)
    chain.apply(after)
    assert before[0] == 0  # all wet
    assert after[(48 - 32) * 2] == pytest.approx(24)
    assert after[(96 - 32) * 2] == pytest.approx(12)
    assert not any(after[1::2])
    with pytest.raises(ValueError, match="Nyquist"):
        InsertChain(insert_chain([{"kind": "lowpass", "hz": 8000}]), 16000)


@pytest.fixture
def sound(tmp_path):
    path = tmp_path / "dry.wav"
    frames = bytearray(48000 * 4)
    struct.pack_into("<hh", frames, 23000 * 4, 4000, 2000)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(frames)
    project = new_project("Impulse timing")
    track = Track("Dry source")
    project.tracks = [track]
    session = ProjectSession(project)
    session.apply(import_command(path, track_id=track.id), expected_revision=0)
    return session, track.id, path


def pcm(path, start=0, frames=None):
    with wave.open(str(path), "rb") as audio:
        audio.setpos(start)
        return audio.readframes(frames if frames is not None else audio.getnframes())


def test_track_and_bus_inserts_preserve_section_lookback_and_exact_samples(sound, tmp_path):
    session, track, source = sound
    before = source.read_bytes()
    with_bus = session.apply({"type": "add_mix_bus", "name": "Echo bus"}, expected_revision=1)
    bus, = mix_buses(with_bus)
    session.apply({"type": "set_track_strip", "track_id": track,
                   "strip": {"bus_id": bus, "inserts": [delay()]}}, expected_revision=2)
    session.apply({"type": "set_mix_bus", "bus_id": bus,
                   "changes": {"inserts": [gain(-6.020599913279624)]}}, expected_revision=3)
    project = session.apply({"type": "set_section", "name": "Echo only", "start_tick": 480,
                             "end_tick": 640}, expected_revision=4)
    full = render_project(project, tmp_path / "wet-full.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    section = sections(project)[0]
    partial = render_project(project, tmp_path / "wet-section.wav", cache_dir=tmp_path / "cache",
                             tail_seconds=0, section_id=section.id)
    first, last = section.sample_range(project, 48000)
    assert pcm(partial.path) == pcm(full.path, first, last - first)
    assert struct.unpack("<hh", pcm(full.path, 23000, 1)) == (0, 0)
    assert struct.unpack("<hh", pcm(full.path, 25400, 1)) == (2000, 1000)
    assert struct.unpack("<hh", pcm(full.path, 27800, 1)) == (1000, 500)
    assert source.read_bytes() == before
    assert full.stereo_routing["strips"][track]["inserts"][0]["kind"] == "delay"
    assert full.stereo_routing["buses"][0]["inserts"][0]["kind"] == "gain"
    assert "insert_order" in json.loads(partial.receipt_path.read_bytes())["stereo_routing"]


def test_stateful_automation_does_not_reset_and_spatial_stops_explicitly(sound, tmp_path):
    session, track, _ = sound
    project = session.apply({"type": "set_track_strip", "track_id": track,
                             "strip": {"keyframes": [{"tick": 450, "gain_db": -48},
                                                     {"tick": 460, "gain_db": 0}],
                                       "inserts": [delay()]}}, expected_revision=1)
    destination = tmp_path / "untouched.wav"
    destination.write_bytes(b"previous")
    with pytest.raises(ValueError, match="inserts require ordinary stereo"):
        render_project(project, destination, spatial_format="5.1", overwrite=True)
    assert destination.read_bytes() == b"previous"
    wet = render_project(project, tmp_path / "after-fader.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    # A fader placed after the insert opens before the returning echo.
    assert struct.unpack("<hh", pcm(wet.path, 25400, 1)) == (4000, 2000)


def test_validation_persistence_bypass_and_older_fader_edit(sound, tmp_path):
    session, track, _ = sound
    with pytest.raises(ValueError, match="cannot exceed"):
        session.apply({"type": "set_track_strip", "track_id": track,
                       "strip": {"inserts": [delay(2000)] * 5}}, expected_revision=1)
    with pytest.raises(ValueError, match="Invalid settings"):
        session.apply({"type": "set_track_strip", "track_id": track,
                       "strip": {"inserts": [{"kind": "delay", "ms": 30}]}}, expected_revision=1)
    no_fx = render_project(session.project, tmp_path / "dry-render.wav", cache_dir=tmp_path / "cache")
    rack = [delay() | {"enabled": False}]
    disabled = session.apply({"type": "set_track_strip", "track_id": track,
                              "strip": {"inserts": rack}}, expected_revision=1)
    saved = load_project(save_project(disabled, tmp_path / "bypassed.tunemoves.json"))
    assert [i.to_dict() for i in StereoStrip.from_track(saved.tracks[0]).inserts] == rack
    bypassed = render_project(saved, tmp_path / "bypassed.wav", cache_dir=tmp_path / "cache")
    assert bypassed.path.read_bytes() == no_fx.path.read_bytes()
    edited = session.apply({"type": "set_track_strip", "track_id": track,
                            "strip": {"balance": -0.5}}, expected_revision=2)
    assert StereoStrip.from_track(edited.tracks[0]).inserts
    cleared = session.apply({"type": "set_track_strip", "track_id": track,
                             "strip": {"inserts": []}}, expected_revision=3)
    assert not StereoStrip.from_track(cleared.tracks[0]).inserts
    assert StereoStrip.from_track(session.undo(expected_revision=4).tracks[0]).inserts


def test_native_rack_order_and_undo(sound, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.inserts import InsertDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["insert-rack"])
    session, _, _ = sound
    path = save_project(session.project, tmp_path / "session.tunemoves.json")
    before = path.read_bytes()
    errors = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (a[3][0], True))

    def interact():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, InsertDialog) and w.isVisible()]
        try:
            dialog.kind.setCurrentIndex(dialog.kind.findData("lowpass"))
            dialog.commit.click()
            dialog.new()
            dialog.kind.setCurrentIndex(dialog.kind.findData("delay"))
            dialog.controls["ms"].setValue(125)
            dialog.commit.click()
            dialog.move(-1)
            assert dialog.list.item(0).text().startswith("Stereo delay")
            dialog.new()
            dialog.kind.setCurrentIndex(dialog.kind.findData("compressor"))
            dialog.controls["threshold_db"].setValue(-24)
            dialog.commit.click()
            dialog.new()
            dialog.kind.setCurrentIndex(dialog.kind.findData("limiter"))
            dialog.controls["ceiling_db"].setValue(-2)
            dialog.commit.click()
            dialog.finish()
        except Exception as error:
            errors.append(error)
            dialog.reject()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Track / bus inserts" in a.text().replace("&", "")]
            QTimer.singleShot(5, interact)
            action.trigger()
            if errors:
                raise errors[0]
            items = StereoStrip.from_track(window.controller.project.tracks[0]).inserts
            assert [item.kind for item in items] == ["delay", "lowpass", "compressor", "limiter"]
            assert dict(items[0].values)["ms"] == 125
            assert dict(items[2].values)["threshold_db"] == -24 and dict(items[3].values)["ceiling_db"] == -2
            assert window.controller.session.can_undo and path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0


def test_real_frozen_vst_is_dry_and_inserts_remain_editable(tmp_path):
    plugin = os.environ.get("TUNEMOVES_TEST_VST3")
    if not plugin:
        pytest.skip("Set TUNEMOVES_TEST_VST3 for the native freeze/insert render")
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin
    from tunemoves.render.freeze import print_instrument

    path = Path(plugin)
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    assignment = capture_instrument(path, inspect_plugin(path, python=python)["names"][0], python=python)
    p = new_project("Dry instrument print")
    t = Track("Synth", instrument=assignment)
    t.add_note(60, 0, 480)
    p.tracks = [t]
    session = ProjectSession(p)
    edited = session.apply({"type": "set_track_strip", "track_id": t.id,
                            "strip": {"inserts": [gain(-6.020599913279624)]}}, expected_revision=0)
    print_path = tmp_path / "dry-native.wav"
    command = print_instrument(edited, t.id, print_path, tail_seconds=0.1, vst_python=python)
    frozen = session.apply(command, expected_revision=1)
    rendered = render_project(frozen, tmp_path / "half-level.wav", cache_dir=tmp_path / "cache", tail_seconds=0.1)
    wet = array("h")
    wet.frombytes(pcm(rendered.path))
    dry = array("h")
    dry.frombytes(pcm(print_path))
    assert any(dry)
    assert max(abs(a - b / 2) for a, b in zip(wet, dry, strict=True)) <= 0.5
    assert StereoStrip.from_track(frozen.tracks[0]).inserts
