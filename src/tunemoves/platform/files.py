"""Destination-local atomic writes; no global temporary-directory dependence."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .temporary import allocate_file


def write_bytes_atomic(path: str | Path, data: bytes, *, overwrite: bool = True) -> Path:
    """Replace one file after flushing and closing an owned sibling file.

    Callers decide their overwrite policy before calling. On failure an existing
    destination remains intact. Never change parent-directory permissions.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a symbolic-link destination: {path}")
    descriptor, scratch = allocate_file(path.parent, prefix="tm-write-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        publish_staged_file(scratch, path, overwrite)
    finally:
        scratch.unlink(missing_ok=True)
    return path


def write_json_atomic(path: str | Path, value: Any, *, overwrite: bool = True) -> Path:
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    return write_bytes_atomic(path, data.encode("utf-8"), overwrite=overwrite)


def publish_staged_file(staged: Path, destination: Path, overwrite: bool) -> None:
    """Durably flush and atomically publish a local staged file."""
    if destination.is_symlink():
        raise ValueError("Refusing a symbolic-link destination.")
    with staged.open("rb+") as stream:
        os.fsync(stream.fileno())
    if overwrite:
        os.replace(staged, destination)
    elif os.name == "nt":
        # Windows rename fails if the destination already exists.
        os.rename(staged, destination)
    else:
        # Creating the final name atomically must not overwrite a concurrent file.
        os.link(staged, destination)
        staged.unlink()
