"""Bounded local subprocess execution with owned-child timeout cleanup.

Commands are argument arrays and never pass through a shell. The output reader
continuously drains both streams while retaining only their bounded final tail.
This helper is for local command-line workers, not a plugin security sandbox.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import math
import os
from pathlib import Path
import signal
import subprocess
import threading
import time


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    output_tail: str
    elapsed_seconds: float


class ProcessTimeout(TimeoutError):
    """The owned command exceeded its deadline and was stopped."""

    def __init__(self, timeout_seconds: float, output_tail: str):
        self.timeout_seconds = timeout_seconds
        self.output_tail = output_tail
        super().__init__(f"Local process exceeded {timeout_seconds:g} seconds.\n{output_tail}")


class ProcessCancelled(RuntimeError):
    """Cancellation stopped the owned child tree before returning to the caller."""


def _stop_owned(process: subprocess.Popen, *, output_reader: threading.Thread | None = None) -> None:
    """Stop this child/group only; never kill by application name or discovered PID."""
    if os.name == "posix":
        # start_new_session=True made this child's PID its private process-group ID.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=0.75)
        except subprocess.TimeoutExpired:
            pass
        if process.poll() is not None and output_reader is not None:
            # Do not signal a group after its leader and inherited-output
            # writers have exited. macOS can return EPERM for that unnecessary
            # second signal. A live writer still requires escalation below;
            # genuine permission failures are never broadly suppressed.
            output_reader.join(timeout=0.2)
            if not output_reader.is_alive():
                return
        # A child may have exited while a descendant still holds stdout/files.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        # Windows taskkill /T targets the exact child tree we just created.
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=5, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run_process(command: Sequence[str | Path], *, cwd: str | Path,
                env: Mapping[str, str] | None = None, timeout_seconds: float = 300,
                tail_bytes: int = 16_384,
                cancelled: Callable[[], bool] | None = None) -> ProcessResult:
    """Run one local worker with a deadline and a bounded UTF-8 diagnostic tail."""
    if (isinstance(command, (str, bytes)) or not command
            or any(not isinstance(item, (str, Path)) for item in command)):
        raise ValueError("Command must be a non-empty argument sequence.")
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        raise ValueError("Process timeout must be finite and positive.")
    if type(tail_bytes) is not int or not 1 <= tail_bytes <= 1_048_576:
        raise ValueError("Diagnostic tail must be between 1 byte and 1 MiB.")
    if cancelled is not None and not callable(cancelled):
        raise ValueError("cancelled must be a callable or None.")
    if cancelled is not None and cancelled():
        raise ProcessCancelled("Local process cancelled before starting.")
    options = {"start_new_session": True} if os.name == "posix" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    }
    started = time.monotonic()
    process = subprocess.Popen(
        [str(item) for item in command], cwd=str(cwd),
        env=dict(env) if env is not None else None,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        shell=False, bufsize=0, **options,
    )
    tail = bytearray()
    lock = threading.Lock()

    def drain() -> None:
        try:
            while chunk := process.stdout.read(8192):
                with lock:
                    tail.extend(chunk)
                    if len(tail) > tail_bytes:
                        del tail[:-tail_bytes]
        except (OSError, ValueError):
            # Closing a pipe during bounded teardown may end this reader.
            return

    reader = threading.Thread(target=drain, name="tunemoves-process-output", daemon=True)
    reader.start()
    timed_out = False
    try:
        try:
            while process.poll() is None:
                if cancelled is not None and cancelled():
                    raise ProcessCancelled("Local process cancelled; owned worker stopped.")
                remaining = timeout_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout_seconds)
                try:
                    process.wait(timeout=min(remaining, 0.05))
                except subprocess.TimeoutExpired:
                    continue
        except subprocess.TimeoutExpired:
            timed_out = True
            _stop_owned(process, output_reader=reader)
        except BaseException:
            _stop_owned(process, output_reader=reader)
            raise
    finally:
        reader.join(timeout=1)
        if reader.is_alive():
            _stop_owned(process, output_reader=reader)
            reader.join(timeout=1)
        process.stdout.close()
    with lock:
        output = bytes(tail).decode("utf-8", errors="replace")
    if timed_out:
        raise ProcessTimeout(timeout_seconds, output)
    return ProcessResult(process.returncode, output, time.monotonic() - started)
