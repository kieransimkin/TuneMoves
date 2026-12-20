"""Auxiliary send routing, exact stereo output and the native editor."""
import json
import struct
import wave

import pytest

from tunemoves.core import Track, load_project, new_project, save_project
from tunemoves.core.arrangement import import_command
from tunemoves.core.commands import ProjectSession
from tunemoves.core.mix_routing import StereoStrip, mix_buses
from tunemoves.core.sections import sections
from tunemoves.render import render_project

HALF = -6.020599913279624
PULSE = 23000
ECHO = 25400


@pytest.fixture
def sent(tmp_path):
    project = new_project("Parallel delay")
    left, right = Track("Pre send"), Track("Post send")
    project.tracks = [left, right]
    session = ProjectSession(project)
    for track, sample in ((left, (4000, 2000)), (right, (1000, 4000))):
        source = tmp_path / f"{track.name}.wav"
        frames = bytearray(48000 * 4)
        struct.pack_into("<hh", frames, PULSE * 4, *sample)
        with wave.open(str(source), "wb") as audio:
            audio.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            audio.writeframes(frames)
        session.apply(import_command(source, track_id=track.id), expected_revision=session.revision)
    for name in ("Muted main", "Shared return"):
        session.apply({"type": "add_mix_bus", "name": name}, expected_revision=session.revision)
    main, echo = mix_buses(session.project)
    return session, left.id, right.id, main, echo


def set_strip(session, track_id, *, strip, **levels):
    return session.apply({"type": "set_track_strip", "track_id": track_id,
                          "strip": strip, **({"levels": levels} if levels else {})},
                         expected_revision=session.revision)


def bus_edit(session, bus, **changes):
    return session.apply({"type": "set_mix_bus", "bus_id": bus, "changes": changes},
                         expected_revision=session.revision)


def read(path, start=0, frames=None):
    with wave.open(str(path), "rb") as audio:
        audio.setpos(start)
        return audio.readframes(audio.getnframes() if frames is None else frames)


def pair(path, start):
    return struct.unpack("<hh", read(path, start, 1))


def render(project, path, section=None):
    return render_project(project, path, cache_dir=path.parent / "cache", tail_seconds=0, section_id=section)


def test_shared_return_keeps_independent_pre_post_and_main_paths(sent, tmp_path):
    session, left, right, main, bus = sent
    bus_edit(session, main, mute=True)
    bus_edit(session, bus, inserts=[{"kind": "delay", "ms": 50, "feedback": 0.5, "wet": 1}])
    set_strip(session, left, strip={"bus_id": main, "balance": -1,
                                    "inserts": [{"kind": "gain", "db": HALF}],
                                    "sends": [{"bus_id": bus, "tap": "pre", "gain_db": HALF}]},
              gain_db=HALF)
    project = set_strip(session, right, strip={"balance": 1, "sends": [{"bus_id": bus, "gain_db": HALF}]},
                        gain_db=HALF)
    master = render(project, tmp_path / "shared.wav")
    assert pair(master.path, PULSE) == (0, 2000)
    assert pair(master.path, ECHO) == (1000, 1500)
    assert pair(master.path, ECHO + 2400) == (500, 750)
    receipt = json.loads(master.receipt_path.read_bytes())
    assert receipt["stereo_routing"]["strips"][left]["sends"][0]["tap"] == "pre"
    assert receipt["stereo_routing"]["strips"][right]["sends"][0]["tap"] == "post"
    assert "send_taps" in receipt["stereo_routing"]

    muted_return = bus_edit(session, bus, mute=True)
    dry = render(muted_return, tmp_path / "dry.wav")
    assert pair(dry.path, PULSE) == (0, 2000) and pair(dry.path, ECHO) == (0, 0)
    bus_edit(session, bus, mute=False)
    solo = session.apply({"type": "set_mixer", "track_id": right, "solo": True},
                         expected_revision=session.revision)
    isolated = render(solo, tmp_path / "solo.wav")
    assert pair(isolated.path, ECHO) == (0, 1000)


