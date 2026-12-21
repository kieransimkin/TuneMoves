"""The timeline can reveal an exact native automation point without editing it."""
import json
from threading import Event
import time

import pytest

from test_mix_timeline import mixer
from tunemoves.cli import main as cli
from tunemoves.core import TempoChange, save_project
from tunemoves.core.mix_routing import StereoStrip
from tunemoves.desktop.controller import ProjectController


def envelope(controller, curve_id, tick, **changes):
    return {
        "request_id": "inspect-point", "project_id": controller.project.id, "session_id": controller.generation,
        "expected_revision": controller.session.revision,
        "command": {"type": "open_mix_automation", "curve_id": curve_id, "tick": tick},
        **changes,
    }


def dispatch(controller, editor, payload):
    return controller.dispatch(json.dumps(payload), automation_editor=editor)["status"]


def test_native_request_opens_only_a_current_curve_and_tick_without_editing():
    session, track, bus = mixer()
    controller = ProjectController(session.project)
    curve_id = f"send:{track}:{bus}:gain"
    before = controller.project.to_dict()
    opened = []
    def editor(curve, tick):
        return opened.append((curve, tick))
    assert dispatch(controller, editor, envelope(controller, curve_id, 3)) == {
        "request_id": "inspect-point", "ok": True, "message": "Automation editor closed.",
    }
    assert opened == [(curve_id, 3)] and controller.project.to_dict() == before
    assert not controller.session.can_undo


@pytest.mark.parametrize("kind", ("revision", "revision-type", "project", "generation", "unknown", "tick",
                                 "tick-type", "native-unavailable", "extra-field"))
def test_invalid_bridge_requests_never_reach_native_editor(kind):
    session, track, bus = mixer()
    controller = ProjectController(session.project)
    curve_id = f"send:{track}:{bus}:gain"
    payload = envelope(controller, curve_id, 3)
    def editor(*_):
        return pytest.fail("Invalid automation editor request reached the native UI")
    if kind == "revision":
        payload["expected_revision"] -= 1
    elif kind == "revision-type":
        payload["expected_revision"] = True
    elif kind == "project":
        payload["project_id"] = "wrong"
    elif kind == "generation":
        payload["session_id"] = "wrong"
    elif kind == "unknown":
        payload["command"]["curve_id"] = "master:balance"
    elif kind == "tick":
        payload["command"]["tick"] = 4
    elif kind == "tick-type":
        payload["command"]["tick"] = True
    elif kind == "native-unavailable":
        editor = None
    else:
        payload["command"]["file"] = "a URI is not a curve id"
    status = dispatch(controller, editor, payload)
    assert not status["ok"] and status["request_id"] == "inspect-point"
    assert controller.project.to_dict() == session.project.to_dict()


def test_deleted_send_and_stale_point_no_longer_open_even_with_fresh_envelope():
    session, track, bus = mixer()
    controller = ProjectController(session.project)
    curve_id = f"send:{track}:{bus}:gain"
    stale = envelope(controller, curve_id, 3)
    controller.apply({"type": "set_mix_automation", "target": "send", "parameter": "gain",
                      "track_id": track, "bus_id": bus, "points": [{"tick": 1, "value": 0}]})
    def denied(*_):
        return pytest.fail("Deleted point must not open the editor")
    assert not dispatch(controller, denied, stale)["ok"]
    assert not dispatch(controller, denied, envelope(controller, curve_id, 3))["ok"]
    controller.apply({"type": "set_track_strip", "track_id": track, "strip": {"sends": []}})
    assert not dispatch(controller, denied, envelope(controller, curve_id, 1))["ok"]


def test_ui_action_is_not_an_executable_cli_project_command(tmp_path):
    session, _, _ = mixer()
    path = save_project(session.project, tmp_path / "score.json")
    before = path.read_bytes()
    command = tmp_path / "command.json"
    command.write_text(json.dumps({"type": "open_mix_automation", "curve_id": "master:gain", "tick": 480}),
                       encoding="utf-8")
    output = tmp_path / "must-not-exist.json"
    assert cli(["edit", str(path), "--commands", str(command), "-o", str(output)]) != 0
    assert not output.exists() and path.read_bytes() == before


