"""Precision and round-trip acceptance for offline stereo output."""
from contextlib import contextmanager
import json
import math
import struct
import time
import wave

import pytest

from test_arrangement import session_with_clip, wav
from test_vibeflow import Service
from tunemoves.cli import main
from tunemoves.core import save_project
from tunemoves.core.sections import sections
from tunemoves.integrations import vibeflow
from tunemoves.render import render_project
from tunemoves.render.stereo_wav import file_size

HALF_DB = -6.020599913279624


@pytest.fixture(autouse=True)
def no_live_tray(monkeypatch):
    @contextmanager
    def detached(*, desktop):
        yield None
    monkeypatch.setattr(vibeflow, "producer", detached)


def render(project, path, **kwargs):
    return render_project(project, path, sample_rate=8000, tail_seconds=0,
                          cache_dir=path.parent / "cache", **kwargs)


def pcm_values(path):
    with wave.open(str(path), "rb") as reader:
        width = reader.getsampwidth()
        data = reader.readframes(reader.getnframes())
    return [int.from_bytes(data[i:i + width], "little", signed=True)
            for i in range(0, len(data), width)]


def float_values(path):
    data = path.read_bytes()
    assert data[8:12] == b"WAVE" and struct.unpack_from("<H", data, 20)[0] == 3
    assert data[38:42] == b"fact" and data[50:54] == b"data"
    assert struct.unpack_from("<I", data, 46)[0] * 8 == len(data) - 58
    return [x for (x,) in struct.iter_unpack("<f", data[58:])]


def test_precision_is_retained_before_integer_quantization(tmp_path):
    src = wav(tmp_path / "src.wav", [1, -1, 32767, -32768], channels=2)
    session, _ = session_with_clip(src)
    original = src.read_bytes()
    project = session.project
    standard = render(project, tmp_path / "default.wav", master_gain_db=HALF_DB)
    high = render(project, tmp_path / "pcm24.wav", encoding="pcm24", master_gain_db=HALF_DB)
    floating = render(project, tmp_path / "float.wav", encoding="float32", master_gain_db=HALF_DB)
    assert pcm_values(standard.path) == [0, 0, 16384, -16384]
    assert pcm_values(high.path) == [128, -128, 4194176, -4194304]
    assert float_values(floating.path) == [0.5 / 32768, -0.5 / 32768, 16383.5 / 32768, -0.5]
    assert struct.unpack_from("<HHI", high.path.read_bytes(), 20) == (1, 2, 8000)
    for item in (standard, high, floating):
        data = json.loads(item.receipt_path.read_bytes())
        assert data["wav_encoding"] == item.wav_encoding
        assert data["signal_levels"]["peak_dbfs"] == pytest.approx(HALF_DB)
        assert data["clipped_samples"] == data["signal_levels"]["over_full_scale_samples"] == 0
    assert src.read_bytes() == original


def test_float_headroom_and_pcm24_clipping_are_distinct(tmp_path):
    session, _ = session_with_clip(wav(tmp_path / "src.wav", [24000, -24000] * 3, channels=2))
    project = session.project
    high = render(project, tmp_path / "capped.wav", encoding="pcm24", master_gain_db=-HALF_DB)
    floating = render(project, tmp_path / "headroom.wav", encoding="float32", master_gain_db=-HALF_DB)
    assert pcm_values(high.path) == [8388607, -8388608] * 3 and high.clipped_samples == 6
    assert float_values(floating.path) == [48000 / 32768, -48000 / 32768] * 3
    assert floating.clipped_samples == 0
    assert high.signal_levels == floating.signal_levels == {
        "over_full_scale_samples": 6, "peak_dbfs": pytest.approx(20 * math.log10(48000 / 32768))}


