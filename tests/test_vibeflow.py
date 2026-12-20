"""Completion must never advertise a partial job or a private take receipt."""
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
import sys
import wave

import pytest

from test_generated_take import take as take_fixture
from tunemoves.integrations import vibeflow


take = take_fixture


class Service:
    def __init__(self):
        self.asset_interested = Event()
        self.asset_interested.set()
        self.files = []

    def publish_file(self, path, **metadata):
        self.files.append((path, metadata))
        return True


@pytest.mark.parametrize("desktop", [False, True])
def test_registration_and_tray_launch_are_separate(monkeypatch, desktop):
    calls = []

    class Socket:
        def __init__(self, *, producer):
            calls.append(("register", producer))
            self.started = False

        def start(self):
            self.started = True

        def close(self):
            calls.append("close")

    def monitor(directory):
        calls.append(("tray", directory))
        return SimpleNamespace(start=lambda: "monitor")

    Socket.directory = "registry"
    monkeypatch.setitem(sys.modules, "danceflow_vibeflow",
                        SimpleNamespace(__path__=[]))
    monkeypatch.setitem(sys.modules, "danceflow_vibeflow.moves",
                        SimpleNamespace(MovesService=Socket))
    monkeypatch.setitem(sys.modules, "danceflow_vibeflow.moves_supervisor",
                        SimpleNamespace(TrayMonitor=monitor))
    # Old controls must not silence this producer.
    monkeypatch.setenv("VIBEFLOW_MOVES", "0")
    with vibeflow.producer(desktop=desktop) as socket:
        assert socket.started
    expected = [("register", "TuneMoves")]
    if desktop:
        expected.append(("tray", "registry"))
    assert calls == [*expected, "close"]


@pytest.mark.parametrize("damage", [None, "truncated", "cancelled", "wrong-layout"])
def test_publish_only_fully_readable_pcm(tmp_path, damage):
    path = tmp_path / "render.wav"
    with wave.open(str(path), "wb") as target:
        target.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        target.writeframes(b"\x01\x00\x02\x00" * 400)
    if damage == "truncated":
        path.write_bytes(path.read_bytes()[:-8])
    service = Service()
    assert vibeflow.publish_audio(
        service, path, frames=400, sample_rate=48000,
        channels=1 if damage == "wrong-layout" else 2,
        kind="audio-render", cancelled=lambda: damage == "cancelled",
    ) == (damage is None)
    assert service.files == ([(path, dict(kind="audio-render", stage="final", name=None))]
                             if damage is None else [])


def test_render_failure_emits_nothing_and_keeps_exception(monkeypatch):
    service = Service()

    @contextmanager
    def producer(*, desktop):
        assert not desktop
        yield service

    def fail():
        raise RuntimeError("render cancelled")

    monkeypatch.setattr(vibeflow, "producer", producer)
    with pytest.raises(RuntimeError, match="cancelled"):
        vibeflow.run_render(fail, desktop=False)
    assert not service.files


def test_cli_take_wrapper_transfers_only_verified_wav(monkeypatch, take):
    receipt, audio, _ = take
    service = Service()

    @contextmanager
    def producer(*, desktop):
        assert not desktop
        yield service

    monkeypatch.setattr(vibeflow, "producer", producer)
    report = {"receipt_path": str(receipt), "request": "PRIVATE"}
    assert vibeflow.run_take(lambda: report) is report
    assert service.files == [(audio, dict(kind="generated-audio", stage="final",
                                         name="Braided Rhodes.wav"))]
    audio.write_bytes(b"not the reported audio")
    vibeflow.run_take(lambda: report)
    assert len(service.files) == 1


def test_real_vibeflow_receiver_archives_cli_render(monkeypatch, take, tmp_path, capsys):
    pytest.importorskip("danceflow_vibeflow.moves")
    from danceflow_vibeflow import moves, moves_supervisor
    from danceflow_vibeflow.moves_receiver import History, Receiver

    from tunemoves.cli import main
    from tunemoves.core import new_project, save_project
    from tunemoves.core.commands import ProjectSession
    from tunemoves.core.takes import inspect_take

    def no_desktop(*args, **kwargs):
        pytest.fail("headless CLI must not launch the tray")

    ipc = tmp_path / "ipc"
    monkeypatch.setattr(moves, "registry_dir", lambda: ipc)
    monkeypatch.setattr(moves_supervisor, "TrayMonitor", no_desktop)
    receipt, _, _ = take
    session = ProjectSession(new_project("Transport smoke"))
    project = session.apply(inspect_take(receipt).import_command(), expected_revision=0)
    project_path = save_project(project, tmp_path / "smoke.tunemoves.json")
    history = History(tmp_path / "history")
    receiver = Receiver(history, ipc, interval=0.1)
    receiver.start()
    try:
        wav_path = tmp_path / "Transport smoke.wav"
        assert main(["render", str(project_path), str(wav_path), "--tail", "0"]) == 0
        assert "Transport smoke.wav" in capsys.readouterr().out
        asset, = history.assets.recent()
        assert asset.metadata["producer"] == "TuneMoves"
        assert asset.metadata["kind"] == "audio-render"
        assert asset.metadata["stage"] == "final"
        assert asset.path.read_bytes() == wav_path.read_bytes()
        assert not list(ipc.glob("*TuneMoves*.json"))
    finally:
        receiver.close()