def test_real_qt_timeline_reveals_exact_colliding_tick_apply_refresh_undo_and_cancel(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mix_automation import MixAutomationDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, track, bus = mixer()
    project = session.project
    project.tempo_changes = [TempoChange(0, 1000)]
    assert project.tempo_map.to_samples(1, project.sample_rate) == project.tempo_map.to_samples(3, project.sample_rate)
    original = save_project(project, tmp_path / "editor.json")
    original_bytes = original.read_bytes()
    curve_id = f"send:{track}:{bus}:gain"
    purpose = "cancel"
    observed = []

    def run_dialog(dialog):
        try:
            observed.append(dialog.target.currentData())
            assert dialog.target.currentData() == ("send", "gain", track, bus)
            assert dialog.table.item(0, 0).text() == "1"
            assert dialog.table.item(dialog.table.currentRow(), 0).text() == "3"
            assert dialog.table.currentColumn() == 1
            assert not dialog.dirty
            if purpose == "cancel":
                dialog.table.item(1, 1).setText("-27")
                assert dialog.dirty
            elif purpose == "apply":
                dialog.table.item(1, 1).setText("-9")
                dialog.apply_button.click()
                assert "Curve applied." in dialog.notice.text()
            return dialog.done(0)
        except BaseException as error:
            observed.append(error)
            return dialog.done(0)

    monkeypatch.setattr(MixAutomationDialog, "exec", run_dialog)

    def exercise(_):
        nonlocal purpose
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def js(script):
            done, values = Event(), []
            def receive(result):
                values.append(result)
                done.set()
            window.page.runJavaScript(script, receive)
            end = time.monotonic() + 6
            while not done.is_set():
                assert time.monotonic() < end
                QTest.qWait(20)
            return values[0]

        def wait(script):
            end = time.monotonic() + 8
            while not js(script):
                assert time.monotonic() < end, (script, observed)
                QTest.qWait(25)

        try:
            wait("!!document.querySelector('.tm-mix-automation select')")
            js("""(() => {const s=document.querySelector('.tm-mix-automation select');
              Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(s, %s);
              s.dispatchEvent(new Event('change',{bubbles:true})); return true;})()""" % json.dumps(curve_id))
            wait("!!document.querySelector('.tm-automation-readout output')")
            assert "tick 1" in js("document.querySelector('.tm-automation-readout output').textContent")
            js("""document.querySelector('[aria-label="Inspect authored automation points"]').dispatchEvent(
              new KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true})); true""")
            wait("document.querySelector('.tm-automation-readout output').textContent.includes('tick 3')")
            click = """(() => {
              const button = [...document.querySelectorAll('.tm-automation-readout button')].find(b=>b.textContent.startsWith('Edit selected point'));
              button.click(); return true; })()"""
            js(click)
            wait("document.querySelector('.notice').textContent.includes('Automation editor closed.')")
            assert observed == [("send", "gain", track, bus)]
            assert window.controller.project.revision == project.revision and not window.controller.session.can_undo
            purpose = "apply"
            js(click)
            wait("document.querySelector('.tm-automation-readout output').textContent.includes('-9 dB')")
            assert observed == [("send", "gain", track, bus)] * 2
            updated = window.controller.project
            assert updated.revision == project.revision + 1
            strip = StereoStrip.from_track(updated.tracks[0])
            assert strip.sends[0].gain_db == -8
            assert [(p.tick, p.gain_db) for p in strip.sends[0].keyframes] == [(1, -6), (3, -9)]
            assert window.undo_action.isEnabled()
            undo, = [a for a in window.findChildren(QAction) if a.text().replace("&", "") == "Undo"]
            undo.trigger()
            wait("document.querySelector('.tm-automation-readout output').textContent.includes('0 dB')")
            restored = window.controller.project
            original_dict, restored_dict = project.to_dict(), restored.to_dict()
            assert restored_dict | {"revision": project.revision} == original_dict
            assert original_bytes == original.read_bytes()
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
