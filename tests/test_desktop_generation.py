"""Validate local generation dispatch and native project-identity guards."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_generated_take import take as take_fixture
from tunemoves.core import load_project, new_project, save_project
from tunemoves.core.takes import inspect_take
from tunemoves.desktop import generation
from tunemoves.desktop.generation import GeneratedDesktopTake, GenerationJob
from tunemoves.integrations.local_music import MusicRequest
from tunemoves.integrations.stable_music import StableAudioRequest


take = take_fixture

@pytest.mark.parametrize("request_type", [MusicRequest, StableAudioRequest])
def test_job_dispatch_reverifies_receipt(take, tmp_path, monkeypatch, request_type):
    receipt, _, _ = take
    called = []

    def backend(request, output, **options):
        called.append((request, output, options))
        return {"receipt_path": str(receipt)}

    monkeypatch.setattr(generation, "generate_local_music", backend)
    monkeypatch.setattr(generation, "generate_stable_audio", backend)
    request = request_type("A music fixture")
    target = tmp_path / "new"
    job = GenerationJob(request, Path(__file__), tmp_path, target, 0)
    job.validate()
    result = job.run()
    assert called[0][0] is request and called[0][1] == target
    directory_arg = "ace_root" if request_type is MusicRequest else "model_cache"
    assert called[0][2][directory_arg] == tmp_path
    assert result.receipt == receipt and result.take.origin["effective_seed"] == 19
    target.mkdir()
    with pytest.raises(FileExistsError):
        job.validate()


@pytest.mark.parametrize("change", ["none", "edit", "reopen", "cancel", "save-only"])
def test_native_generation_places_only_into_current_project(take, tmp_path, monkeypatch, change):
    from threading import Event

    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.generation_dialog import GenerationDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["desktop-generation-test"])
    project = save_project(new_project("Native generation"), tmp_path / "song.tunemoves.json")
    before = project.read_bytes()
    receipt, _, _ = take
    ready_take = GeneratedDesktopTake(receipt, inspect_take(receipt))
    begin, finish = Event(), Event()

    def render(*, cancelled):
        begin.set()
        assert finish.wait(10)
        assert cancelled() is (change == "cancel")
        return ready_take

    def open_dialog(dialog):
        dialog.job = SimpleNamespace(run=render, output=receipt.parent,
                                     start_tick=None if change == "save-only" else 960)
        return 1

    monkeypatch.setattr(GenerationDialog, "exec", open_dialog)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            window.generate_action.trigger()
            assert begin.wait(10)
            assert not window.render_action.isEnabled()
            assert not window.generate_action.isEnabled()
            assert window.cancel_generation_action.isEnabled()
            if change == "edit":
                window.edit({"type": "add_track", "name": "Authored since queueing"})
            elif change == "reopen":
                old_id = window.controller.generation
                window.read_project(project)
                assert old_id != window.controller.generation and window.controller.project.revision == 0
            elif change == "cancel":
                window.cancel_generation_action.trigger()
            finish.set()
            window.job.result(timeout=10)
            window.poll_render()
            assert window.generate_action.isEnabled() and window.render_action.isEnabled()
            assert window.import_last_action.isEnabled() and window.last_take == receipt
            tracks = window.controller.project.tracks
            if change == "none":
                assert len(tracks) == 1 and tracks[0].metadata["generated_take"]["effective_seed"] == 19
                assert tracks[0].metadata["audio_clips"][0]["start_tick"] == 960
                window.edit({"type": "undo"})
                assert not window.controller.project.tracks
            elif change == "edit":
                assert [track.name for track in tracks] == ["Authored since queueing"]
                assert "not placed" in window.statusBar().currentMessage()
            else:
                assert not tracks
            assert project.read_bytes() == before and load_project(project).revision == 0
        finally:
            finish.set()
            if window.job is not None:
                window.pool.shutdown(wait=True, cancel_futures=True)
                window.job = None
            window.controller.open(project)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(project)]) == 0
