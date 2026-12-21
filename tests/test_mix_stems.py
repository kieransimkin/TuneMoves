from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import time

import pytest

from tunemoves.cli import main
from tunemoves.core import Track, save_project
from tunemoves.core.sections import sections
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project
from tunemoves.render.stems import export_mix_stems
from test_mixer_sends import HALF, ECHO, PULSE, bus_edit, pair, read, set_strip
from test_mixer_sends import sent

sends_fixture = sent


@pytest.fixture(autouse=True)
def no_live_tray(monkeypatch):
    from tunemoves.integrations import vibeflow

    @contextmanager
    def detached(*, desktop):
        yield None

    monkeypatch.setattr(vibeflow, "producer", detached)


def float_samples(result, member):
    data = (result.directory / member["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == member["sha256"]
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    assert struct.unpack_from("<I", data, 4) == (len(data) - 8,)
    assert struct.unpack_from("<HHI", data, 20) == (3, 2, result.sample_rate)
    assert data[38:42] == b"fact" and data[50:54] == b"data"
    assert struct.unpack_from("<I", data, 46) == (result.frames,)
    return [x for (x,) in struct.iter_unpack("<f", data[58:])]


def test_routed_stems_sum_to_master_and_preserve_section_state(sends_fixture, tmp_path):
    session, left, right, main_bus, bus = sends_fixture
    bus_edit(session, main_bus, mute=True)
    bus_edit(session, bus, inserts=[{"kind": "delay", "ms": 50, "feedback": 0.5, "wet": 1}])
    set_strip(session, left, strip={"bus_id": main_bus, "balance": -1,
                                   "sends": [{"bus_id": bus, "tap": "pre", "gain_db": HALF}]})
    set_strip(session, right, strip={"balance": 1, "sends": [{"bus_id": bus, "gain_db": HALF}]})
    project = session.apply({"type": "set_section", "name": "Tail", "start_tick": 480, "end_tick": 700},
                            expected_revision=session.revision)
    common = {"cache_dir": tmp_path / "cache", "tail_seconds": 0, "master_gain_db": HALF}
    result = export_mix_stems(project, tmp_path / "mix", **common)
    baseline = render_project(project, tmp_path / "normal.wav", **common)
    assert baseline.path.read_bytes() == result.path.read_bytes()
    manifest = json.loads(result.manifest.read_bytes())
    direct, returned = manifest["stems"]
    assert (direct["kind"], direct["id"]) == ("track", right)
    assert (returned["kind"], returned["id"]) == ("bus", bus)
    tracks = [float_samples(result, member) for member in (direct, returned)]
    assert tracks[0][2 * PULSE:2 * PULSE + 2] == [0.0, 2000 / 32768]
    assert tracks[1][2 * ECHO:2 * ECHO + 2] == [1000 / 32768, 1500 / 32768]
    assert [round((a + b) * 32768) for a, b in zip(*tracks, strict=True)] == [
        x for (x,) in struct.iter_unpack("<h", read(result.path))]
    section, = sections(project)
    sliced = export_mix_stems(project, tmp_path / "section", section_id=section.id, **common)
    metadata = json.loads(sliced.manifest.read_bytes())
    start, end = section.sample_range(project, result.sample_rate)
    assert metadata["start_sample"] == start and sliced.frames == end - start
    for member, whole in zip(metadata["stems"], tracks, strict=True):
        assert float_samples(sliced, member) == whole[2 * start:2 * end]


def test_bus_limiter_stem_is_the_processed_sum(sends_fixture, tmp_path):
    session, left, right, _, bus = sends_fixture
    bus_edit(session, bus, inserts=[{"kind": "gain", "db": 18},
                                   {"kind": "limiter", "ceiling_db": -18, "release_ms": 100}])
    set_strip(session, left, strip={"bus_id": bus})
    set_strip(session, right, strip={"bus_id": bus})
    result = export_mix_stems(session.project, tmp_path / "limited-stems", tail_seconds=0,
                              cache_dir=tmp_path / "cache")
    member, = json.loads(result.manifest.read_bytes())["stems"]
    assert (member["kind"], member["id"]) == ("bus", bus)
    samples = float_samples(result, member)
    assert max(map(abs, samples)) == pytest.approx(10 ** (-18 / 20))
    assert [round(value * 32768) for value in samples] == [
        x for (x,) in struct.iter_unpack("<h", read(result.path))]


def test_cli_preserves_float_headroom_without_overwriting(sends_fixture, tmp_path):
    session, _, right, _, _ = sends_fixture
    project = session.apply({"type": "set_mixer", "track_id": right, "mute": True},
                            expected_revision=session.revision)
    score = save_project(project, tmp_path / "score.tunemoves.json")
    dest = tmp_path / "stems"
    args = ["export-stems", str(score), str(dest), "--tail", "0", "--master-gain-db", "24",
            "--cache-dir", str(tmp_path / "cache")]
    assert main(args) == 0
    metadata = json.loads((dest / "mix-stems.json").read_bytes())
    member, = metadata["stems"]
    data = (dest / member["file"]).read_bytes()
    assert struct.unpack_from("<f", data, 58 + 8 * PULSE)[0] > 1
    assert pair(dest / "master.wav", PULSE)[0] == 32767
    assert metadata["master"]["clipped_samples"] > 0
    assert main(args) != 0
    assert (dest / member["file"]).read_bytes() == data


def test_cancel_never_publishes_an_export_folder(sends_fixture, tmp_path):
    session, *_ = sends_fixture
    dest = tmp_path / "stems"
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 10

    with pytest.raises(ProcessCancelled):
        export_mix_stems(session.project, dest, tail_seconds=0, cancelled=cancelled,
                         cache_dir=tmp_path / "cache")
    assert not dest.exists()
    assert not list(tmp_path.glob("tm-stems-*"))


def test_native_exports_without_changing_open_project(sends_fixture, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mix-stem-export"])
    session, *_ = sends_fixture
    score = save_project(session.project, tmp_path / "native.tunemoves.json")
    original = score.read_bytes()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("native-stems", True))

    def interact(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Export mix stems" in a.text().replace("&", "")]
            action.trigger()
            deadline = time.monotonic() + 12
            while window.job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            assert window.job is None, "Export did not finish"
            manifest = json.loads((tmp_path / "native-stems" / "mix-stems.json").read_bytes())
            assert len(manifest["stems"]) == 2
            assert score.read_bytes() == original and not window.controller.dirty
            assert window.last_render is None
        finally:
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", interact)
    assert desktop([str(score)]) == 0


def test_native_vst_and_audio_share_reference_clock(sends_fixture, tmp_path):
    plugin = os.environ.get("TUNEMOVES_TEST_VST3")
    if not plugin:
        pytest.skip("Set TUNEMOVES_TEST_VST3 for a real mixed instrument stem.")
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin

    session, _, right, _, _ = sends_fixture
    project = session.apply({"type": "set_mixer", "track_id": right, "mute": True},
                            expected_revision=session.revision)
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    path = Path(plugin)
    instrument = capture_instrument(path, inspect_plugin(path, python=python)["names"][0], python=python)
    synth = Track("Native OB-Xf", instrument=instrument)
    synth.add_note(57, 0, 960)
    project.tracks.append(synth)
    common = {"cache_dir": tmp_path / "cache", "vst_python": python, "tail_seconds": 0.1}
    result = export_mix_stems(project, tmp_path / "vst", **common)
    members = json.loads(result.manifest.read_bytes())["stems"]
    assert len(members) == 2
    tracks = [float_samples(result, member) for member in members]
    assert any(tracks[1][:8192])
    assert [max(-32768, min(32767, round((a + b) * 32768))) for a, b in zip(*tracks, strict=True)] == [
        x for (x,) in struct.iter_unpack("<h", read(result.path))]
    # Independent synth instances can differ; compare to this pass's master.
    assert tracks[0][2 * PULSE:2 * PULSE + 2] == [4000 / 32768, 2000 / 32768]
