"""On-disk local generation history, independent of project state."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import UTC, datetime
import errno
import logging
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from platformdirs import user_state_path

from tunemoves.core.takes import inspect_take
from tunemoves.platform.process import ProcessCancelled, ProcessTimeout

log = logging.getLogger(__name__)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, backend TEXT NOT NULL, model TEXT NOT NULL,
    output TEXT NOT NULL, output_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('running','complete','failed','cancelled','interrupted')),
    started TEXT NOT NULL, finished TEXT, detail TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS running_output ON jobs(output_key) WHERE state='running';
CREATE INDEX IF NOT EXISTS job_recent ON jobs(started DESC);
"""
_SHOW = "id, backend, model, output, state, started, finished, detail"


def default_history() -> JobHistory:
    override = os.getenv("TUNEMOVES_JOB_DB")
    path = (Path(override).expanduser() if override
            else user_state_path("TuneMoves", appauthor=False) / "generation.sqlite3")
    return JobHistory(path)


def _time():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@contextmanager
def _lease(path):
    """Use an OS-owned lock, not PID or timer heuristics."""
    with path.open("a+b", buffering=0) as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                yield False
                return
        else:
            import fcntl

            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        yield True


class JobHistory:
    def __init__(self, path):
        self.path = Path(path).absolute()

    @contextmanager
    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with closing(sqlite3.connect(self.path, timeout=5, autocommit=True)) as db:
                db.row_factory = sqlite3.Row
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in {0, 1}:
                    raise ValueError("This generation history was created by a newer TuneMoves.")
                if version == 0:
                    db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nPRAGMA user_version=1; COMMIT;")
                yield db
        except sqlite3.IntegrityError:
            raise
        except sqlite3.Error as error:
            raise RuntimeError("The local generation history could not be opened or updated.") from error

    def _lease_path(self, job_id):
        if UUID(job_id).hex != job_id:
            raise ValueError("Invalid local generation job ID.")
        return self.path.with_name(f"{self.path.name}.{job_id}.lease")

    def _finish(self, job_id, state, detail=None):
        try:
            with self._db() as db:
                cursor = db.execute(
                    "UPDATE jobs SET state=?, finished=?, detail=? WHERE id=? AND state='running'",
                    (state, _time(), detail, job_id),
                )
                return bool(cursor.rowcount)
        except (RuntimeError, OSError):
            # Receipt publication is independent; a later reload can reconcile it.
            log.warning("Could not update generation history; the take itself is not changed.")
            return False

    def _insert(self, job_id, output, backend, model):
        with self._db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,'running',?,NULL,NULL)",
                       (job_id, backend, model, str(output), os.path.normcase(str(output)), _time()))

    @contextmanager
    def record(self, output, *, backend, model):
        path = Path(output).absolute()
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Choose a new take directory: {path}")
        output = path.resolve()
        job_id = uuid4().hex
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lease = self._lease_path(job_id)
        try:
            with _lease(lease) as acquired:
                if not acquired:
                    raise RuntimeError("Could not reserve the local generation job.")
                try:
                    self._insert(job_id, output, backend, model)
                except sqlite3.IntegrityError as error:
                    if not self._recover_output(output):
                        raise RuntimeError("A local job already owns this take folder.") from error
                    try:
                        self._insert(job_id, output, backend, model)
                    except sqlite3.IntegrityError as retry:
                        raise RuntimeError("A local job already owns this take folder.") from retry
                try:
                    yield job_id
                except (ProcessCancelled, KeyboardInterrupt):
                    self._finish(job_id, "cancelled", "Cancelled before completion")
                    raise
                except ProcessTimeout:
                    self._finish(job_id, "failed", "Worker timed out")
                    raise
                except Exception:
                    self._finish(job_id, "failed", "Generation did not complete")
                    raise
                else:
                    self._finish(job_id, "complete")
        finally:
            self._unlink(lease)

    @staticmethod
    def _unlink(lease):
        try:
            lease.unlink(missing_ok=True)
        except OSError:
            pass

    def _recover_output(self, output):
        with self._db() as db:
            row = db.execute(f"SELECT {_SHOW} FROM jobs WHERE state='running' AND output_key=?",
                             (os.path.normcase(str(output)),)).fetchone()
        if row is None:
            return not output.exists() and not output.is_symlink()
        return self._recover(row) == "interrupted" and not output.exists() and not output.is_symlink()

    def _recover(self, row):
        lease = self._lease_path(row["id"])
        with _lease(lease) as acquired:
            if not acquired:
                return None
            with self._db() as db:
                current = db.execute("SELECT state FROM jobs WHERE id=?", (row["id"],)).fetchone()
            if current is None or current["state"] != "running":
                state = None
            else:
                try:
                    self.verified_receipt(row)
                except PermissionError:
                    # A temporarily inaccessible volume does not prove the take is absent.
                    state = None
                except (OSError, ValueError, RuntimeError):
                    state = "interrupted" if self._finish(
                        row["id"], "interrupted", "No matching committed take") else None
                else:
                    state = "complete" if self._finish(row["id"], "complete", "Recovered verified take") else None
        self._unlink(lease)
        return state

    def recent(self, *, limit=50, offset=0, recover=True) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("History limit must be between 1 and 100.")
        if type(offset) is not int or not 0 <= offset <= 2**31 - 1:
            raise ValueError("History offset must be a nonnegative integer.")
        if not self.path.is_file():
            return []
        with self._db() as db:
            pending = db.execute(
                f"SELECT {_SHOW} FROM jobs WHERE state='running' ORDER BY started DESC LIMIT 100"
            ).fetchall() if recover else ()
        for row in pending:
            self._recover(row)
        with self._db() as db:
            return [dict(row) for row in db.execute(
                f"SELECT {_SHOW} FROM jobs ORDER BY started DESC, rowid DESC LIMIT ? OFFSET ?", (limit, offset)
            )]

    @staticmethod
    def verified_receipt(row) -> Path:
        folder = Path(row["output"])
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError("The generated take folder has moved or become a link.")
        receipt = folder / "take.json"
        take = inspect_take(receipt)
        if (take.job_id != row["id"] or take.origin["backend"] != row["backend"]
                or take.origin["model"] != row["model"]):
            raise ValueError("The take receipt does not belong to that generation job.")
        return receipt
