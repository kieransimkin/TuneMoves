# Recovery with a real abrupt child exit and the desktop controller.
import json
import subprocess
import sys
import time
from uuid import uuid4

import pytest

from tunemoves.cli import main as cli
from tunemoves.core import load_project, new_project, save_project
from tunemoves.core.commands import ProjectSession
from tunemoves.core.recovery import RecoveryStore
from tunemoves.desktop.controller import ProjectController


def test_abrupt_process_exit_leaves_the_last_checkpoint(tmp_path):
    store = RecoveryStore(tmp_path / "recovery")
    sid = uuid4().hex
    source = save_project(new_project("Original"), tmp_path / "original.tunemoves.json")
    before = source.read_bytes()
    worker = '''
from pathlib import Path
import os, sys
from tunemoves.core import load_project
from tunemoves.core.commands import ProjectSession
from tunemoves.core.recovery import RecoveryStore
root, session, original = sys.argv[1:]
score = ProjectSession(load_project(original))
edited = score.apply({"type":"add_track","name":"Unsaved melody"}, expected_revision=0)
store = RecoveryStore(Path(root))
store.checkpoint(session, edited, original)
os._exit(57)
'''
    result = subprocess.run([sys.executable, "-c", worker, str(store.root), sid, str(source)],
                            capture_output=True, check=False, timeout=30)
    assert result.returncode == 57, result.stderr.decode(errors="replace")
    rows, invalid = store.list()
    assert len(rows) == 1 and invalid == 0 and rows[0].revision == 1
    recovered_path = store.save_copy(sid, tmp_path / "recovered.tunemoves.json")
    assert load_project(recovered_path).tracks[0].name == "Unsaved melody"
    assert source.read_bytes() == before
    assert store.availability() == 1
    with pytest.raises(ValueError, match="different file"):
        store.save_copy(sid, source)


def test_corrupt_or_wrong_checkpoint_never_applies_or_gets_silently_removed(tmp_path):
    store = RecoveryStore(tmp_path / "recovery")
    sid = uuid4().hex
    project = new_project("Fixture")
    known = store.checkpoint(sid, project)
    newer = ProjectSession(project).apply({"type": "add_track", "name": "Later"}, expected_revision=0)
    store.checkpoint(sid, newer)
    with pytest.raises(ValueError, match="changed"):
        store.discard(sid, expected_sha=known.sha256)
    with pytest.raises(ValueError, match="newer"):
        store.checkpoint(sid, project)
    path = store.root / (sid + ".tm-recovery")
    original = path.read_bytes()
    path.write_bytes(original[:-3] + b"xxx")
    with pytest.raises(ValueError, match="changed"):
        store.load(sid)
    assert path.exists()
    path.write_bytes(original[:100])
    assert store.list() == ([], 1)


def test_private_budget_does_not_expire_or_overwrite_prior_recovery(tmp_path, monkeypatch):
    from tunemoves.core import recovery

    monkeypatch.setattr(recovery, "MAX_CHECKPOINTS", 1)
    store = RecoveryStore(tmp_path / "data")
    first, second = uuid4().hex, uuid4().hex
    record = store.checkpoint(first, new_project("First"))
    with pytest.raises(ValueError, match="storage is full"):
        store.checkpoint(second, new_project("Second"))
    assert store.list()[0] == [record]
    assert store.discard(first, expected_sha=record.sha256)
    assert store.checkpoint(second, new_project("Second")).session_id == second


def test_recovered_controller_requires_a_new_filename_even_if_untitled(tmp_path):
    source = save_project(new_project("Keep the original"), tmp_path / "original.tunemoves.json")
    before = source.read_bytes()
    controller = ProjectController(new_project("Current"))
    controller.restore_recovery(new_project("Recovered"), str(source))
    assert controller.path is None and controller.dirty
    with pytest.raises(ValueError, match="different file"):
        controller.save(source)
    controller.restore_recovery(new_project("Untitled recovery"), None)
    with pytest.raises(FileExistsError):
        controller.save(source)
    controller.save(tmp_path / "saved-recovery.tunemoves.json")
    assert not controller.dirty and source.read_bytes() == before


def test_cli_only_saves_recovery_to_a_new_project(tmp_path, monkeypatch, capsys):
    store = RecoveryStore(tmp_path / "recovery")
    monkeypatch.setenv("TUNEMOVES_RECOVERY_DIR", str(store.root))
    sid = uuid4().hex
    project = new_project("Checkpoint name")
    store.checkpoint(sid, project)
    assert cli(["recovery-list"]) == 0
    row, = json.loads(capsys.readouterr().out)["checkpoints"]
    assert row["session_id"] == sid
    out = tmp_path / "recovered.tunemoves.json"
    cmd = ["recovery-restore", sid, "--output", str(out)]
    assert cli(cmd) == 0
    assert load_project(out).id == project.id
    assert cli(cmd) == 2


def test_windows_autosave_and_reopen_without_touching_the_original(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.recovery import RecoveryDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["recovery"])
    store = RecoveryStore(tmp_path / "recovery")
    monkeypatch.setenv("TUNEMOVES_RECOVERY_DIR", str(store.root))
    path = save_project(new_project("Original score"), tmp_path / "transport.tunemoves.json")
    orig = path.read_bytes()
    errors = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Discard)

    def choose():
        picker, = [w for w in app.topLevelWidgets() if isinstance(w, RecoveryDialog) and w.isVisible()]
        try:
            assert len(picker.rows) == 1
            picker.pick()
        except Exception as error:
            errors.append(error)
            picker.reject()

    def drive(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait(predicate):
            deadline = time.monotonic() + 10
            while not predicate():
                assert time.monotonic() < deadline
                QTest.qWait(30)

        try:
            edited = window.edit({"type": "add_track", "name": "Recovered track"})
            assert edited
            wait(lambda: store.availability() == 1)
            saved = tmp_path / "explicit.tunemoves.json"
            assert window.write_project(saved)
            wait(lambda: store.availability() == 0)
            assert path.read_bytes() == orig

            previous = ProjectSession(load_project(path)).apply(
                {"type": "add_track", "name": "Crashed take"}, expected_revision=0,
            )
            store.checkpoint(uuid4().hex, previous, path)
            action, = [a for a in window.findChildren(QAction)
                       if "Recover unsaved project" in a.text().replace("&", "")]
            QTimer.singleShot(5, choose)
            action.trigger()
            if errors:
                raise errors[0]
            assert window.controller.dirty and window.controller.path is None
            assert window.controller.project.tracks[0].name == "Crashed take"
            assert path.read_bytes() == orig
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", drive)
    assert main([str(path)]) == 0
