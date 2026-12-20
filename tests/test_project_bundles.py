"""Portable bundle round trips, integrity checks, and native desktop workflows."""
import json
import os
from pathlib import Path
import struct
import time
import wave
from zipfile import ZipFile

import pytest

from soundfont_factory import make_soundfont
from tunemoves.cli import main as cli
from tunemoves.core import Track, load_project, new_project, save_project
from tunemoves.core.arrangement import audio_assets, import_command
from tunemoves.core.bundle import pack_bundle, restore_bundle, verify_bundle
from tunemoves.core.commands import ProjectSession
from tunemoves.core.freeze import FrozenTrack, performance_signature
from tunemoves.instruments import soundfont_instrument
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project


@pytest.fixture
def score(tmp_path):
    audio = tmp_path / "private original.wav"
    with wave.open(str(audio), "wb") as writer:
        writer.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        writer.writeframes(b"".join(struct.pack("<h", n % 90 - 45) for n in range(4800)))
    project = new_project("Portable fixture")
    track = Track("Recorded audio")
    project.tracks.append(track)
    session = ProjectSession(project)
    session.apply(import_command(audio, track_id=track.id, start_tick=48), expected_revision=0)
    session.apply(import_command(audio, track_id=track.id, start_tick=144), expected_revision=1)
    return session.project, audio


def test_bundle_relocates_all_clip_references_and_deduplicates(score, tmp_path):
    project, audio = score
    saved = project.to_dict()
    archive = tmp_path / "bundle.zip"
    packed = pack_bundle(project, archive)
    assert packed.files == 1
    assert verify_bundle(archive).files == 1
    moved = tmp_path / "on another disk.zip"
    archive.rename(moved)
    lost = tmp_path / "original is elsewhere.wav"
    audio.rename(lost)
    restored = restore_bundle(moved, tmp_path / "session")
    current = load_project(restored.project_path)
    assert current.revision == project.revision and current.id == project.id
    paths = {asset.path for asset in audio_assets(current).values()}
    assert len(paths) == 1
    assert Path(next(iter(paths))).is_relative_to(restored.path / "media")
    assert Path(next(iter(paths))).read_bytes() == lost.read_bytes()
    assert current.tracks == project.tracks and project.to_dict() == saved
    with ZipFile(moved) as zip_file:
        bundled = json.loads(zip_file.read("project.json"))
        assert {item["path"] for item in bundled["assets"]} != {str(audio)}
        assert all(item["path"].startswith("/__tunemoves_bundle__/media/") for item in bundled["assets"])
        assert audio.name in zip_file.read("project.json").decode("utf-8")  # user-facing clip label survives
    output = render_project(current, tmp_path / "restored.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    assert output.frames == project.duration_samples(48000)


def test_instruments_are_external_by_default_banks_opt_in(score, tmp_path):
    project, _ = score
    sf = make_soundfont(tmp_path / "licensed-local-test.sf2")
    track = Track("Bank", instrument=soundfont_instrument(sf, bank=0, program=0, channel=0))
    track.add_note(64, 0, 240)
    project.tracks.append(track)
    dry = pack_bundle(project, tmp_path / "without-banks.zip")
    assert dry.external == ({"track_id": track.id, "kind": "soundfont"},)
    missing = restore_bundle(dry.path, tmp_path / "without").project_path
    unlinked = load_project(missing).tracks[-1].instrument
    assert not Path(unlinked["path"]).exists() and unlinked["sha256"] == track.instrument["sha256"]
    with ZipFile(dry.path) as archive:
        assert all(not name.endswith(".sf2") for name in archive.namelist())

    included = pack_bundle(project, tmp_path / "with-banks.zip", include_soundfonts=True)
    restored = load_project(restore_bundle(included.path, tmp_path / "with").project_path)
    assert included.files == 2 and not included.external
    assert Path(restored.tracks[-1].instrument["path"]).read_bytes() == sf.read_bytes()


def test_bundle_rejects_tampering_and_unknown_entries_before_restore(score, tmp_path):
    project, _ = score
    source = pack_bundle(project, tmp_path / "source.zip").path
    with ZipFile(source) as zipped:
        records = {name: zipped.read(name) for name in zipped.namelist()}
    media = next(name for name in records if name.startswith("media/"))
    for index, changes in enumerate((
        {media: b"X" + records[media][1:]},
        {"project.json": b"X" + records["project.json"][1:]},
        {"unlisted.txt": b"not project media"},
    )):
        changed = tmp_path / f"changed-{index}.zip"
        with ZipFile(changed, "w") as archive:
            for name, content in {**records, **changes}.items():
                archive.writestr(name, content)
        target = tmp_path / f"restored-{index}"
        with pytest.raises(ValueError):
            restore_bundle(changed, target)
        assert not target.exists()
    existing = tmp_path / "existing folder"
    existing.mkdir()
    with pytest.raises(FileExistsError):
        restore_bundle(source, existing)
    with pytest.raises(FileExistsError):
        pack_bundle(project, source)
    with pytest.raises(ProcessCancelled):
        pack_bundle(project, tmp_path / "cancelled.zip", cancelled=lambda: True)
    assert not (tmp_path / "cancelled.zip").exists()
    assert verify_bundle(source).files == 1


def test_zip64_directory_matches_writer_format(score, tmp_path, monkeypatch):
    import zipfile

    project, _ = score
    # Exercise the real ZIP64 directory without creating gigabytes of fixtures.
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 1024)
    bundle = pack_bundle(project, tmp_path / "forced-zip64.zip")
    assert verify_bundle(bundle.path).files == 1
    assert restore_bundle(bundle.path, tmp_path / "large-format").files == 1


