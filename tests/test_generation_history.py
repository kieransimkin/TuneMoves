"""Fault-inject process loss and run the native recovered-take workflow."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from test_generated_take import take as take_fixture
from tunemoves.cli import main
from tunemoves.integrations.generation_history import JobHistory
from tunemoves.platform.process import ProcessCancelled, ProcessTimeout

take = take_fixture

CHILD = """
import json, os, shutil, sys
from pathlib import Path
from tunemoves.integrations.generation_history import JobHistory
db, out, marker, source, scenario = sys.argv[1:]
source, out, marker = map(Path, (source, out, marker))
with JobHistory(db).record(out, backend='ace-step-1.5', model='acestep-v15-turbo') as job:
    marker.write_text(job, encoding='ascii')
    sys.stdin.read(1)
    if scenario != 'empty':
        out.mkdir()
        shutil.copyfile(source / 'take.wav', out / 'take.wav')
        if scenario != 'partial':
            receipt = json.loads((source / 'take.json').read_text(encoding='utf-8'))
            receipt['job_id'] = job if scenario != 'foreign' else 'f' * 32
            (out / 'take.json').write_text(json.dumps(receipt), encoding='utf-8')
    os._exit(24)
"""


@pytest.mark.parametrize(("scenario", "expected"), [
    ("empty", "interrupted"), ("partial", "interrupted"), ("foreign", "interrupted"),
    ("committed", "complete"),
])
def test_real_process_loss_never_claims_unrelated_or_uncommitted_take(tmp_path, take, scenario, expected):
    db, output, marker = [tmp_path / name for name in ("jobs.sqlite3", "take", "ready")]
    receipt, source, _ = take
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    with subprocess.Popen([sys.executable, "-c", CHILD, str(db), str(output), str(marker),
                           str(receipt.parent), scenario], stdin=subprocess.PIPE, env=env) as child:
        try:
            end = time.monotonic() + 8
            while not marker.exists() or marker.stat().st_size != 32:
                assert child.poll() is None and time.monotonic() < end
                time.sleep(0.025)
            history = JobHistory(db)
            row, = history.recent()
            assert row["state"] == "running"
            with pytest.raises(RuntimeError, match="already owns"):
                with history.record(output, backend="other", model="other"):
                    pytest.fail("a second process acquired this output")
            child.communicate(b"x", timeout=8)
            assert child.returncode == 24
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    assert history.recent(recover=False)[0]["state"] == "running"
    row, = history.recent()
    assert row["state"] == expected
    if expected == "complete":
        assert history.verified_receipt(row) == output / "take.json"
        assert (output / "take.wav").read_bytes() == source.read_bytes()
        (output / "take.wav").write_bytes(b"corrupt")
        with pytest.raises((OSError, ValueError)):
            history.verified_receipt(row)
    elif scenario == "partial":
        assert (output / "take.wav").exists() and not (output / "take.json").exists()
        with pytest.raises(FileExistsError):
            with history.record(output, backend="other", model="other"):
                pytest.fail("partial output was overwritten")
    elif scenario == "empty":
        assert not output.exists()


def test_exit_classification_cli_and_no_private_worker_output(tmp_path, monkeypatch, capsys):
    db = tmp_path / "jobs.sqlite3"
    monkeypatch.setenv("TUNEMOVES_JOB_DB", str(db))
    history = JobHistory(db)
    for cause, wanted in [(ProcessCancelled("PRIVATE_TEXT"), "cancelled"),
                          (ProcessTimeout(1, "PRIVATE_TEXT"), "failed"),
                          (RuntimeError("CUDA OOM: PRIVATE_TEXT"), "failed")]:
        output = tmp_path / f"take-{type(cause).__name__}"
        with pytest.raises(type(cause)):
            with history.record(output, backend="ace-step-1.5", model="acestep-v15-turbo"):
                raise cause
        assert next(job for job in history.recent() if job["output"] == str(output))["state"] == wanted
        assert not output.exists()
    assert main(["generation-history", "--limit", "3"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 3 and "PRIVATE_TEXT" not in db.read_bytes().decode("utf-8", "ignore")
    assert all(row["finished"] for row in rows)
    assert history.recent(limit=1, offset=1) == rows[1:2]


def test_desktop_history_verifies_and_places_take(take, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow

    from tunemoves.core import new_project, save_project
    from tunemoves.core.arrangement import track_clips
    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.desktop.generation_history import GenerationHistoryDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    db, out = tmp_path / "history.sqlite3", tmp_path / "published"
    monkeypatch.setenv("TUNEMOVES_JOB_DB", str(db))
    _, original, payload = take
    payload["audio"]["sha256"] = sha256(original.read_bytes()).hexdigest()
    with JobHistory(db).record(out, backend=payload["backend"], model=payload["model"]) as job:
        out.mkdir()
        shutil.copyfile(original, out / "take.wav")
        (out / "take.json").write_text(json.dumps({**payload, "job_id": job}), encoding="utf-8")

    application = QApplication.instance() or QApplication(["generation-history-test"])
    project_path = save_project(new_project("Recovered take"), tmp_path / "piece.tunemoves.json")
    before = project_path.read_bytes()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("480", True))

    def wait_for(condition):
        end = time.monotonic() + 5
        while not condition():
            assert time.monotonic() < end
            QTest.qWait(20)

    def run_dialog(dialog):
        wait_for(lambda: dialog.table.rowCount() == 1)
        dialog.table.selectRow(0)
        assert dialog.import_button.isEnabled()
        dialog.import_button.click()
        wait_for(lambda: dialog.receipt is not None)
        return 1

    def run_window(_):
        window, = [w for w in application.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Generation &history" in a.text()]
            action.trigger()
            clip, = track_clips(window.controller.project.tracks[0])
            assert clip.start_tick == 480
            assert clip.generated_take["effective_seed"] == 19
            assert project_path.read_bytes() == before
        finally:
            window.controller.open(project_path)
            window.close()
        return 0

    monkeypatch.setattr(GenerationHistoryDialog, "exec", run_dialog)
    monkeypatch.setattr(QApplication, "exec", run_window)
    assert desktop_main([str(project_path)]) == 0
