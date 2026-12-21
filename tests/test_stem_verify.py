"""Verify real exported section stems and bounded read-only error paths."""
import hashlib
import json
import struct
import time

import pytest

from test_insert_bars import pcm_score
from test_mix_stems import no_live_tray  # noqa: F401
from test_section_copy import mark
from tunemoves.cli import main as cli
from tunemoves.core import save_project
from tunemoves.core.sections import sections
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render.stem_verify import verify_mix_stems
from tunemoves.render.stems import export_mix_stems


def handoff(tmp_path, *, rack=True, section=True, label="handoff"):
    s, _ = pcm_score(tmp_path, 1920)
    if rack:
        s.apply({"type": "set_master_inserts", "inserts": [{"kind": "gain", "db": -8}]}, s.revision)
    mark(s, start=1920, end=1930)
    p = s.project
    result = export_mix_stems(p, tmp_path / label, sample_rate=8000, tail_seconds=0,
                              section_id=sections(p)[0].id if section else None)
    return p, result


def capture(result):
    return {path.name: path.read_bytes() for path in result.directory.iterdir()}


@pytest.mark.parametrize("rack,section", [(False, False), (True, True)])
def test_verified_export_clock_hashes_and_pcm(tmp_path, rack, section):
    p, result = handoff(tmp_path, rack=rack, section=section)
    original = capture(result)
    checked = verify_mix_stems(result.directory)
    assert checked.project_id == p.id and checked.project_revision == p.revision
    assert checked.sample_rate == 8000 and checked.frames == result.frames
    assert checked.start_sample == (16000 if section else 0)
    assert checked.master_delta is rack and checked.stem_count == (2 if rack else 1)
    assert checked.within_one_lsb and checked.clipped_samples == 0
    if section:
        assert checked.section["id"] == sections(p)[0].id
    assert capture(result) == original


@pytest.mark.parametrize("case,error", [
    ("missing", "Missing export file"), ("extra", "Unexpected export folder entry"),
    ("wrong_rate", "clock, format or length"), ("corrupt", "do not match"),
    ("path", "unexpected stem filename"), ("range", "section clock"),
    ("duplicate_field", "Duplicate export manifest"), ("wrong_route", "Unknown mix stem route"),
    ("delta", "master-delta declaration"),
])
def test_malformed_or_incomplete_handoffs_are_refused(tmp_path, case, error):
    _, result = handoff(tmp_path)
    data = json.loads(result.manifest.read_bytes())
    stem = result.directory / data["stems"][0]["file"]
    if case == "missing":
        stem.unlink()
    elif case == "extra":
        (result.directory / "extra.wav").touch()
    elif case in ("wrong_rate", "corrupt"):
        changed = bytearray(stem.read_bytes())
        if case == "wrong_rate":
            struct.pack_into("<I", changed, 24, 44100)
        else:
            changed[-1] ^= 1
        stem.write_bytes(changed)
    elif case == "duplicate_field":
        result.manifest.write_text('{"kind": 1, "kind": 2}', encoding="utf8")
    else:
        if case == "path":
            data["stems"][0]["file"] = "../master.wav"
        elif case == "range":
            data["section"]["end_sample"] += 1
        elif case == "wrong_route":
            data["stems"][0]["kind"] = "unknown"
        else:
            del data["master_delta"]
        result.manifest.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match=error):
        verify_mix_stems(result.directory)


def test_reconstruction_reports_independent_failures_of_consistent_files(tmp_path, capsys):
    _, result = handoff(tmp_path)
    data = json.loads(result.manifest.read_bytes())
    # A different, valid PCM16 reference paired with these stems is internally
    # hashed correctly, yet is not the mix at the advertised original balance.
    ref = result.path.read_bytes()
    alternate = ref[:44] + bytes(len(ref) - 44)
    result.path.write_bytes(alternate)
    data["master"]["sha256"] = hashlib.sha256(alternate).hexdigest()
    result.manifest.write_text(json.dumps(data), encoding="utf8")
    report = verify_mix_stems(result.directory)
    assert report.to_dict()["integrity_verified"] is True
    assert not report.within_one_lsb and report.max_pcm_error_lsb > 100
    assert cli(["verify-stems", str(result.directory)]) == 2
    assert json.loads(capsys.readouterr().out)["within_one_lsb"] is False


def test_cli_and_cooperative_cancellation(tmp_path, capsys):
    _, result = handoff(tmp_path)
    before = capture(result)
    assert cli(["verify-stems", str(result.directory)]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["within_one_lsb"] and reply["master_delta"] and reply["integrity_verified"]
    with pytest.raises(ProcessCancelled):
        verify_mix_stems(result.directory, cancelled=lambda: True)
    assert capture(result) == before


def test_native_audio_menu_verifies_in_background_without_edit(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p, result = handoff(tmp_path)
    original = save_project(p, tmp_path / "original.json")
    before = capture(result)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(result.directory))

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            action = actions["Verify mix stem folder..."]
            action.trigger()
            assert not action.isEnabled()
            assert window.job_kind == "verify-stems"
            end = time.monotonic() + 6
            while window.job is not None and time.monotonic() < end:
                QTest.qWait(30)
            assert window.job is None and action.isEnabled()
            status = window.statusBar().currentMessage()
            assert "Verified file integrity" in status and "master rack delta" in status
            assert window.controller.project.to_dict() == p.to_dict()
            assert capture(result) == before
        finally:
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0


def test_manifest_and_member_symlinks_are_not_followed(tmp_path):
    _, result = handoff(tmp_path)
    data = json.loads(result.manifest.read_bytes())
    stem = result.directory / data["stems"][0]["file"]
    new_path = result.directory.parent / stem.name
    stem.rename(new_path)
    try:
        stem.symlink_to(new_path)
    except OSError:
        pytest.skip("This Windows account may not create symlinks")
    with pytest.raises(ValueError, match="Not an ordinary export file"):
        verify_mix_stems(result.directory)


def test_non_finite_float_wav_is_rejected_even_with_a_consistent_manifest(tmp_path):
    _, result = handoff(tmp_path)
    data = json.loads(result.manifest.read_bytes())
    stem = result.directory / data["stems"][0]["file"]
    bits = bytearray(stem.read_bytes())
    struct.pack_into("<f", bits, 58, float("nan"))
    stem.write_bytes(bits)
    data["stems"][0]["sha256"] = hashlib.sha256(bits).hexdigest()
    result.manifest.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="Non-finite PCM"):
        verify_mix_stems(result.directory)