def test_send_automation_carries_echo_into_sample_exact_section(sent, tmp_path):
    session, left, right, _, bus = sent
    bus_edit(session, bus, inserts=[{"kind": "delay", "ms": 50, "feedback": 0, "wet": 1}])
    session.apply({"type": "set_mixer", "track_id": right, "mute": True}, expected_revision=session.revision)
    set_strip(session, left, strip={"sends": [{"bus_id": bus, "tap": "pre", "gain_db": HALF,
                                             "keyframes": [{"tick": 460, "gain_db": -HALF}]}]})
    project = session.apply({"type": "set_section", "name": "Tail", "start_tick": 480, "end_tick": 700},
                            expected_revision=session.revision)
    full = render(project, tmp_path / "full.wav")
    section, = sections(project)
    ranged = render(project, tmp_path / "section.wav", section.id)
    start, end = section.sample_range(project, 48000)
    assert pair(full.path, ECHO) == (4000, 2000)
    assert read(ranged.path) == read(full.path, start, end - start)


def test_send_references_and_malformed_routes_fail_without_mutation(sent, tmp_path):
    session, left, _, main, bus = sent
    bad = [
        {"bus_id": bus, "sends": [{"bus_id": bus, "gain_db": 0}]},
        {"sends": [{"bus_id": bus, "gain_db": 0}] * 2},
        {"sends": [{"bus_id": main, "gain_db": 0}] * 9},
        {"sends": [{"bus_id": "00000000-0000-4000-8000-000000000000", "gain_db": 0}]},
        {"sends": [{"bus_id": bus, "gain_db": float("inf")}]},
    ]
    before = session.project.to_dict()
    for strip in bad:
        with pytest.raises(ValueError):
            set_strip(session, left, strip=strip)
        assert session.project.to_dict() == before
    project = set_strip(session, left, strip={"sends": [{"bus_id": bus, "gain_db": -12, "enabled": False}]})
    with pytest.raises(ValueError, match="Remove the bus's auxiliary sends"):
        session.apply({"type": "remove_mix_bus", "bus_id": bus}, expected_revision=project.revision)
    recolored = set_strip(session, left, strip={"balance": -0.5}, gain_db=-6)
    assert not StereoStrip.from_track(recolored.tracks[0]).sends[0].enabled
    saved = save_project(recolored, tmp_path / "send.tunemoves.json")
    assert StereoStrip.from_track(load_project(saved).tracks[0]).sends[0].bus_id == bus
    cleared = set_strip(session, left, strip={"sends": []})
    session.apply({"type": "remove_mix_bus", "bus_id": bus}, expected_revision=cleared.revision)
    assert bus not in mix_buses(session.project)


def test_disabled_send_does_not_activate_stereo_routing(sent, tmp_path):
    session, left, _, _, bus = sent
    normal = render(session.project, tmp_path / "normal.wav")
    project = set_strip(session, left, strip={"sends": [{"bus_id": bus, "gain_db": 0, "enabled": False}]})
    bypass = render(project, tmp_path / "bypass.wav")
    assert bypass.path.read_bytes() == normal.path.read_bytes()
    assert bypass.stereo_routing is None
    project = set_strip(session, left, strip={"sends": [{"bus_id": bus, "gain_db": 0}]})
    with pytest.raises(ValueError, match="including sends"):
        render_project(project, tmp_path / "spatial.wav", spatial_format="5.1")


def test_native_sends_dialog_and_undo(sent, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sends import SendsDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["parallel-sends"])
    session, left, _, _, bus = sent
    path = save_project(session.project, tmp_path / "project.tunemoves.json")
    before = path.read_bytes()
    errors = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (a[3][0], True))

    def interact():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, SendsDialog) and w.isVisible()]
        try:
            dialog.dest.setCurrentIndex(dialog.dest.findData(bus))
            dialog.tap.setCurrentIndex(dialog.tap.findData("pre"))
            dialog.level.setValue(-9)
            dialog.gain_points.setPlainText("480 3")
            dialog.put()
            assert dialog.list.count() == 1
            dialog.finish()
        except Exception as error:
            errors.append(error)
            dialog.reject()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Track sends" in a.text().replace("&", "")]
            QTimer.singleShot(5, interact)
            action.trigger()
            if errors:
                raise errors[0]
            track = window.controller.project.tracks[0]
            assert track.id == left
            send, = StereoStrip.from_track(track).sends
            assert send.bus_id == bus and send.tap == "pre" and send.gain_db == -9
            assert send.keyframes[0].tick == 480 and send.keyframes[0].gain_db == 3
            assert window.controller.session.can_undo
            assert before == path.read_bytes()
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0
