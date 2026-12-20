"""Private, bounded crash checkpoints. Ordinary project files are never written here."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from uuid import UUID

from tunemoves.platform.files import write_bytes_atomic
from tunemoves.platform.lease import file_lease
from tunemoves.platform.paths import data_directory
from tunemoves.platform.temporary import create_directory, ordinary_directory

from .project import MAX_PROJECT_BYTES, Project, save_project

SCHEMA = "tunemoves.recovery.v1"
EXTENSION = ".tm-recovery"
MAX_HEADER = 96 * 1024
MAX_CHECKPOINTS = 16
MAX_STORE_BYTES = 128 * 1024**2
MAX_ENTRIES = 1024


def default_store():
    override = os.environ.get("TUNEMOVES_RECOVERY_DIR")
    return RecoveryStore(Path(override) if override else data_directory() / "recovery")


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("Invalid recovery checkpoint ID.")
    return value


def _native_file(path):
    info = path.stat(follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        raise ValueError("Recovery checkpoints must be ordinary local files.")
    return info


def _unique(pairs):
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("Duplicate recovery document key.")
    return document


def _bad_constant(value):
    raise ValueError(f"Recovery data cannot contain {value}.")


def _decode(data):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_bad_constant)
    except RecursionError as error:
        raise ValueError("Recovery checkpoint JSON is too deeply nested.") from error


@dataclass(frozen=True)
class Checkpoint:
    session_id: str
    project_id: str
    revision: int
    title: str
    original: str | None
    written_ns: int
    payload_size: int
    sha256: str

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, row, session_id):
        if not isinstance(row, dict) or row.get("schema") != SCHEMA:
            raise ValueError("Unknown recovery checkpoint version.")
        fields = dict(row)
        fields.pop("schema")
        if set(fields) != set(cls.__dataclass_fields__):
            raise ValueError("Malformed checkpoint header.")
        record = cls(**fields)
        if (record.session_id != session_id or not isinstance(record.title, str)
                or not record.title.strip() or len(record.title) > 512
                or type(record.revision) is not int or record.revision < 0
                or type(record.written_ns) is not int or not 0 < record.written_ns < 2**63
                or type(record.payload_size) is not int or not 0 < record.payload_size <= MAX_PROJECT_BYTES
                or not isinstance(record.sha256, str) or not re.fullmatch("[0-9a-f]{64}", record.sha256)
                or not isinstance(record.project_id, str)):
            raise ValueError("Invalid checkpoint header values.")
        UUID(record.project_id)
        if record.original is not None and (
            not isinstance(record.original, str) or len(record.original) > 32768
            or chr(0) in record.original or not Path(record.original).is_absolute()
        ):
            raise ValueError("Invalid original project path in checkpoint.")
        return record


def _read_header(stream, session_id):
    data = stream.readline(MAX_HEADER + 1)
    if not data.endswith(bytes([10])) or len(data) > MAX_HEADER:
        raise ValueError("Missing or oversized recovery checkpoint header.")
    return Checkpoint.from_dict(_decode(data), session_id)


class RecoveryStore:
    def __init__(self, root):
        self.root = Path(root).expanduser().absolute()

    def _entries(self):
        if not self.root.exists():
            return
        if not ordinary_directory(self.root):
            raise ValueError("The recovery folder must be an ordinary local directory.")
        with os.scandir(self.root) as scan:
            for index, entry in enumerate(scan):
                if index >= MAX_ENTRIES:
                    raise ValueError("The recovery folder has too many directory entries.")
                name = entry.name
                if name.endswith(EXTENSION) and re.fullmatch("[a-f0-9]{32}", name[:-len(EXTENSION)]):
                    yield Path(entry.path)

    def _path(self, session_id):
        return self.root / (_identifier(session_id) + EXTENSION)

    @contextmanager
    def _write_lease(self):
        create_directory(self.root)
        path = self.root / "write.lease"
        if path.exists() or path.is_symlink():
            _native_file(path)
        # Keep the lock file in place; removing an in-use lock would let a
        # second process lock a different inode and bypass the shared budget.
        for attempt in range(20):
            with file_lease(path) as have:
                if have:
                    yield
                    return
            if attempt < 19:
                time.sleep(0.025)
        raise ValueError("Recovery storage is busy. Try again.")

    def availability(self):
        return sum(1 for _ in self._entries())

    def list(self, exclude=None):
        rows, invalid = [], 0
        for path in self._entries():
            session = path.stem
            if session == exclude:
                continue
            try:
                _native_file(path)
                with path.open("rb") as stream:
                    row = _read_header(stream, session)
                    if os.fstat(stream.fileno()).st_size != stream.tell() + row.payload_size:
                        raise ValueError("Checkpoint file length changed.")
                rows.append(row)
            except (OSError, ValueError):
                invalid += 1
        return sorted(rows, key=lambda row: row.written_ns, reverse=True), invalid

    def checkpoint(self, session_id, project, original=None):
        path = self._path(session_id)
        payload = (json.dumps(project.to_dict(), ensure_ascii=False, allow_nan=False,
                              separators=(",", ":")) + chr(10)).encode("utf-8")
        if len(payload) > MAX_PROJECT_BYTES:
            raise ValueError("This project is too large for local recovery.")
        record = Checkpoint(session_id, project.id, project.revision, project.title.strip()[:512],
                            str(Path(original).absolute()) if original is not None else None,
                            time.time_ns(), len(payload), hashlib.sha256(payload).hexdigest())
        raw = {"schema": SCHEMA, **record.to_dict()}
        header = (json.dumps(raw, ensure_ascii=False, allow_nan=False) + chr(10)).encode("utf-8")
        Checkpoint.from_dict(raw, session_id)
        if len(header) > MAX_HEADER:
            raise ValueError("Checkpoint source path is too long.")
        with self._write_lease():
            if path.exists() or path.is_symlink():
                _native_file(path)
                with path.open("rb") as existing:
                    previous = _read_header(existing, session_id)
                if previous.project_id != project.id or previous.revision > project.revision:
                    raise ValueError("A newer or different project already owns this checkpoint.")
            others = [_native_file(file).st_size for file in self._entries() if file != path]
            needed = len(header) + len(payload)
            if len(others) >= MAX_CHECKPOINTS or sum(others) + needed > MAX_STORE_BYTES:
                raise ValueError("Recovery storage is full. Save your project or remove an old checkpoint.")
            if shutil.disk_usage(self.root).free < needed + 16 * 1024**2:
                raise ValueError("Not enough disk space for unsaved recovery. Save the project to another drive.")
            write_bytes_atomic(path, header + payload)
        return record

    def load(self, session_id):
        path = self._path(session_id)
        if not ordinary_directory(self.root):
            raise ValueError("The recovery folder must be an ordinary local directory.")
        _native_file(path)
        with path.open("rb") as stream:
            record = _read_header(stream, session_id)
            data = stream.read(record.payload_size + 1)
        if len(data) != record.payload_size or hashlib.sha256(data).hexdigest() != record.sha256:
            raise ValueError("The recovery checkpoint is incomplete or has changed.")
        project = Project.from_dict(_decode(data))
        if project.id != record.project_id or project.revision != record.revision:
            raise ValueError("The checkpoint does not match its stated score and revision.")
        return record, project

    def discard(self, session_id, *, expected_sha=None):
        path = self._path(session_id)
        if not self.root.exists():
            return False
        with self._write_lease():
            if not path.exists() and not path.is_symlink():
                return False
            _native_file(path)
            if expected_sha is not None:
                with path.open("rb") as stream:
                    if _read_header(stream, session_id).sha256 != expected_sha:
                        raise ValueError("This checkpoint changed; reopen the recovery list.")
            path.unlink()
        return True

    def save_copy(self, session_id, destination, *, expected_sha=None):
        record, project = self.load(session_id)
        if expected_sha is not None and record.sha256 != expected_sha:
            raise ValueError("This checkpoint changed; reopen the recovery list.")
        if record.original and Path(record.original).resolve() == Path(destination).resolve():
            raise ValueError("Save the recovered score to a different file.")
        return save_project(project, destination)
