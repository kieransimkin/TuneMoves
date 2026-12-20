"""Import, decode, mix and hand off high-resolution sources without transcoding."""
import json
import struct
import time

import pytest

from test_arrangement import session_with_clip, wav
from test_high_resolution_wav import float_values, pcm_values
from tunemoves.cli import main
from tunemoves.core import new_project, save_project
from tunemoves.core.arrangement import audio_assets, import_audio_track, inspect_audio, track_clips
from tunemoves.core.bundle import pack_bundle, restore_bundle, verify_bundle
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project
from tunemoves.render.preflight import inspect_render


def chunk(kind, content):
    return struct.pack("<4sI", kind, len(content)) + content + (b"\0" if len(content) % 2 else b"")


def riff(path, chunks):
    body = b"WAVE" + b"".join(chunks)
    path.write_bytes(struct.pack("<4sI", b"RIFF", len(body)) + body)
    return path


def source(path, values, encoding, *, rate=8000, channels=1, extensible=False):
    tag, width = {"pcm24": (1, 3), "float32": (3, 4)}[encoding]
    stride = width * channels
    fmt = struct.pack("<HHIIHH", 0xFFFE if extensible else tag, channels, rate, rate * stride, stride, width * 8)
    if extensible:
        fmt += struct.pack("<HHII12s", 22, width * 8, 4 if channels == 1 else 3, tag,
                           bytes.fromhex("00001000800000aa00389b71"))
    payload = (struct.pack(f"<{len(values)}f", *values) if encoding == "float32"
               else b"".join(value.to_bytes(3, "little", signed=True) for value in values))
    return riff(path, [chunk(b"fmt ", fmt), chunk(b"JUNK", b"odd"), chunk(b"data", payload)])


def render(project, path, encoding, **kwargs):
    return render_project(project, path, encoding=encoding, sample_rate=8000, tail_seconds=0,
                          cache_dir=path.parent / "render-cache", **kwargs)


@pytest.mark.parametrize("extensible", [False, True])
def test_pcm24_signed_bits_survive_cli_import_and_render(tmp_path, extensible, capsys):
    values = [1, -1, 8388607, -8388608, 256]
    audio = source(tmp_path / "full-res.wav", values, "pcm24", extensible=extensible)
    saved = save_project(new_project("WAV import"), tmp_path / "blank.tunemoves.json")
    output = tmp_path / "arrangement.tunemoves.json"
    original = audio.read_bytes()
    assert main(["import-audio", str(saved), str(audio), "--output", str(output)]) == 0
    assert main(["show", str(output)]) == 0
    manifest = json.loads(capsys.readouterr().out.split("\n", 1)[1])
    item, = manifest["audio_assets"]
    assert item["encoding"] == "pcm24" and item["frames"] == 5
    from tunemoves.core import load_project

    project = load_project(output)
    result = render(project, tmp_path / "master24.wav", "pcm24")
    assert pcm_values(result.path) == [sample for value in values for sample in (value, value)]
    assert audio.read_bytes() == original
    assert inspect_render(project, sample_rate=8000, tail_seconds=0).ready


def test_float_headroom_and_sub_lsb_values_survive_portable_bundle(tmp_path):
    values = [1.25, -1.5, 2**-20, -2**-23]
    audio = source(tmp_path / "headroom.wav", values, "float32", channels=2, extensible=True)
    original = audio.read_bytes()
    session, _ = session_with_clip(audio)
    bundle = tmp_path / "mix.zip"
    pack_bundle(session.project, bundle)
    assert verify_bundle(bundle).files == 1
    audio.unlink()
    restored = restore_bundle(bundle, tmp_path / "restored")
    from tunemoves.core import load_project

    project = load_project(restored.project_path)
    asset, = audio_assets(project).values()
    assert asset.encoding == "float32" and asset.verify().read_bytes() == original
    result = render(project, tmp_path / "round-trip.wav", "float32")
    assert float_values(result.path) == values
    assert result.clipped_samples == 0 and result.signal_levels["over_full_scale_samples"] == 2
    limited = render(project, tmp_path / "int.wav", "pcm24")
    assert pcm_values(limited.path) == [8388607, -8388608, 8, -1]


def test_high_resolution_resampling_and_clip_source_trim(tmp_path):
    audio = source(tmp_path / "slope.wav", [-7, -3, 5, 13], "pcm24", rate=16000)
    session, track = session_with_clip(audio)
    clip, = track_clips(session.project.tracks[0])
    project = session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                             "changes": {"source_start": 1, "source_end": 4}}, session.revision)
    result = render(project, tmp_path / "resampled.wav", "pcm24")
    assert pcm_values(result.path) == [-3, -3, 13, 13]


@pytest.mark.parametrize("malformed", ["nan", "inf", "bad-block", "second-data", "truncated", "rf64", "pcm8"])
def test_invalid_wave_fails_closed(tmp_path, malformed):
    if malformed in ("nan", "inf"):
        path = source(tmp_path / "bad.wav", [0.0, float(malformed)], "float32")
    else:
        fmt = struct.pack("<HHIIHH", 1, 1, 8000, 24000, 3, 24)
        data = chunk(b"data", b"\x01\x00\x00")
        body = [chunk(b"fmt ", fmt), data]
        if malformed == "bad-block":
            body[-1] = chunk(b"data", b"\x01\x00")
        if malformed == "pcm8":
            body = [chunk(b"fmt ", struct.pack("<HHIIHH", 1, 1, 8000, 8000, 1, 8)), chunk(b"data", b"\x7f")]
        if malformed == "second-data":
            body.append(data)
        path = riff(tmp_path / "bad.wav", body)
        if malformed == "truncated":
            path.write_bytes(path.read_bytes()[:-2])
        if malformed == "rf64":
            path.write_bytes(b"RF64" + path.read_bytes()[4:])
    with pytest.raises(ValueError, match="Invalid WAV"):
        inspect_audio(path)
    with pytest.raises(ProcessCancelled):
        import_audio_track(path, cancelled=lambda: True)


def test_legacy_records_unchanged_and_worker_format_still_explicit(tmp_path):
    legacy = inspect_audio(wav(tmp_path / "legacy.wav", [55] * 4))
    assert legacy.encoding == "pcm16" and "encoding" not in legacy.to_dict()
    high = source(tmp_path / "other.wav", [1, 2, 3], "pcm24")
    with pytest.raises(ValueError, match="Expected pcm16"):
        inspect_audio(high, expected_encoding="pcm16")


def test_native_audio_import_one_undo_preserves_file(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["native audio"])
    audio = source(tmp_path / "Native fixture.wav", [0.25, -0.25] * 40, "float32", channels=2)
    saved = save_project(new_project("Native import"), tmp_path / "session.tunemoves.json")
    before, media = saved.read_bytes(), audio.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(audio), ""))

    def native_loop(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Import audio WAV" in a.text().replace("&", "")]
            action.trigger()
            deadline = time.monotonic() + 10
            while window.job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            track, = window.controller.project.tracks
            assert track.name == "Native fixture"
            assert next(iter(audio_assets(window.controller.project).values())).encoding == "float32"
            assert window.edit({"type": "undo"})
            assert not window.controller.project.tracks
            assert saved.read_bytes() == before and audio.read_bytes() == media
        finally:
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", native_loop)
    assert desktop([str(saved)]) == 0
