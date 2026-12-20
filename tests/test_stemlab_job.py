"""Owned StemLab subprocess lifecycle, evidence validation and native launch UX."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

import mido
import pytest

from test_stemlab_midi_review import evidence as evidence_fixture
from tunemoves.cli import main as cli
from tunemoves.core import new_project, save_project
from tunemoves.integrations import stemlab_job
from tunemoves.integrations.stemlab_job import StemlabJob
from tunemoves.platform.process import ProcessResult, ProcessTimeout

evidence = evidence_fixture


def native_fixture(evidence, target, *, no_notes=False, bad_hash=False):
    report, source, midi = evidence
    target.mkdir()
    raw = json.loads(report.read_bytes())
    row = raw["analyses"][1]
    row.update(source_stem="master", source_model="source")
    if bad_hash:
        row["source_sha256"] = "0" * 64
    output_midi = target / midi.name
    shutil.copyfile(midi, output_midi)
    if no_notes:
        row["note_count"] = 0
        empty = mido.MidiFile()
        empty.add_track()
        empty.save(output_midi)
    raw.update(status="completed", models_requested=[row["model"]], analyses=[row],
               source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    output_report = target / "report.json"
    output_report.write_text(json.dumps(raw), encoding="utf-8")
    files = [{"path": p.name, "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
             for p in (output_report, output_midi)]
    (target / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


@pytest.fixture
def job(evidence, tmp_path, monkeypatch):
    report, audio, midi = evidence
    monkeypatch.setattr(stemlab_job, "stemlab_argv", lambda **_: [sys.executable, "-m", "stemlab"])
    return StemlabJob(audio, tmp_path / "new-job", model="piano_transcription")


def test_cli_uses_native_arguments_and_verifies_receipt(job, evidence, monkeypatch, capsys):
    def run(argv, *, cwd, env, timeout_seconds, cancelled):
        assert cwd == job.job_dir and timeout_seconds == 900 and cancelled is None
        assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
        assert "PYTHONPATH" not in env
        assert "--allow-model-downloads" not in argv
        assert argv[-4:] == ["--timeout", "895", "--no-plots", "--strict"]
        assert argv[argv.index("midi") + 1] == str(job.source)
        assert argv[argv.index("--target") + 1] == "master"
        native_fixture(evidence, Path(argv[argv.index("--output") + 1]))
        return ProcessResult(0, "fixture", 0.125)

    monkeypatch.setattr(stemlab_job, "run_process", run)
    argv = ["stemlab-transcribe", str(job.source), str(job.job_dir), "--model", job.model]
    assert cli(argv) == 0
    result = json.loads(capsys.readouterr().out)
    record = json.loads(Path(result["receipt"]).read_bytes())
    assert record["notes"] == 1 and record["status"] == "completed"
    assert Path(result["report"]).is_file()
    assert cli(argv) == 2
    assert json.loads(Path(result["receipt"]).read_bytes()) == record


@pytest.mark.parametrize("case, status", [("wrong-hash", "failed"), ("timeout", "timed_out"),
                                           ("silence", "no_notes"), ("source-changed", "failed"),
                                           ("nonzero", "failed")])
def test_failed_silent_and_stale_jobs_do_not_return_notes(job, evidence, monkeypatch, case, status):
    def run(*args, **kwargs):
        if case == "timeout":
            raise ProcessTimeout(900, "fixture blocked")
        if case == "nonzero":
            return ProcessResult(2, "worker not installed", 0)
        native_fixture(evidence, job.job_dir / "midi", no_notes=case == "silence",
                       bad_hash=case == "wrong-hash")
        if case == "source-changed":
            job.source.write_bytes(job.source.read_bytes() + b"different")
        return ProcessResult(0, "", 0)

    monkeypatch.setattr(stemlab_job, "run_process", run)
    if status == "no_notes":
        assert not job.run().notes
    else:
        with pytest.raises(RuntimeError, match="Saved local diagnostics"):
            job.run()
    assert json.loads((job.job_dir / "transcription-job.json").read_bytes())["status"] == status


def test_actual_child_is_cancelled_and_partial_receipt_kept(job, tmp_path, monkeypatch):
    marker = tmp_path / "started"
    finished = tmp_path / "should-not-finish"
    worker = tmp_path / "fixture.py"
    worker.write_text(
        f"from pathlib import Path\nimport time\nPath({str(marker)!r}).touch()\n"
        f"time.sleep(15)\nPath({str(finished)!r}).touch()\n", encoding="utf-8",
    )
    monkeypatch.setattr(stemlab_job, "stemlab_argv", lambda **_: [sys.executable, str(worker)])
    with pytest.raises(RuntimeError, match="cancelled"):
        job.run(cancelled=marker.exists)
    assert marker.exists() and not finished.exists()
    record = json.loads((job.job_dir / "transcription-job.json").read_bytes())
    assert record["status"] == "cancelled"


def test_desktop_native_worker_then_review_is_explicit(job, evidence, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.stemlab_job import StemlabJobDialog
    from tunemoves.desktop.stemlab_review import StemlabReviewDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["transcription-launch-test"])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(job.source), ""))
    project_path = save_project(new_project("Open score"), tmp_path / "original.tunemoves.json")
    before = project_path.read_bytes()
    errors = []

    def run_worker(argv, *, cwd, **kwargs):
        native_fixture(evidence, cwd / "midi")
        return ProcessResult(0, "", 0)

    monkeypatch.setattr(stemlab_job, "run_process", run_worker)
    # Let an actual native review dialog run its setup and analysis verification;
    # dismiss it without approval to prove the project remains unchanged.
    real_exec = StemlabReviewDialog.exec

    def review_it(dialog):
        def interact():
            try:
                assert dialog.source == job.source
                assert not dialog.insert.isEnabled()
                dialog.verify.click()
                deadline = time.monotonic() + 5
                while not dialog.insert.isEnabled():
                    assert time.monotonic() < deadline, dialog.summary.text()
                    QTest.qWait(25)
            except Exception as error:
                errors.append(error)
            finally:
                dialog.reject()

        QTimer.singleShot(5, interact)
        return real_exec(dialog)

    monkeypatch.setattr(StemlabReviewDialog, "exec", review_it)

    def setup():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, StemlabJobDialog) and w.isVisible()]
        dialog.source_button.click()
        dialog.model.setCurrentIndex(dialog.model.findData(job.model))
        dialog.launch()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            actions = window.findChildren(QAction)
            action, = [a for a in actions if "Transcribe audio with StemLab" in a.text()]
            QTimer.singleShot(5, setup)
            action.trigger()
            deadline = time.monotonic() + 8
            while window.last_stemlab is None:
                assert time.monotonic() < deadline, window.statusBar().currentMessage()
                QTest.qWait(25)
            assert not errors, errors
            assert window.last_stemlab.notes == 1
            assert window.controller.project.revision == 0
            assert project_path.read_bytes() == before
        finally:
            window.controller.open(project_path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(project_path)]) == 0


def test_optional_installed_stemlab_cli_transcribes_and_returns_reviewable_midi(tmp_path, capsys):
    launcher = os.environ.get("TUNEMOVES_TEST_STEMLAB_LAUNCHER")
    fixture = os.environ.get("TUNEMOVES_TEST_STEMLAB")
    if os.name != "nt" or not launcher or not fixture:
        pytest.skip("Set the Windows StemLab launcher and synthetic evidence fixture.")
    source = Path(fixture) / "synthetic-notes.wav"
    job = tmp_path / "installed worker"
    assert cli(["stemlab-transcribe", str(source), str(job), "--launcher", launcher,
                "--timeout", "240"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["notes"] == 6
    checked = stemlab_job.review(Path(result["report"]), source, 0, expected_report=result["report_sha256"])
    assert [note.pitch for track in checked.performance.tracks for note in track.notes()] == [
        60, 64, 67, 60, 64, 67,
    ]
    assert json.loads((job / "transcription-job.json").read_bytes())["status"] == "completed"
