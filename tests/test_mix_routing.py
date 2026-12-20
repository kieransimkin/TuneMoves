"""Reference samples and actual Qt authoring for the offline stereo mixer."""
from array import array
import json
from pathlib import Path
import time
from uuid import uuid4
import wave

from jsonschema import Draft202012Validator
import pytest

from test_arrangement import wav
from test_render_project import assigned as instrument_fixture, worker as worker_fixture
from tunemoves.core import new_project, save_project
from tunemoves.core.arrangement import import_command
from tunemoves.core.commands import ProjectSession, RevisionConflictError
from tunemoves.core.mix_routing import StereoStrip, mix_buses
from tunemoves.render import render_project

assigned = instrument_fixture
worker = worker_fixture

HALF_DB = -6.020599913279624


def commands(session, *items):
    for item in items:
        session.apply(item, expected_revision=session.revision)
    return session.project


def setup_mix(tmp_path, frames=12002, value=8000):
    source = wav(tmp_path / "source.wav", [value] * frames, rate=8000)
    direct = wav(tmp_path / "direct.wav", [500] * frames, rate=8000)
    session = ProjectSession(new_project("Offline stereo test"))
    ids = [str(uuid4()) for _ in range(2)]
    commands(session, *({"type": "add_audio_track", "track_id": tid, "name": name}
                        for tid, name in zip(ids, ("Source", "Direct"), strict=True)))
    commands(session, import_command(source, ids[0]), import_command(direct, ids[1]))
    return session, ids, source


def sample(path, index):
    with wave.open(str(path), "rb") as inp:
        inp.setpos(index)
        return tuple(array("h", inp.readframes(1)))


def render(session, tmp_path, name, **kwargs):
    return render_project(session.project, tmp_path / f"{name}.wav", cache_dir=tmp_path / "cache",
                          sample_rate=8000, tail_seconds=0, **kwargs)


def test_bus_and_track_gain_ramps_balance_and_tempo_exact(tmp_path):
    session, (source, _), original = setup_mix(tmp_path)
    original_bytes = original.read_bytes()
    before = render(session, tmp_path, "before")
    assert sample(before.path, 8192) == (8500, 8500)
    assert "stereo_routing" not in before.to_dict()
    bus = str(uuid4())
    add = {"type": "add_mix_bus", "bus_id": bus, "name": "Instruments"}
    route = {"type": "set_track_strip", "track_id": source, "strip": {"bus_id": bus, "balance": -1,
             "keyframes": [{"tick": 0, "gain_db": HALF_DB}, {"tick": 960, "gain_db": 0}]}}
    automate = {"type": "set_mix_bus", "bus_id": bus, "changes": {"gain_db": HALF_DB,
                "keyframes": [{"tick": 960, "gain_db": -HALF_DB}]}}
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
    for cmd in (add, route, automate):
        validator.validate(cmd)
    commands(session, {"type": "set_tempo", "tick": 480, "bpm": 60}, add, route, automate)
    result = render(session, tmp_path, "routed")
    for frame in (0, 4000, 8191, 8192, 11999, 12000, 12001):
        g = 0.5 + 0.5 * min(1, frame / 12000)
        assert sample(result.path, frame) == (round(500 + 8000 * g * g), 500)
    record = json.loads(result.receipt_path.read_text(encoding="utf-8"))
    assert record["stereo_routing"]["strips"][source]["bus_id"] == bus
    assert record["stereo_routing"]["buses"][0]["name"] == "Instruments"
    assert original.read_bytes() == original_bytes
    with pytest.raises(ValueError, match="ordinary stereo WAV"):
        render(session, tmp_path, "surround", spatial_format="5.1")
    assert not (tmp_path / "surround.wav").exists()


def test_mix_bus_no_premature_clipping_mute_solo_and_undo(tmp_path):
    session, ids, original = setup_mix(tmp_path, frames=32, value=30000)
    peak = wav(tmp_path / "second.wav", [30000] * 32, rate=8000)
    from tunemoves.core.arrangement import track_clips

    second, = track_clips(session.project.tracks[1])
    commands(session, {"type": "remove_audio_clip", "track_id": ids[1], "clip_id": second.id},
             import_command(peak, ids[1]))
    bus = str(uuid4())
    commands(session, {"type": "add_mix_bus", "bus_id": bus, "name": "Pair"},
             *({"type": "set_track_strip", "track_id": tid, "strip": {"bus_id": bus}} for tid in ids),
             {"type": "set_mix_bus", "bus_id": bus, "changes": {"gain_db": HALF_DB}})
    mixed = render(session, tmp_path, "sum")
    assert mixed.clipped_samples == 0 and sample(mixed.path, 0) == (30000, 30000)
    commands(session, {"type": "set_mixer", "track_id": ids[0], "solo": True})
    assert sample(render(session, tmp_path, "solo").path, 5) == (15000, 15000)
    commands(session, {"type": "set_mixer", "track_id": ids[0], "solo": False},
             {"type": "set_track_strip", "track_id": ids[1], "strip": {}},
             {"type": "set_mix_bus", "bus_id": bus, "changes": {"mute": True}})
    original.unlink()  # A muted bus must not open the offline source.
    assert sample(render(session, tmp_path, "muted").path, 0) == (30000, 30000)
    revision = session.revision
    with pytest.raises(ValueError, match="elsewhere"):
        session.apply({"type": "remove_mix_bus", "bus_id": bus}, expected_revision=revision)
    with pytest.raises(RevisionConflictError):
        session.apply({"type": "set_track_strip", "track_id": ids[0], "strip": {}},
                      expected_revision=revision - 1)
    assert session.revision == revision
    assert not mix_buses(session.undo(expected_revision=revision))[bus].mute


