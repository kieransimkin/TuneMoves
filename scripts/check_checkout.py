"""Validate source hygiene in a Git checkout or an extracted source archive.

Adapted from FlowProviders scripts/check_checkout.py at d985fd3de6946fedda062004dcad731f6482a8ea.
The source selector is also the explicit archive boundary. No global Git setting is changed.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = {".github", "src", "docs", "scripts", "tests", "ui", "examples", "schemas", "packaging"}
ROOT_NAMES = {
    ".gitattributes", ".gitignore", ".editorconfig", ".python-version", ".node-version",
    ".env.example", ".env.template", "pyproject.toml", "uv.lock", "MANIFEST.in",
    "LICENSE", "NOTICE", "COPYING", "conftest.py", "CITATION.cff",
}
ROOT_SUFFIXES = {".md", ".rst", ".toml", ".cfg", ".ini", ".json", ".yaml", ".yml", ".sh", ".ps1", ".bat", ".cmd"}
EXCLUDED_PARTS = {
    ".git", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
    ".cache", ".test-tmp", ".test-runs", ".uv-cache", ".tunemoves", "dist", "build",
    "htmlcov", ".coverage", ".idea", ".vscode", ".DS_Store", "Thumbs.db",
}
RUNTIME_ROOTS = {"models", "renders", "outputs", "projects", "artifacts", "data", "logs", "runtime"}
PRIVATE_SUFFIXES = {".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".onnx", ".db", ".sqlite", ".sqlite3", ".log", ".pyc", ".pyo", ".pem", ".key"}
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tgz", ".7z",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".wav", ".flac", ".ogg", ".mp4", ".webm",
    ".mid", ".midi", ".exe", ".dll", ".so", ".dylib", ".wasm", ".whl", ".npy", ".npz",
}


def excluded(relative: Path) -> bool:
    parts = relative.parts
    if not parts or parts[0] in RUNTIME_ROOTS:
        return True
    if relative.name.lower().endswith(".tunemoves.json") and parts[0] != "examples":
        return True
    for part in parts:
        if part in EXCLUDED_PARTS or part.startswith((".venv", "venv", ".tox", ".nox")) or part.endswith(".egg-info"):
            return True
        if (part == ".env" or part.startswith(".env.")) and part not in {".env.example", ".env.template"}:
            return True
        if part.lower().endswith(".json") and part.lower().startswith(("credentials", "secrets")):
            return True
    return relative.suffix.lower() in PRIVATE_SUFFIXES


def source_files(root: Path) -> list[Path]:
    """Select reviewed source roots, including hidden metadata; refuse links."""
    root = root.resolve()
    selected = []
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        kept = []
        for name in sorted(directories):
            path = current_path / name
            rel = path.relative_to(root)
            if excluded(rel) or (len(rel.parts) == 1 and name not in SOURCE_DIRS):
                continue
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Source directory must not be a link: {rel}")
            kept.append(name)
        directories[:] = kept
        for name in sorted(files):
            path = current_path / name
            rel = path.relative_to(root)
            if excluded(rel):
                continue
            if len(rel.parts) == 1 and name not in ROOT_NAMES and path.suffix.lower() not in ROOT_SUFFIXES:
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Source file must be ordinary: {rel}")
            selected.append(path)
    return sorted(selected, key=lambda p: p.relative_to(root).as_posix())


def is_text(path: Path, data: bytes) -> bool:
    return path.suffix.lower() not in BINARY_SUFFIXES and b"\0" not in data


def git_root(root: Path) -> bool:
    try:
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root,
                                text=True, capture_output=True, check=False)
    except FileNotFoundError:
        return False
    return result.returncode == 0 and Path(result.stdout.strip()).resolve() == root.resolve()


def check(root: Path) -> list[str]:
    errors = []
    for path in source_files(root):
        data = path.read_bytes()
        if not is_text(path, data):
            continue
        rel = path.relative_to(root).as_posix()
        if b"\r" in data.replace(b"\r\n", b""):
            errors.append(f"{rel}: bare CR line ending")
        if path.suffix.lower() in {".bat", ".cmd"}:
            if b"\r\n" in data and b"\n" in data.replace(b"\r\n", b""):
                errors.append(f"{rel}: mixed Windows command-script line endings")
        elif b"\r\n" in data:
            errors.append(f"{rel}: source checkout must use LF")
    if git_root(root):
        output = subprocess.check_output(["git", "ls-files", "--eol", "-z"], cwd=root)
        for entry in output.split(b"\0"):
            if not entry:
                continue
            metadata, filename = entry.split(b"\t", 1)
            index, worktree, *attrs = metadata.split()
            attr = b" ".join(attrs)
            if b"attr/-text" in attr or index == b"i/-text":
                continue
            name = filename.decode(errors="replace")
            if index in {b"i/crlf", b"i/mixed"}:
                errors.append(f"{name}: Git index must be LF")
            if b"eol=lf" in attr and worktree in {b"w/crlf", b"w/mixed"}:
                errors.append(f"{name}: Git LF checkout rule violated")
            if b"eol=crlf" in attr and worktree == b"w/mixed":
                errors.append(f"{name}: mixed Windows command script")
    return sorted(set(errors))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        errors = check(args.root.resolve())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors = [str(exc)]
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print("Source hygiene passed (Git checkout or extracted source archive).")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
