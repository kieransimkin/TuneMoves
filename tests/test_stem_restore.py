"""Verify portable stem restoration without auto-import or replacing destinations."""
from pathlib import Path
import stat
from threading import Event
import time
from zipfile import ZipFile, ZipInfo

import pytest

from test_stem_verify import capture, handoff
from tunemoves.cli import main as cli
from tunemoves.core import save_project
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import stem_archive
from tunemoves.render.stem_archive import pack_stem_archive, restore_stem_archive
from tunemoves.render.stem_verify import verify_mix_stems


def package(tmp_path):
    project, folder = handoff(tmp_path)
    archive = pack_stem_archive(folder.directory, tmp_path / "portable.zip")
    return project, folder, archive.path


def test_restore_real_section_reference_and_delta_byte_exact(tmp_path):
    _, folder, archive = package(tmp_path)
    old = archive.read_bytes()
    target = tmp_path / "restored"
    report = restore_stem_archive(archive, target)
    assert report.directory == target and report.verification.section and report.verification.master_delta
    assert report.verification.within_one_lsb
    assert capture(folder) == {path.name: path.read_bytes() for path in target.iterdir()}
    assert verify_mix_stems(target).manifest_sha256 == report.verification.manifest_sha256
    assert archive.read_bytes() == old
    with pytest.raises(ValueError, match="fresh folder"):
        restore_stem_archive(archive, target)


@pytest.mark.parametrize("kind", ["escape", "link", "duplicate", "missing"])
def test_restore_rejects_untrusted_entry_shapes_before_handover(tmp_path, kind):
    _, folder = handoff(tmp_path)
    data = capture(folder)
    source = tmp_path / "bad.zip"
    target = tmp_path / "not-created"
    with ZipFile(source, "w") as zip_file:
        for name, payload in data.items():
            if kind == "missing" and name == "master.wav":
                continue
            if kind == "link" and name == "master.wav":
                link = ZipInfo(name)
                link.create_system = 3
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                zip_file.writestr(link, b"../outside.wav")
            else:
                zip_file.writestr(name, payload)
        if kind == "escape":
            zip_file.writestr("../outside.wav", b"should not exist")
        if kind == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate name"):
                zip_file.writestr("master.wav", data["master.wav"])
    with pytest.raises(ValueError):
        restore_stem_archive(source, target)
    assert not target.exists()
    assert not (tmp_path / "outside.wav").exists()
    assert not list(tmp_path.glob("tm-stems-restore-*"))


def test_parent_symlink_is_rejected(tmp_path):
    _, _, archive = package(tmp_path)
    parent = tmp_path / "existing"
    parent.mkdir()
    linked = tmp_path / "linked-parent"
    try:
        linked.symlink_to(parent, target_is_directory=True)
    except OSError:
        pytest.skip("This account cannot create symlinks.")
    with pytest.raises(ValueError, match="ordinary folder"):
        restore_stem_archive(archive, linked / "restore")
    assert not list(parent.iterdir())


def test_stage_cancel_and_corrupt_staged_copy_leave_no_output(tmp_path, monkeypatch):
    _, _, archive = package(tmp_path)
    target = tmp_path / "never-published"
    orig_verify = stem_archive.verify_mix_stems
    stop = False

    def staged_cancel(stage, **options):
        nonlocal stop
        assert (stage / "mix-stems.json").exists()
        stop = True
        return orig_verify(stage, **options)

    monkeypatch.setattr(stem_archive, "verify_mix_stems", staged_cancel)
    with pytest.raises(ProcessCancelled):
        restore_stem_archive(archive, target, cancelled=lambda: stop)
    assert not target.exists() and not list(tmp_path.glob("tm-stems-restore-*"))

    def damage(stage, **options):
        path = stage / "master.wav"
        path.write_bytes(path.read_bytes()[:-2])
        return orig_verify(stage, **options)

    monkeypatch.setattr(stem_archive, "verify_mix_stems", damage)
    with pytest.raises(ValueError, match="WAV clock, format or length"):
        restore_stem_archive(archive, target)
    assert not target.exists() and not list(tmp_path.glob("tm-stems-restore-*"))


