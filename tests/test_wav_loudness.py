"""WAV delivery evidence, actual FFmpeg input measurements, and native entry point."""
import json
import math
import shutil
import time

import pytest

from test_arrangement import wav
from tunemoves.cli import main
from tunemoves.core import new_project, save_project
from tunemoves.platform.process import ProcessCancelled, ProcessResult
from tunemoves.render import loudness
from tunemoves.render.loudness import LoudnessReport, analyze_loudness, compare_levels


def fake_report(path):
    return LoudnessReport(str(path), "e" * 64, 48000, 2, 96000, "pcm16",
                          -20.1, -1.2, 0.0, -30.1, -2.0, 0, "test-version")


def test_parser_rejects_partial_or_nonfinite_and_gain_does_not_change_wav(tmp_path):
    report = fake_report(tmp_path / "mix.wav")
    comparison = compare_levels(report, target_lufs=-14, ceiling_dbtp=-1)
    assert comparison["estimated_gain_to_target_db"] == 6.1
    assert comparison["estimated_true_peak_after_gain_dbtp"] == 4.9
    assert comparison["gain_would_exceed_ceiling"]
    valid = dict(input_i="-inf", input_tp="-inf", input_lra="0", input_thresh="-70")
    assert loudness._parse_meter(json.dumps(valid)) == [None, None, 0.0, -70.0]
    for bad in ("", json.dumps(valid | {"input_tp": "nan"}), json.dumps({"input_i": "-10"})):
        with pytest.raises(ValueError, match="measurement|loudness"):
            loudness._parse_meter(bad)
    with pytest.raises(ValueError, match="Target LUFS"):
        compare_levels(report, target_lufs=float("inf"))


def test_source_binding_and_cancel_stop_before_or_after_measurement(tmp_path, monkeypatch):
    source = wav(tmp_path / "clip.wav", [50] * 8000)
    executable = tmp_path / "ffmpeg.exe"
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(loudness.shutil, "which", lambda _path: str(executable))
    calls = []

    def process(args, **kwargs):
        calls.append(args)
        assert kwargs["cwd"] == executable.parent
        if args[-1] == "-version":
            return ProcessResult(0, "ffmpeg version fixture-1", 0)
        assert args[-3:] == ["-f", "null", "-"]
        data = source.read_bytes()
        source.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        return ProcessResult(0, '{"input_i":"-20","input_tp":"-1","input_lra":"1","input_thresh":"-30"}', 0)

    monkeypatch.setattr(loudness, "run_process", process)
    with pytest.raises(ProcessCancelled):
        analyze_loudness(source, cancelled=lambda: True)
    with pytest.raises(ValueError, match="render receipt"):
        analyze_loudness(source, expected_sha256="0" * 64)
    assert not calls
    with pytest.raises(ValueError, match="changed during"):
        analyze_loudness(source)
    assert len(calls) == 2


def test_actual_ffmpeg_measures_tone_intersample_peak_and_silence(tmp_path, capsys):
    if not shutil.which("ffmpeg"):
        pytest.skip("Local FFmpeg needed for loudness qualification")
    rate = 48000
    tone = [round(3276.8 * math.sin(2 * math.pi * 1000 * i / rate)) for i in range(rate * 2)]
    def stereo(values):
        return [sample for value in values for sample in (value, value)]

    wav_file = wav(tmp_path / "reference tone.wav", stereo(tone), rate=rate, channels=2)
    before = wav_file.read_bytes()
    report = analyze_loudness(wav_file)
    assert report.integrated_lufs == pytest.approx(-20, abs=.15)
    assert report.sample_peak_dbfs == pytest.approx(-20, abs=.01)
    assert report.true_peak_dbtp == pytest.approx(-20, abs=.12)
    assert report.samples_at_or_beyond_rail == 0 and report.frames == 96000
    assert wav_file.read_bytes() == before
    out = tmp_path / "report.json"
    args = ["check-loudness", str(wav_file), "--target-lufs", "-14", "--ceiling-dbtp", "-1", "-o", str(out)]
    assert main(args) == 0
    receipt = json.loads(out.read_bytes())
    assert receipt == json.loads(capsys.readouterr().out)
    assert receipt["comparison"]["gain_would_exceed_ceiling"] is False
    original_json = out.read_bytes()
    assert main(args) == 2 and out.read_bytes() == original_json
    high = wav(tmp_path / "intersample.wav", stereo([28100, 28100, -28100, -28100] * (rate // 2)),
               rate=rate, channels=2)
    measured = analyze_loudness(high)
    assert measured.sample_peak_dbfs < 0 < measured.true_peak_dbtp
    blank = wav(tmp_path / "silent.wav", stereo([0] * rate), rate=rate, channels=2)
    quiet = analyze_loudness(blank)
    assert quiet.integrated_lufs is None and quiet.true_peak_dbtp is None and quiet.sample_peak_dbfs is None


def test_windows_loudness_menu_displays_report_without_project_audio_changes(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main as desktop
    from tunemoves.desktop.loudness import LoudnessDialog

    app = QApplication.instance() or QApplication([])
    source = wav(tmp_path / "check.wav", [200] * 8000)
    before = source.read_bytes()
    output = tmp_path / "review.json"
    score = save_project(new_project("Delivery review"), tmp_path / "project.json")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))
    monkeypatch.setattr(loudness, "analyze_loudness", lambda path, **kwargs: fake_report(path))
    shown = []

    def review(dialog):
        dialog.use_target.setChecked(True)
        dialog.use_ceiling.setChecked(True)
        assert "Estimated true peak: -1.20 dBTP" in dialog.summary.toPlainText()
        assert "would exceed" in dialog.summary.toPlainText()
        dialog.save_report()
        shown.append(True)
        dialog.reject()

    def run(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Check WAV loudness" in a.text().replace("&", "")]
            action.trigger()
            deadline = time.monotonic() + 8
            while not shown:
                assert time.monotonic() < deadline
                QTest.qWait(15)
            assert not window.controller.dirty
            assert json.loads(output.read_bytes())["comparison"]["gain_would_exceed_ceiling"]
            assert source.read_bytes() == before
        finally:
            window.controller.open(score)
            window.close()
        return 0

    monkeypatch.setattr(LoudnessDialog, "exec", review)
    monkeypatch.setattr(QApplication, "exec", run)
    assert desktop([str(score)]) == 0
