"""Exercise the native Qt panner without requiring an audio device."""
import os

import pytest

from tunemoves.core import create_demo_project
from tunemoves.core.spatial import Position, SpatialSettings
from tunemoves.desktop.controller import ProjectController


@pytest.fixture
def qt(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    widgets = pytest.importorskip("PySide6.QtWidgets")
    return widgets.QApplication.instance() or widgets.QApplication(["spatial-editor-test"])


def test_drag_motion_keyframes_and_single_undo(qt, monkeypatch, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from tunemoves.desktop.spatial_editor import SpatialEditor

    controller = ProjectController(create_demo_project())
    project = controller.project
    track = project.tracks[0]
    initial = SpatialSettings((Position(0, 0.123456789), Position(960, 30)), "near")
    dialog = SpatialEditor(track.name, initial, project.ticks_per_beat)
    dialog.show()
    qt.processEvents()
    assert dialog.settings() == initial
    assert not dialog.move_button.isEnabled() and not dialog.remove_button.isEnabled()
    monkeypatch.setattr(dialog, "request_tick", lambda *_: 480)
    QTest.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)
    assert [p.tick for p in dialog.settings().keyframes] == [0, 480, 960]
    center = dialog.map.rect().center()
    QTest.mouseClick(dialog.map, Qt.MouseButton.LeftButton, pos=QPoint(center.x() + 70, (dialog.map.height() + 1) // 2))
    assert dialog.settings().keyframes[1].azimuth == pytest.approx(90, abs=1)
    dialog.controls["elevation"].setValue(35)
    monkeypatch.setattr(dialog, "request_tick", lambda *_: 1440)
    QTest.mouseClick(dialog.move_button, Qt.MouseButton.LeftButton)
    assert [p.tick for p in dialog.settings().keyframes] == [0, 960, 1440]
    dialog.list.setCurrentRow(1)
    QTest.mouseClick(dialog.remove_button, Qt.MouseButton.LeftButton)
    settings = dialog.settings()
    assert settings.keyframes[0] == initial.keyframes[0]
    assert [(p.tick, p.elevation) for p in settings.keyframes] == [(0, 0), (1440, 35)]
    assert not controller.dirty
    dialog.accept()
    controller.apply({"type": "set_spatial", "track_id": track.id, "spatial": settings.to_dict()})
    assert controller.project.revision == project.revision + 1
    saved = controller.save(tmp_path / "motion.tunemoves.json")
    assert SpatialSettings.from_track(controller.project.tracks[0]) == settings
    controller.apply({"type": "undo"})
    assert "spatial" not in controller.project.tracks[0].metadata
    controller.open(saved)
    assert SpatialSettings.from_track(controller.project.tracks[0]) == settings


def test_cancel_keeps_original_settings_and_cannot_remove_tick_zero(qt):
    from PySide6.QtWidgets import QDialog

    from tunemoves.desktop.spatial_editor import SpatialEditor

    initial = SpatialSettings()
    dialog = SpatialEditor("Strings", initial, 480)
    dialog.remove_frame()
    dialog.move_frame()
    assert dialog.settings() == initial
    dialog.controls["spread"].setValue(12)
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert initial.keyframes[0].spread == 60


def test_desktop_spatial_actions_render_real_wavs(qt, monkeypatch, tmp_path):
    import struct

    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow

    from test_arrangement import session_with_clip, wav
    from test_spatial import chunks
    from tunemoves.core import save_project
    from tunemoves.desktop.app import main

    pytest.importorskip("PySide6.QtWebEngineWidgets")
    session, _ = session_with_clip(wav(tmp_path / "fixture.wav", [1000] * 480, rate=48000))
    project = save_project(session.project, tmp_path / "spatial project.tunemoves.json")
    export = tmp_path / "desktop 7.1.4.wav"
    monkeypatch.setenv("TUNEMOVES_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *_: ("7.1.4 immersive surround", True)))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_: (str(export), "")))

    def exercise(_):
        window, = [widget for widget in qt.topLevelWidgets() if isinstance(widget, QMainWindow) and widget.isVisible()]
        try:
            window.spatial_preview_action.trigger()
            preview = window.job.result(timeout=20)
            window.poll_render()
            assert window.last_render is preview and preview.channels == 2
            assert preview.spatial["channel_order"] == ["FL", "FR"]
            assert not window.job
            window.spatial_export_action.trigger()
            actual = window.job.result(timeout=20)
            window.poll_render()
            assert window.last_render is preview
            assert actual.path == export and actual.receipt_path.is_file()
            assert "Spatial export:" in window.statusBar().currentMessage()
            assert struct.unpack_from("<H", chunks(export)[b"fmt "], 2)[0] == 12
        finally:
            if window.job is not None:
                window.cancel_render()
                window.pool.shutdown(wait=True, cancel_futures=True)
                window.job = None
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(project)]) == 0


def test_motion_preview_uses_tempo_map_without_mutating_keyframes(qt):
    from tunemoves.core.timing import TempoChange, TempoMap
    from tunemoves.desktop.spatial_editor import SpatialEditor

    tempo = TempoMap([TempoChange(0, 500000), TempoChange(480, 1000000)])
    settings = SpatialSettings((Position(0, 170, 0), Position(960, -170, 60)))
    dialog = SpatialEditor("Orbit", settings, 480, tempo_map=tempo)
    dialog.motion.setValue(5000)
    assert "0.750 s" in dialog.motion_label.text()
    assert abs(dialog.map.position.azimuth) == pytest.approx(180)
    assert dialog.map.position.elevation == pytest.approx(30)
    assert dialog.map.preview_only
    assert dialog.settings() == settings
    dialog.show_frame(0)
    assert not dialog.map.preview_only
    assert dialog.map.position.azimuth == 170