def test_cli_bundle_pack_verify_restore(score, tmp_path, capsys):
    project, _ = score
    original = save_project(project, tmp_path / "original.tunemoves.json")
    before = original.read_bytes()
    archive = tmp_path / "my project.zip"
    assert cli(["bundle-pack", str(original), str(archive)]) == 0
    capsys.readouterr()
    assert cli(["bundle-verify", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out)["files"] == 1
    assert cli(["bundle-restore", str(archive), str(tmp_path / "Restored project")]) == 0
    result = json.loads(capsys.readouterr().out)
    assert Path(result["project"]).exists() and original.read_bytes() == before


def test_native_pack_and_restore(score, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["bundle round trip"])
    project, _ = score
    path = save_project(project, tmp_path / "original.tunemoves.json")
    archive = tmp_path / "bundle.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(archive), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(archive), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("native restore", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)

    def drive(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait():
            end = time.monotonic() + 12
            while window.job is not None:
                assert time.monotonic() < end, window.statusBar().currentMessage()
                QTest.qWait(30)

        def action(label):
            return next(a for a in window.findChildren(QAction) if label in a.text().replace("&", ""))

        try:
            action("Pack project bundle").trigger()
            wait()
            assert archive.is_file() and window.controller.path == path
            window.controller.apply({"type": "add_track", "name": "Unsaved changes"})
            assert window.controller.dirty
            action("Restore project bundle").trigger()
            wait()
            restored = tmp_path / "native restore" / "project.tunemoves.json"
            assert restored.is_file() and window.controller.path == path
            assert window.controller.dirty
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", drive)
    assert main([str(path)]) == 0


def test_real_vst_frozen_score_remains_renderable_without_binary(tmp_path):
    plugin = os.environ.get("TUNEMOVES_TEST_VST3")
    if not plugin:
        pytest.skip("Set TUNEMOVES_TEST_VST3 to verify restoration of actual frozen audio")
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin
    from tunemoves.render.freeze import print_instrument

    path = Path(plugin)
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    assignment = capture_instrument(path, inspect_plugin(path, python=python)["names"][0], python=python)
    project = new_project("Frozen portable instrument")
    track = Track("A frozen synth", instrument=assignment)
    track.add_note(57, 0, 480)
    project.tracks = [track]
    session = ProjectSession(project)
    printed = tmp_path / "original frozen.wav"
    freeze_command = print_instrument(project, track.id, printed, vst_python=python, tail_seconds=0.1)
    frozen = session.apply(freeze_command, expected_revision=0)
    archive = pack_bundle(frozen, tmp_path / "frozen.zip")
    assert archive.files == 1 and archive.external[0]["kind"] == "vst3"
    restored = load_project(restore_bundle(archive.path, tmp_path / "restored frozen").project_path)
    rt = restored.tracks[0]
    assert rt.instrument["state_b64"] == assignment["state_b64"] and not Path(rt.instrument["path"]).exists()
    assert FrozenTrack.from_track(rt).signature == performance_signature(restored, rt)
    render = render_project(restored, tmp_path / "export.wav", cache_dir=tmp_path / "cache", tail_seconds=0.1,
                            vst_python=tmp_path / "unavailable.exe")
    assert render.path.read_bytes() == printed.read_bytes()

    changed = session.apply({"type": "set_tempo", "tick": 0, "bpm": 65}, expected_revision=1)
    stale = pack_bundle(changed, tmp_path / "stale.zip")
    copy = load_project(restore_bundle(stale.path, tmp_path / "restored stale").project_path)
    assert FrozenTrack.from_track(copy.tracks[0]).signature != performance_signature(copy, copy.tracks[0])
