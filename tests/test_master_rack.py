"""Master insert ordering, PCM ceiling, stem delta, and desktop entry point."""
from contextlib import contextmanager
import json
import struct

import pytest

from test_arrangement import session_with_clip, wav
from test_mixer_inserts import pcm
from test_mix_stems import float_samples
from tunemoves.core import load_project, save_project
from tunemoves.core.inserts import master_inserts
from tunemoves.core.sections import sections
from tunemoves.render import render_project
from tunemoves.render.preflight import inspect_render
from tunemoves.render.stems import export_mix_stems


def preset():
    return [{"kind": "limiter", "ceiling_db": -6, "release_ms": 150}]


def test_master_rack_follows_input_trim_and_keeps_section_envelope(tmp_path):
    original_wav = wav(tmp_path / "input.wav", [14500] * 3990 + [2000] * 4010)
    session, _ = session_with_clip(original_wav)
    before = original_wav.read_bytes()
    p = session.apply({"type": "set_master_inserts", "inserts": preset()}, session.revision)
    assert [item.to_dict() for item in master_inserts(load_project(save_project(p, tmp_path / "project.json")))] == [
        {**preset()[0], "enabled": True}]
    p = session.apply({"type": "set_section", "name": "Release", "start_tick": 480, "end_tick": 960}, session.revision)
    common = dict(master_gain_db=12, sample_rate=8000, tail_seconds=0, cache_dir=tmp_path / "cache")
    total = render_project(p, tmp_path / "full.wav", **common)
    section = sections(p)[0]
    part = render_project(p, tmp_path / "section.wav", section_id=section.id, **common)
    assert pcm(part.path) == pcm(total.path, 4000, 4000)
    contents = pcm(total.path)
    assert max(value for (value,) in struct.iter_unpack("<h", contents)) == round(32768 * 10 ** (-6 / 20))
    assert total.clipped_samples == 0
    assert total.stereo_routing["dynamics"]["master"][0]["max_gain_reduction_db"] > 10
    assert "master input trim" in total.stereo_routing["master_insert_order"]
    assert original_wav.read_bytes() == before


def test_master_delta_stem_reconstructs_the_original_balance(tmp_path, monkeypatch):
    from tunemoves.integrations import vibeflow

    @contextmanager
    def no_tray(*, desktop):
        yield None

    monkeypatch.setattr(vibeflow, "producer", no_tray)
    session, _ = session_with_clip(wav(tmp_path / "source.wav", [14000] * 4300 + [-999] * 3700))
    p = session.apply({"type": "set_master_inserts", "inserts": preset()}, session.revision)
    p = session.apply({"type": "set_section", "name": "Cut", "start_tick": 480, "end_tick": 960}, session.revision)
    common = dict(master_gain_db=12, tail_seconds=0, sample_rate=8000, cache_dir=tmp_path / "cache",
                  section_id=sections(p)[0].id)
    result = export_mix_stems(p, tmp_path / "stems", **common)
    reference = render_project(p, tmp_path / "standalone.wav", **common)
    assert result.path.read_bytes() == reference.path.read_bytes()
    manifest = json.loads(result.manifest.read_bytes())
    direct, delta = manifest["stems"]
    assert (direct["kind"], delta["kind"]) == ("track", "master_delta")
    assert "Do not reuse" in manifest["master_delta"]
    pre, change = [float_samples(result, member) for member in (direct, delta)]
    assert min(change) < 0
    actual = [value for (value,) in struct.iter_unpack("<h", pcm(result.path))]
    assert max(abs(value - (a + b) * 32768) for value, a, b in zip(actual, pre, change, strict=True)) <= .501


def test_preflight_and_bypass_preserve_existing_output(tmp_path):
    session, _ = session_with_clip(wav(tmp_path / "source.wav", [500] * 8000))
    common = dict(sample_rate=8000, tail_seconds=0, cache_dir=tmp_path / "cache")
    reference = render_project(session.project, tmp_path / "baseline.wav", **common)
    p = session.apply({"type": "set_master_inserts", "inserts": [preset()[0] | {"enabled": False}]}, session.revision)
    bypass = render_project(p, tmp_path / "bypass.wav", **common)
    assert bypass.path.read_bytes() == reference.path.read_bytes()
    p = session.apply({"type": "set_master_inserts", "inserts": [{"kind": "lowpass", "hz": 5000}]},
                      session.revision)
    assert "master-insert-rate" in {item.code for item in inspect_render(p, sample_rate=8000).findings}
    sentinel = tmp_path / "prior.wav"
    sentinel.write_bytes(b"prior content")
    with pytest.raises(ValueError, match="master inserts require ordinary stereo"):
        render_project(p, sentinel, sample_rate=48000, spatial_format="5.1", overwrite=True)
    assert sentinel.read_bytes() == b"prior content"
    reverted = session.undo(session.revision)
    assert not master_inserts(reverted)[0].enabled
    with pytest.raises(ValueError, match="eight seconds"):
        session.apply({"type": "set_master_inserts", "inserts": [
            {"kind": "delay", "ms": 2000, "feedback": .2, "wet": 1}] * 5}, session.revision)


def test_windows_master_rack_applies_as_one_edit(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.inserts import InsertDialog

    app = QApplication.instance() or QApplication([])
    session, _ = session_with_clip(wav(tmp_path / "source.wav", [500] * 8000))
    path = save_project(session.project, tmp_path / "score.json")
    before = path.read_bytes()

    def review(dialog):
        assert "Stereo master" in dialog.windowTitle()
        dialog.kind.setCurrentIndex(dialog.kind.findData("limiter"))
        dialog.controls["ceiling_db"].setValue(-7)
        dialog.commit.click()
        dialog.finish()
        return dialog.result()

    def run(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Master inserts" in a.text().replace("&", "")]
            action.trigger()
            revised = window.controller.project
            assert revised.revision == session.revision + 1
            assert dict(master_inserts(revised)[0].values)["ceiling_db"] == -7
            assert window.edit({"type": "undo"}) and not master_inserts(window.controller.project)
            assert path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(InsertDialog, "exec", review)
    monkeypatch.setattr(QApplication, "exec", run)
    assert main([str(path)]) == 0
