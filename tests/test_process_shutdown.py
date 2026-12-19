"""Regression for unnecessary post-exit killpg escalation observed on macOS CI."""

import os
import signal

import pytest

import tunemoves.platform.process as process


class ExitedChild:
    pid = 12_345

    def poll(self):
        return -signal.SIGTERM

    def wait(self, timeout):
        return self.poll()


class OutputReader:
    def __init__(self, alive):
        self.alive = alive

    def join(self, timeout):
        pass

    def is_alive(self):
        return self.alive


@pytest.mark.skipif(os.name != "posix", reason="POSIX owned process-group teardown")
def test_no_sigkill_after_leader_and_inherited_output_have_exited(monkeypatch):
    signals = []

    def killpg(pid, sig):
        assert pid == ExitedChild.pid
        signals.append(sig)
        if sig == signal.SIGKILL:
            raise PermissionError("macOS post-exit group signal EPERM")

    monkeypatch.setattr(process.os, "killpg", killpg)
    process._stop_owned(ExitedChild(), output_reader=OutputReader(False))
    assert signals == [signal.SIGTERM]


@pytest.mark.skipif(os.name != "posix", reason="POSIX owned process-group teardown")
@pytest.mark.parametrize("denied_signal", [signal.SIGTERM, getattr(signal, "SIGKILL", 9)])
def test_genuine_denied_stop_or_required_escalation_is_not_hidden(monkeypatch, denied_signal):
    def killpg(pid, sig):
        if sig == denied_signal:
            raise PermissionError("necessary owned-process termination denied")

    monkeypatch.setattr(process.os, "killpg", killpg)
    with pytest.raises(PermissionError, match="termination denied"):
        process._stop_owned(ExitedChild(), output_reader=OutputReader(True))
