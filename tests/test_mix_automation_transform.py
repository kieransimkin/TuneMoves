"""Retime or remove an exact timeline keyframe via native drafts."""
import json
from threading import Event
import time

import pytest

from test_mix_timeline import mixer
from test_mix_timeline_editor import envelope
from tunemoves.cli import main as cli
from tunemoves.core import TempoChange, save_project
from tunemoves.core.mix_routing import StereoStrip
from tunemoves.desktop.controller import ProjectController


def ask(controller, curve, source, *, move_to=None):
    command = {"type": "draft_remove_mix_automation_point" if move_to is None else "draft_move_mix_automation_point",
               "curve_id": curve, "tick": source}
    if move_to is not None:
        command["destination_tick"] = move_to
    return envelope(controller, curve, source, command=command)


def call(controller, payload, callback):
    return controller.dispatch(json.dumps(payload), automation_transform=callback)["status"]


def test_exact_tick_remove_and_move_to_same_sample_never_apply_directly():
    session, track, bus = mixer()
    source = session.project
    source.tempo_changes = [TempoChange(0, 1000)]
    controller = ProjectController(source)
    curve = f"send:{track}:{bus}:gain"
    assert len({source.tempo_map.to_samples(tick, source.sample_rate) for tick in (0, 1, 3)}) == 1
    drafts = []

    def collect(*args):
        drafts.append(args)

    assert call(controller, ask(controller, curve, 3, move_to=0), collect)["ok"]
    assert call(controller, ask(controller, curve, 1), collect)["ok"]
    assert drafts == [(curve, 3, 0), (curve, 1, None)]
    assert not controller.session.can_undo and controller.project.to_dict() == source.to_dict()


@pytest.mark.parametrize("kind", ("same", "collision", "outside", "type", "deleted", "stale",
                                 "reopened", "no-native", "bad-shape"))
def test_invalid_transform_never_reaches_the_native_editor(kind):
    session, track, bus = mixer()
    controller = ProjectController(session.project)
    curve = f"send:{track}:{bus}:gain"
    payload = ask(controller, curve, 3, move_to=4)

    def denied(*_):
        pytest.fail("An invalid keyframe draft opened a native editor")

    editor = denied
    if kind == "same":
        payload["command"]["destination_tick"] = 3
    elif kind == "collision":
        payload["command"]["destination_tick"] = 1
    elif kind == "outside":
        payload["command"]["destination_tick"] = 10**11
    elif kind == "type":
        payload["command"]["destination_tick"] = True
    elif kind == "deleted":
        controller.apply({"type": "set_track_strip", "track_id": track, "strip": {"sends": []}})
        payload = ask(controller, curve, 3)
    elif kind == "stale":
        controller.apply({"type": "rename_track", "track_id": track, "name": "Newer"})
    elif kind == "reopened":
        controller.replace(controller.project)
    elif kind == "no-native":
        editor = None
    else:
        del payload["command"]["destination_tick"]
    before = controller.project.to_dict()
    assert not call(controller, payload, editor)["ok"]
    assert controller.project.to_dict() == before


def test_cli_cannot_apply_the_desktop_draft_actions(tmp_path):
    session, track, bus = mixer()
    controller = ProjectController(session.project)
    source = save_project(session.project, tmp_path / "original.json")
    old = source.read_bytes()
    target = tmp_path / "not-created.json"
    command = tmp_path / "edits.json"
    for move_to in (None, 4):
        data = ask(controller, f"send:{track}:{bus}:gain", 3, move_to=move_to)["command"]
        command.write_text(json.dumps(data), encoding="utf-8")
        assert cli(["edit", str(source), "--commands", str(command), "-o", str(target)]) != 0
        assert not target.exists() and source.read_bytes() == old


def test_real_qt_moves_retains_focus_removes_last_point_and_undoes_each(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mix_automation import MixAutomationDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, track, bus = mixer()
    project = session.project
    project.tempo_changes = [TempoChange(0, 1000)]
    original = save_project(project, tmp_path / "point-transfer.json")
    original_bytes = original.read_bytes()
    curve_id = f"send:{track}:{bus}:gain"
    purpose = "cancel-move"
    observed = []

    def run_dialog(dialog):
        try:
            assert dialog.target.currentData() == ("send", "gain", track, bus) and dialog.dirty
            rows = {(int(dialog.table.item(row, 0).text()), float(dialog.table.item(row, 1).text()))
                    for row in range(dialog.table.rowCount())}
            observed.append(rows)
            if purpose.endswith("move"):
                assert "move tick 3 to 0" in dialog.notice.text()
                assert rows == {(0, 0), (1, -6)}
            elif purpose == "remove-0":
                assert "remove tick 0" in dialog.notice.text() and rows == {(1, -6)}
            else:
                assert "remove tick 1" in dialog.notice.text() and not rows
            if not purpose.startswith("cancel"):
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
            done, results = Event(), []
            def receive(value):
                results.append(value)
                done.set()
            window.page.runJavaScript(script, receive)
            end = time.monotonic() + 6
            while not done.is_set():
                assert time.monotonic() < end
                QTest.qWait(25)
            return results[0]

        def wait(script):
            end = time.monotonic() + 8
            while not js(script):
                assert time.monotonic() < end, (script, observed)
                QTest.qWait(25)

        def press(prefix):
            js(f"""[...document.querySelectorAll('.tm-mix-automation button')]
              .find(b=>b.textContent.startsWith({json.dumps(prefix)})).click(); true""")

        def keyframes():
            strip = StereoStrip.from_track(window.controller.project.tracks[0])
            return [(p.tick, p.gain_db) for p in strip.sends[0].keyframes]

        def check_point(tick):
            wait(f"document.querySelector('.tm-automation-readout output').textContent.includes('tick {tick} ·')")

        try:
            wait("!!document.querySelector('.tm-mix-automation select')")
            js("""(() => {const s=document.querySelector('.tm-mix-automation select');
              Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(s, %s);
              s.dispatchEvent(new Event('change',{bubbles:true})); return true;})()""" % json.dumps(curve_id))
            check_point(1)
            js("""document.querySelector('[aria-label="Inspect authored automation points"]').dispatchEvent(
              new KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true})); true""")
            check_point(3)
            assert keyframes() == [(1, -6), (3, 0)]
            press("Draft move")
            wait("document.querySelector('.notice').textContent.includes('Automation editor closed.')")
            assert observed == [{(0, 0), (1, -6)}]
            assert not window.controller.session.can_undo and keyframes() == [(1, -6), (3, 0)]
            check_point(3)
            purpose = "apply-move"
            press("Draft move")
            check_point(0)
            assert keyframes() == [(0, 0), (1, -6)]
            assert window.controller.project.revision == project.revision + 1
            purpose = "remove-0"
            press("Draft removal")
            check_point(1)
            assert keyframes() == [(1, -6)]
            purpose = "remove-1"
            press("Draft removal")
            wait("document.querySelector('.tm-mix-automation').innerText.includes('no points yet')")
            assert not keyframes() and window.controller.project.revision == project.revision + 3
            assert len(observed) == 4 and all(isinstance(rows, set) for rows in observed)
            window.undo_action.trigger()
            assert keyframes() == [(1, -6)]
            window.undo_action.trigger()
            assert keyframes() == [(0, 0), (1, -6)]
            window.undo_action.trigger()
            assert keyframes() == [(1, -6), (3, 0)]
            assert (window.controller.project.to_dict() | {"revision": project.revision}) == project.to_dict()
            assert original.read_bytes() == original_bytes
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