def test_real_destination_race_preserves_existing_folder(tmp_path, monkeypatch):
    _, _, archive = package(tmp_path)
    target = tmp_path / "claimed"
    actual = stem_archive._publish_restored_folder

    def raced(stage, path, names):
        path.mkdir()
        return actual(stage, path, names)

    monkeypatch.setattr(stem_archive, "_publish_restored_folder", raced)
    with pytest.raises(FileExistsError):
        restore_stem_archive(archive, target)
    assert target.is_dir() and not list(target.iterdir())
    assert not list(tmp_path.glob("tm-stems-restore-*"))


def test_posix_policy_manifest_last_rolls_back_only_own_files(tmp_path, monkeypatch):
    names = ("mix-stems.json", "master.wav", "001-track-left.wav")
    stage, dest = tmp_path / "stage", tmp_path / "handoff"
    stage.mkdir()
    for name in names:
        (stage / name).write_bytes(name.encode())
    orig = stem_archive.publish_staged_file
    seen = []

    def failing(src, dst, overwrite):
        seen.append(dst.name)
        if dst.name == "mix-stems.json":
            assert not (dest / "mix-stems.json").exists()
            (dest / "foreign.txt").write_text("concurrent", encoding="utf8")
            raise ValueError("injected publication error")
        orig(src, dst, overwrite)

    monkeypatch.setattr(stem_archive, "publish_staged_file", failing)
    with pytest.raises(ValueError, match="injected publication error"):
        stem_archive._publish_restored_folder(stage, dest, names, windows=False)
    assert seen[-1] == "mix-stems.json"
    assert [p.name for p in dest.iterdir()] == ["foreign.txt"]


def test_cli_restore_and_check_new_folder(tmp_path, capsys):
    _, _, archive = package(tmp_path)
    path = tmp_path / "cli-restored"
    assert cli(["restore-stems", str(archive), str(path)]) == 0
    assert cli(["verify-stems", str(path)]) == 0
    out = capsys.readouterr().out
    assert '"source_zip"' in out and '"within_one_lsb": true' in out
    assert cli(["restore-stems", str(archive), str(path)]) == 2


def test_windows_native_restore_and_cancel_job(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    project, _, archive = package(tmp_path)
    score = save_project(project, tmp_path / "original.json")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **kw: (str(archive), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(tmp_path))
    names = iter(("cancelled", "completed"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: (next(names), True))
    entered, release = Event(), Event()
    ordinary = stem_archive.verify_mix_stems
    first = True

    def paused(path, **options):
        nonlocal first
        assert Path(path).name == "handoff"
        if first:
            first = False
            entered.set()
            if not release.wait(6):
                raise ValueError("Test did not signal cancellation.")
        return ordinary(path, **options)

    monkeypatch.setattr(stem_archive, "verify_mix_stems", paused)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}

        def wait_for_job():
            end = time.monotonic() + 8
            while window.job is not None and time.monotonic() < end:
                QTest.qWait(30)
            assert window.job is None

        try:
            actions["Restore mix stem ZIP..."].trigger()
            assert window.job_kind == "restore-stem-zip" and entered.wait(6)
            actions["Cancel audio job"].trigger()
            release.set()
            wait_for_job()
            assert not (tmp_path / "cancelled").exists() and not list(tmp_path.glob("tm-stems-restore-*"))
            actions["Restore mix stem ZIP..."].trigger()
            wait_for_job()
            assert (tmp_path / "completed" / "master.wav").exists()
            assert "Restored and verified" in window.statusBar().currentMessage()
            assert window.controller.project.to_dict() == project.to_dict()
        finally:
            release.set()
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(score)]) == 0
