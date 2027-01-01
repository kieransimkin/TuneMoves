"""Explicit private derivative cache, never a source of rights or text."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import sqlite3
import stat
import sys
import time

from .gobshite_annotations import digest, integer, pin
from .gobshite_corpus import _require, _sha
from ..platform.temporary import TemporaryDirectory, ordinary_directory
from ..render.resample import BANDLIMITED_PROFILE

SCHEMA = 1
APPLICATION_ID = 0x544D5350
MAX_RETENTION = 7 * 86400
MAX_BYTES = 512 * 1024**2
MAX_ITEMS = 2048
FILE = "speech-preprocessing.sqlite"


def _private_directory(directory):
    root = Path(directory)
    _require(root.is_absolute() and root.resolve(strict=True) == root and ordinary_directory(root))
    if os.name == "posix":
        info = root.stat()
        _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)
    return root


def _ordinary_file(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
             and not getattr(info, "st_file_attributes", 0)
             & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    if os.name == "posix":
        _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)


@contextmanager
def _database(directory):
    root = _private_directory(directory)
    # Preflight in the actual private destination using the shared helper.
    with TemporaryDirectory(dir=root):
        pass
    path = root / FILE
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    _ordinary_file(path)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = root / (FILE + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            _ordinary_file(sidecar)
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        _require(db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        application = db.execute("PRAGMA application_id").fetchone()[0]
        if version == 0:
            _require(application == 0)
            _require(not db.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone())
            db.execute("""CREATE TABLE items (
                kind TEXT NOT NULL, key TEXT NOT NULL, source TEXT NOT NULL,
                created INTEGER NOT NULL, expires INTEGER NOT NULL,
                sha256 TEXT NOT NULL, payload BLOB NOT NULL,
                PRIMARY KEY(kind,key))""")
            db.execute("PRAGMA user_version=1")
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        else:
            _require(version == SCHEMA and application == APPLICATION_ID)
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _now():
    return int(time.time())


def _prune(db, now, retention):
    db.execute("DELETE FROM items WHERE expires<=? OR created>? OR created<=?",
               (now, now, now-retention))
    db.execute("UPDATE items SET expires=min(expires,created+?)", (retention,))


def _grant_expiry(entry):
    expiry = datetime.fromisoformat(entry["grant"]["expires_utc"])
    _require(expiry.utcoffset() is not None)
    return int(expiry.timestamp())


def _pcm_key(clip, rate, channels):
    # Changing arithmetic or filter implementation requires a profile bump.
    return digest(dict(schema="tunemoves.cached-pcm.v1", source=clip.manifest_sha256,
        clip_id=clip.clip_id, native_pcm_sha256=_sha(clip.pcm),
        native_rate=clip.sample_rate, native_channels=clip.channels, native_frames=clip.frames,
        sample_rate=rate, channels=channels, resampler=BANDLIMITED_PROFILE,
        preprocessing="mean-nearest-even-saturate-v1",
        runtime=[sys.version, sys.byteorder, platform.system(), platform.machine(), platform.libc_ver()]))


class _Cache:
    def __init__(self, db, retention):
        self.db, self.retention = db, retention
        _prune(db, _now(), retention)

    def get(self, key, source, size):
        row = self.db.execute("""SELECT source,sha256,length(payload),created,expires
            FROM items WHERE kind='pcm' AND key=?""", (key,)).fetchone()
        if row is None:
            return None
        now = _now()
        if not row[3] <= now < min(row[4], row[3]+self.retention):
            return None
        _require(row[0] == source and pin(row[1]) and row[2] == size)
        pcm, = self.db.execute("SELECT payload FROM items WHERE kind='pcm' AND key=?", (key,)).fetchone()
        _require(_sha(pcm) == row[1])
        return pcm

    def put(self, kind, key, source, payload, *, grant_expiry):
        _require(kind in ("pcm", "manifest") and pin(key) and pin(source)
                 and isinstance(payload, bytes) and 0 < len(payload) <= MAX_BYTES)
        now = _now()
        _require(integer(grant_expiry, now+1))
        _prune(self.db, now, self.retention)
        sha = _sha(payload)
        existing = self.db.execute("SELECT source,sha256,length(payload) FROM items WHERE kind=? AND key=?",
                                   (kind, key)).fetchone()
        if existing:
            _require(existing == (source, sha, len(payload)))
            saved, = self.db.execute("SELECT payload FROM items WHERE kind=? AND key=?", (kind, key)).fetchone()
            _require(_sha(saved) == sha)
            self.db.execute("UPDATE items SET expires=min(expires,?) WHERE kind=? AND key=?",
                            (grant_expiry, kind, key))
            return
        self.db.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?)",
                        (kind, key, source, now, min(now+self.retention,grant_expiry), sha, payload))
        # Oldest expiry first; no refresh of an existing entry's retention.
        count, size = self.db.execute("SELECT count(*),coalesce(sum(length(payload)),0) FROM items").fetchone()
        while count > MAX_ITEMS or size > MAX_BYTES:
            k, item, length = self.db.execute("""SELECT kind,key,length(payload) FROM items
                ORDER BY expires,created,kind,key LIMIT 1""").fetchone()
            self.db.execute("DELETE FROM items WHERE kind=? AND key=?", (k, item))
            count -= 1
            size -= length


@contextmanager
def _open_cache(directory, retention):
    _require(integer(retention, 1, MAX_RETENTION))
    with _database(directory) as db:
        yield _Cache(db, retention)


def read_cached_batch_manifest(directory, *, manifest_sha256):
    """Retrieve pinned reference metadata only; never returns cached PCM.

    Expired manifests are unavailable. This is not live rights revalidation;
    prepare_research_batch must still run before any audio access.
    """
    _require(pin(manifest_sha256))
    with _database(directory) as db:
        now = _now()
        row = db.execute("""SELECT source,sha256,length(payload) FROM items
            WHERE kind='manifest' AND key=? AND created<=? AND expires>?""",
                         (manifest_sha256, now, now)).fetchone()
        if row is None:
            return None
        _require(pin(row[0]) and row[1] == manifest_sha256 and 0 < row[2] <= 1024**2)
        payload, = db.execute("SELECT payload FROM items WHERE kind='manifest' AND key=?",
                              (manifest_sha256,)).fetchone()
        _require(_sha(payload) == manifest_sha256)
        doc = json.loads(payload)
        _require(doc.get("schema") == "tunemoves.research-prepared-batch.v1"
                 and doc.get("source_manifest_sha256") == row[0]
                 and doc.get("live_revalidation_required") is True
                 and doc.get("training_authorized") is False)
        return payload


def purge_research_cache(directory, *, source_manifest_sha256=None, expired_only=False):
    """Delete expired, one-source, or all private derivatives; no data returned.

    Run periodically for physical retention cleanup and on known revocation.
    SQLite secure_delete is enabled, but is not filesystem secure erasure.
    """
    _require(type(expired_only) is bool and
             (source_manifest_sha256 is None or pin(source_manifest_sha256)))
    with _database(directory) as db:
        clauses, values = [], []
        if source_manifest_sha256 is not None:
            clauses.append("source=?")
            values.append(source_manifest_sha256)
        if expired_only:
            now = _now()
            clauses.append("(expires<=? OR created>?)")
            values.extend((now, now))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return db.execute("DELETE FROM items" + where, values).rowcount
