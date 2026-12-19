"""Destination-local atomic writes; no global temporary-directory dependence."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .temporary import allocate_file


def write_bytes_atomic(path: str | Path, data: bytes) -> Path:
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
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)
    return path


def write_json_atomic(path: str | Path, value: Any) -> Path:
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    return write_bytes_atomic(path, data.encode("utf-8"))
