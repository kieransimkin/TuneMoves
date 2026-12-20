"""Nonblocking, process-owned local file lease released on close or process exit."""
from contextlib import contextmanager
import errno
import os


@contextmanager
def file_lease(path):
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