@pytest.mark.parametrize("codec", ["pcm24", "float32"])
def test_section_matches_full_mix_with_effect_preroll(tmp_path, codec):
    source = [0] * 8000
    source[3800] = 9000
    session, track = session_with_clip(wav(tmp_path / "pulse.wav", source))
    session.apply({"type": "set_track_strip", "track_id": track,
                   "strip": {"inserts": [{"kind": "delay", "ms": 50, "feedback": 0.5, "wet": 1}]}},
                  session.revision)
    full = render(session.project, tmp_path / "full.wav", encoding=codec)
    project = session.apply({"type": "set_section", "name": "Reverb tail", "start_tick": 480, "end_tick": 720},
                            session.revision)
    section, = sections(project)
    part = render(project, tmp_path / "part.wav", section_id=section.id, encoding=codec)
    first, last = section.sample_range(project, 8000)
    data = pcm_values if codec == "pcm24" else float_values
    assert part.frames == last - first
    assert data(part.path) == data(full.path)[first * 2:last * 2]
    assert any(data(part.path))


def test_cli_preflight_sizes_and_legacy_restrictions(tmp_path, capsys):
    session, _ = session_with_clip(wav(tmp_path / "source.wav", [10] * 800))
    score = save_project(session.project, tmp_path / "score.tunemoves.json")
    output = tmp_path / "cli.wav"
    common = ["--encoding", "float32", "--tail", "0", "--cache-dir", str(tmp_path / "cache")]
    assert main(["render-check", str(score), "--output", str(output), *common]) == 0
    check = json.loads(capsys.readouterr().out)
    assert check["wav_encoding"] == "float32"
    assert main(["render", str(score), str(output), *common]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["wav_encoding"] == "float32"
    assert check["output"]["estimated_wav_bytes"] == output.stat().st_size
    assert main(["render", str(score), str(tmp_path / "legacy.wav"), "--soundfont", "some.sf2", *common]) == 2
    with pytest.raises(ValueError, match="not spatial"):
        render(session.project, tmp_path / "spatial.wav", encoding="pcm24", spatial_format="5.1")
    assert not (tmp_path / "spatial.wav").exists()
    max_frames = (0xFFFFFFFF - 50) // 8
    assert file_size("float32", max_frames) <= 0xFFFFFFFF + 8
    with pytest.raises(ValueError, match="RIFF WAV"):
        file_size("float32", max_frames + 1)


def test_only_complete_and_finite_float_files_notify(tmp_path):
    service = Service()
    session, _ = session_with_clip(wav(tmp_path / "tone.wav", [50] * 100))
    result = render(session.project, tmp_path / "ready.wav", encoding="float32")
    kwargs = {"frames": result.frames, "sample_rate": result.sample_rate, "channels": 2,
              "kind": "audio-render", "wav_encoding": result.wav_encoding}
    assert vibeflow.publish_audio(service, result.path, **kwargs)
    data = result.path.read_bytes()
    for invalid in (data[:-2], data[:58] + struct.pack("<f", float("nan")) + data[62:], data + b"\0"):
        result.path.write_bytes(invalid)
        assert not vibeflow.publish_audio(service, result.path, **kwargs)
    assert len(service.files) == 1


def test_desktop_hires_export_does_not_replace_audition(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["hires"])
    session, _ = session_with_clip(wav(tmp_path / "tone.wav", [40] * 8000))
    saved = save_project(session.project, tmp_path / "native.tunemoves.json")
    export = tmp_path / "native-24.wav"
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(export), ""))

    def native_loop(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        audition = object()
        window.last_render = audition
        try:
            action, = [a for a in window.findChildren(QAction) if "Export high-resolution WAV" in a.text()]
            action.trigger()
            deadline = time.monotonic() + 10
            while window.job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            with wave.open(str(export), "rb") as reader:
                assert reader.getsampwidth() == 3
            receipt, = tmp_path.glob("native-24.wav.*.render.json")
            assert json.loads(receipt.read_bytes())["resampling"]["mode"] == "bandlimited"
            assert window.last_render is audition and not window.controller.dirty
        finally:
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", native_loop)
    assert desktop([str(saved)]) == 0