def test_invalid_strip_is_atomic(tmp_path):
    session, (track, _), _ = setup_mix(tmp_path, frames=8)
    before = session.project.to_dict()
    for strip in ({"bus_id": str(uuid4())}, {"balance": 2}, {"keyframes": [
        {"tick": 480, "gain_db": -3}, {"tick": 0, "gain_db": 0},
    ]}):
        with pytest.raises(ValueError):
            session.apply({"type": "set_track_strip", "track_id": track, "strip": strip,
                           "levels": {"mute": True}}, expected_revision=session.revision)
        assert session.project.to_dict() == before


def test_native_stereo_mixer_authors_and_renders(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mixer import StereoMixerDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("TUNEMOVES_CACHE_DIR", str(tmp_path / "app-cache"))
    session, (track, _), _ = setup_mix(tmp_path, frames=800)
    project = session.project
    path = save_project(project, tmp_path / "original.tunemoves.json")
    original = path.read_bytes()
    app = QApplication.instance() or QApplication(["native-mixer-test"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("Drum group", True))

    def mixer_dialog(dialog):
        dialog.add_bus.click()
        assert len(mix_buses(dialog.current_project())) == 1
        assert dialog.target.currentText() == "Bus: Drum group"
        dialog.gain.setValue(-6)
        dialog.apply_button.click()
        dialog.target.setCurrentIndex(0)
        assert dialog.target.currentText() == "Track: Source"
        dialog.output.setCurrentIndex(1)
        dialog.balance.setValue(1)
        dialog.automation.setPlainText("0 -6\n960 0")
        dialog.apply_button.click()
        return 0

    def main_window(_):
        window, = [win for win in app.topLevelWidgets() if isinstance(win, QMainWindow) and win.isVisible()]
        try:
            action, = [action for action in window.findChildren(QAction) if "Stereo mixer" in action.text()]
            action.trigger()
            actual = window.controller.project
            bus, = mix_buses(actual).values()
            authored = next(item for item in actual.tracks if item.id == track)
            strip = StereoStrip.from_track(authored)
            assert strip.bus_id == bus.id and strip.balance == 1
            assert strip.keyframes[0].gain_db == -6 and actual.revision == project.revision + 3
            output = tmp_path / "native.wav"
            window.start_render(output, overwrite=False)
            end = time.monotonic() + 12
            while window.job is not None and not window.job.done():
                assert time.monotonic() < end
                QTest.qWait(20)
            if window.job is not None:
                window.job.result()
                window.poll_render()
            assert sample(output, 0) == (500, round(500 + 8000 * 10 ** (-12 / 20)))
            assert path.read_bytes() == original
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(StereoMixerDialog, "exec", mixer_dialog)
    monkeypatch.setattr(QApplication, "exec", main_window)
    assert main([str(path)]) == 0

def test_routed_instrument_pcm_reuses_cache_and_sums_with_clips(tmp_path, assigned, worker):
    import sys

    track = assigned.tracks[0]
    session = ProjectSession(assigned)
    audio_track, bus = str(uuid4()), str(uuid4())
    source = wav(tmp_path / "grouped.wav", [500] * 800, rate=8000)
    commands(session, {"type": "add_audio_track", "track_id": audio_track, "name": "Audio"},
             import_command(source, audio_track), {"type": "add_mix_bus", "name": "Group", "bus_id": bus},
             {"type": "set_mix_bus", "bus_id": bus, "changes": {"gain_db": HALF_DB}},
             *({"type": "set_track_strip", "track_id": tid, "strip": {"bus_id": bus}}
               for tid in (track.id, audio_track)))
    result = render(session, tmp_path, "instrument bus", executable=sys.executable)
    assert sample(result.path, 0) == (750, 2250) and len(worker["calls"]) == 2
    commands(session, {"type": "set_track_strip", "track_id": track.id,
                       "strip": {"bus_id": bus, "balance": 1}})
    again = render(session, tmp_path, "new routing", executable=sys.executable)
    assert sample(again.path, 0) == (250, 2250)
    assert len(worker["calls"]) == 2 and all(r.cache_hit for r in again.track_receipts)
