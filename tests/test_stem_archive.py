"""Portable mix stem ZIP, verified staging and real Windows desktop jobs."""
from pathlib import Path
import stat
from threading import Event
import time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from test_stem_verify import capture, handoff
from tunemoves.cli import main as cli
from tunemoves.core import save_project
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import stem_archive
from tunemoves.render.stem_archive import pack_stem_archive, verify_stem_archive


def test_standard_zip_members_and_source_bytes(tmp_path):
    _, result = handoff(tmp_path)
    before = capture(result)
    dest = tmp_path / "review.zip"
    packed = pack_stem_archive(result.directory, dest)
    assert packed.path == dest and packed.size == dest.stat().st_size
    assert packed.verification.section is not None and packed.verification.master_delta
    report = verify_stem_archive(dest)
    assert report.size == packed.size and report.verification.within_one_lsb
    assert report.verification.manifest_sha256 == packed.verification.manifest_sha256
    with ZipFile(dest) as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == sorted(before)
        for name, content in before.items():
            assert archive.read(name) == content
    assert capture(result) == before
    snapshot = dest.read_bytes()
    with pytest.raises(ValueError, match="no existing file"):
        pack_stem_archive(result.directory, dest)
    assert dest.read_bytes() == snapshot
    with pytest.raises(ValueError, match="outside"):
        pack_stem_archive(result.directory, result.directory / "archive.zip")


@pytest.mark.parametrize("fault", ["escape", "duplicate", "abs", "symlink", "compression", "extra", "missing"])
def test_archive_flat_member_constraints(tmp_path, fault):
    _, result = handoff(tmp_path)
    files = capture(result)
    dest = tmp_path / "bad.zip"
    with ZipFile(dest, "w") as archive:
        for name, payload in files.items():
            if fault == "missing" and name == "master.wav":
                continue
            if fault == "compression" and name == "master.wav":
                archive.writestr(name, payload, compress_type=ZIP_DEFLATED)
            elif fault == "symlink" and name == "master.wav":
                link = ZipInfo(name)
                link.create_system = 3
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(link, b"../outside.wav")
            else:
                archive.writestr(name, payload)
        if fault in ("escape", "abs", "extra"):
            name = {"escape": "../master.wav", "abs": "C:/master.wav", "extra": "003-track-extra.wav"}[fault]
            archive.writestr(name, b"not audio")
        elif fault == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr("master.wav", files["master.wav"])
    with pytest.raises(ValueError):
        verify_stem_archive(dest)
    assert not (tmp_path / "outside.wav").exists()


def test_archive_truncation_and_staging_cancel_cleanup(tmp_path):
    _, result = handoff(tmp_path)
    dest = tmp_path / "approved.zip"
    with pytest.raises(ProcessCancelled):
        pack_stem_archive(result.directory, dest,
                          cancelled=lambda: bool(list(tmp_path.glob("tm-stems-pack-*.tmp"))))
    assert not dest.exists() and not list(tmp_path.glob("tm-stems-pack-*.tmp"))
    pack_stem_archive(result.directory, dest)
    partial = tmp_path / "partial.zip"
    partial.write_bytes(dest.read_bytes()[:-16])
    with pytest.raises(ValueError, match="ZIP"):
        verify_stem_archive(partial)


def test_staged_mismatch_and_existing_target_are_never_replaced(tmp_path, monkeypatch):
    _, result = handoff(tmp_path)
    dest = tmp_path / "blocked.zip"
    actual = stem_archive.verify_stem_archive

    def gate(path, **options):
        assert Path(path).suffix == ".tmp"
        actual(path, **options)
        dest.write_bytes(b"somebody else's output")
        return actual(path, **options)

    monkeypatch.setattr(stem_archive, "verify_stem_archive", gate)
    with pytest.raises(FileExistsError):
        pack_stem_archive(result.directory, dest)
    assert dest.read_bytes() == b"somebody else's output"
    assert not list(tmp_path.glob("tm-stems-pack-*.tmp"))
    failing = tmp_path / "stage-failed.zip"

    def refusal(*args, **kwargs):
        raise ValueError("staged validation failed")

    monkeypatch.setattr(stem_archive, "verify_stem_archive", refusal)
    with pytest.raises(ValueError, match="staged validation failed"):
        pack_stem_archive(result.directory, failing)
    assert not failing.exists() and not list(tmp_path.glob("tm-stems-pack-*.tmp"))


def test_cli_pack_and_verify_zip(tmp_path, capsys):
    _, result = handoff(tmp_path)
    dest = tmp_path / "cli.zip"
    assert cli(["pack-stems", str(result.directory), str(dest)]) == 0
    assert cli(["verify-stems", str(dest)]) == 0
    text = capsys.readouterr().out
    assert '"archive_bytes"' in text and '"within_one_lsb": true' in text
    assert cli(["pack-stems", str(result.directory), str(dest)]) == 2


def test_native_pack_cancel_and_verify_zip(tmp_path, monkeypatch):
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
    dest = tmp_path / "native.zip"
    aborted = tmp_path / "cancelled.zip"
    options = iter(("", str(aborted), str(dest)))
    stage_entered, stage_release = Event(), Event()
    real_verify = stem_archive.verify_stem_archive
    first_stage = True

    def pause_once(path, **options):
        nonlocal first_stage
        if Path(path).suffix == ".tmp" and first_stage:
            first_stage = False
            stage_entered.set()
            if not stage_release.wait(6):
                raise ValueError("Test did not release staged verification.")
        return real_verify(path, **options)

    monkeypatch.setattr(stem_archive, "verify_stem_archive", pause_once)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(result.directory))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (next(options), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **kw: (str(dest), ""))

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}

        def wait_for_job():
            end = time.monotonic() + 8
            while window.job is not None and time.monotonic() < end:
                QTest.qWait(20)
            assert window.job is None

        try:
            actions["Pack mix stem ZIP..."].trigger()
            assert window.job is None and not dest.exists()
            actions["Pack mix stem ZIP..."].trigger()
            assert window.job_kind == "pack-stems" and stage_entered.wait(6)
            actions["Cancel audio job"].trigger()
            stage_release.set()
            wait_for_job()
            assert not aborted.exists() and not list(tmp_path.glob("tm-stems-pack-*.tmp"))
            actions["Pack mix stem ZIP..."].trigger()
            assert window.job_kind == "pack-stems"
            wait_for_job()
            assert dest.is_file() and "Packed and verified" in window.statusBar().currentMessage()
            actions["Verify mix stem ZIP..."].trigger()
            assert window.job_kind == "verify-stem-zip"
            wait_for_job()
            assert "Verified file integrity" in window.statusBar().currentMessage()
            assert window.controller.project.to_dict() == p.to_dict()
            assert capture(result) == before
        finally:
            stage_release.set()
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
