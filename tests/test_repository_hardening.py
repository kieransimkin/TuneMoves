"""Behavioral regressions for inherited Potbot storage and source packaging fixes."""
from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path
import stat
import zipfile

import pytest

from tunemoves.platform import files, temporary

ROOT = Path(__file__).resolve().parents[1]


def _script(monkeypatch, name):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("_tm_" + name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_failed_atomic_replace_preserves_destination_and_removes_owned_scratch(tmp_path, monkeypatch):
    destination = tmp_path / "name with spaces.json"
    destination.write_bytes(b"original")
    def denied(*args):
        raise PermissionError("synthetic replacement denial")
    monkeypatch.setattr(files.os, "replace", denied)
    with pytest.raises(PermissionError, match="replacement denial"):
        files.write_bytes_atomic(destination, b"new")
    assert destination.read_bytes() == b"original"
    assert sorted(p.name for p in tmp_path.iterdir()) == [destination.name]


def test_allocation_denial_does_not_delete_an_existing_sibling(tmp_path, monkeypatch):
    unrelated = tmp_path / "tm-write-existing.tmp"
    unrelated.write_bytes(b"someone else's allocation")
    def denied(*args, **kwargs):
        raise PermissionError("allocation denied")
    monkeypatch.setattr(files, "allocate_file", denied)
    with pytest.raises(PermissionError):
        files.write_bytes_atomic(tmp_path / "output.json", b"new")
    assert unrelated.read_bytes() == b"someone else's allocation"


def test_owned_scratch_preflight_cleanup_and_child_environment_with_spaces(tmp_path):
    parent = tmp_path / "User Name" / "working directory"
    parent.mkdir(parents=True)
    sentinel = parent / "keep.txt"
    sentinel.write_bytes(b"retained")
    owner = temporary.TemporaryDirectory(dir=parent)
    child = Path(owner.name)
    assert list(child.iterdir()) == []
    env = owner.environment({"SENTINEL": "yes"})
    assert env["SENTINEL"] == "yes"
    assert all(env[key] == str(child) for key in ("TEMP", "TMP", "TMPDIR", "TUNEMOVES_TEMP_ROOT"))
    (child / "payload").write_bytes(b"payload")
    owner.cleanup()
    owner.cleanup()
    assert not child.exists()
    assert sentinel.read_bytes() == b"retained"
    with pytest.raises(temporary.TemporaryStorageError):
        owner.environment()


def test_preflight_readback_failure_stops_before_payload(tmp_path, monkeypatch):
    original = Path.read_bytes
    def corrupt(path):
        return b"wrong probe" if path.name == ".access-probe-renamed" else original(path)
    monkeypatch.setattr(Path, "read_bytes", corrupt)
    with pytest.raises(temporary.TemporaryStorageError, match="preflight failed"):
        temporary.TemporaryDirectory(dir=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_cleanup_does_not_follow_external_directory_link(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_bytes(b"do not remove")
    owner = temporary.TemporaryDirectory(dir=tmp_path)
    try:
        (Path(owner.name) / "external").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        owner.cleanup()
        pytest.skip(f"This environment cannot create directory symlinks: {exc}")
    owner.cleanup()
    assert (outside / "keep").read_bytes() == b"do not remove"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission/hardlink contract")
def test_cleanup_preserves_external_hardlink_permissions(tmp_path):
    outside = tmp_path / "outside-readonly"
    outside.write_bytes(b"retained")
    outside.chmod(0o400)
    owner = temporary.TemporaryDirectory(dir=tmp_path)
    os.link(outside, Path(owner.name) / "shared")
    owner.cleanup()
    assert outside.read_bytes() == b"retained"
    assert stat.S_IMODE(outside.stat().st_mode) == 0o400


def test_archive_is_reproducible_complete_and_excludes_runtime_data(tmp_path, monkeypatch):
    archive_module = _script(monkeypatch, "make_archive")
    root = tmp_path / "User Name" / "TuneMoves source"
    fixtures = {
        "README.md": b"# TuneMoves\n",
        ".gitattributes": b"* text=auto eol=lf\n",
        ".github/workflows/ci.yml": b"name: CI\n",
        ".env.example": b"EXAMPLE=\n",
        "docs/research/report.md": b"Research\n",
        "docs/planning/plan.md": b"Plan\n",
        "ui/package-lock.json": b"{}\n",
        "examples/original.tunemoves.json": b"{}\n",
        "uv.lock": b"version = 1\n",
        "src/tunemoves/web/index.html": b"<html></html>\n",
        "start.bat": b"@echo off\n",
        "scripts/start.sh": b"#!/bin/sh\nexit 0\n",
        ".env": b"private",
        ".venv/lib/private.py": b"private",
        "ui/node_modules/private.js": b"private",
        "src/tunemoves/__pycache__/private.pyc": b"private",
        "dist/old.zip": b"private",
        "models/secret.safetensors": b"private",
        "projects/private.json": b"private",
        "session.tunemoves.json": b"private",
        "docs/draft.tunemoves.json": b"private",
        "credentials-provider.json": b"private",
        "src/tunemoves/secrets.json": b"private",
        ".git/config": b"private",
    }
    for relative, data in fixtures.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    first, second = tmp_path / "one.zip", tmp_path / "two.zip"
    archive_module.make_archive(root, first)
    archive_module.make_archive(root, second)
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        names = archive.namelist()
        assert all(name.startswith("TuneMoves/") for name in names)
        assert "TuneMoves/.github/workflows/ci.yml" in names
        assert "TuneMoves/ui/package-lock.json" in names
        assert "TuneMoves/examples/original.tunemoves.json" in names
        assert "TuneMoves/src/tunemoves/web/index.html" in names
        assert not any(b"private" in archive.read(name) for name in names)
        assert archive.read("TuneMoves/start.bat") == b"@echo off\r\n"
        assert archive.getinfo("TuneMoves/scripts/start.sh").external_attr >> 16 & 0o111
        manifest = archive.read("TuneMoves/ARCHIVE-SHA256SUMS.txt").decode()
        for line in manifest.splitlines():
            digest, relative = line.split("  ", 1)
            assert hashlib.sha256(archive.read("TuneMoves/" + relative)).hexdigest() == digest
    with pytest.raises(FileExistsError):
        archive_module.make_archive(root, first)


def test_archive_hygiene_rejects_mixed_text_without_git(tmp_path, monkeypatch):
    checkout = _script(monkeypatch, "check_checkout")
    (tmp_path / "README.md").write_bytes(b"one\r\ntwo\n")
    (tmp_path / "start.cmd").write_bytes(b"one\r\ntwo\n")
    errors = checkout.check(tmp_path)
    assert any("README.md" in item for item in errors)
    assert any("start.cmd" in item for item in errors)
