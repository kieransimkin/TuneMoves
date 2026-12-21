"""Draft a new curve point from an exact shared timeline tick, without writing it."""
import json
from math import log10
from pathlib import Path
from threading import Event
import time

from jsonschema import Draft202012Validator
import pytest

from test_mix_timeline import mixer
from test_mix_timeline_editor import dispatch, envelope
from tunemoves.core import ProjectSession, TempoChange, Track, new_project, save_project
from tunemoves.core.mix_routing import master_gain_points
from tunemoves.desktop.controller import ProjectController
from tunemoves.integrations.mix_timeline import automation_draft_value
from tunemoves.integrations.timeline import project_snapshot


def blank():
    project = new_project("Automation draft")
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(480, 1000000)]
    track = Track("Keys")
    track.add_note(60, 0, 1440)
    project.tracks = [track]
    session = ProjectSession(project)
    session.apply({"type": "set_track_strip", "track_id": track.id, "strip": {"balance": -0.2}}, session.revision)
    return session, track.id


def request(controller, curve, tick):
    return envelope(controller, curve, tick, command={"type": "draft_mix_automation_point",
                                                        "curve_id": curve, "tick": tick})


def draft(controller, payload, editor):
    return controller.dispatch(json.dumps(payload), automation_draft=editor)["status"]


def test_empty_targets_only_in_editing_snapshot_and_seed_from_base_state():
    session, track = blank()
    project = session.project
    assert "automation_targets" not in project_snapshot(project)
    snapshot = project_snapshot(project, editable=True)
    assert "automation" not in snapshot
    assert {item["id"] for item in snapshot["automation_targets"]} == {
        "master:gain", f"track:{track}:gain", f"track:{track}:balance",
    }
    assert not any(item["has_points"] for item in snapshot["automation_targets"])
    assert automation_draft_value(project, "master:gain", 300) == 0
    assert automation_draft_value(project, f"track:{track}:gain", 300) == 0
    assert automation_draft_value(project, f"track:{track}:balance", 300) == -0.2
    schema = Path(__file__).resolve().parents[1] / "schemas/timeline-snapshot.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(snapshot)


def test_draft_uses_sample_amplitude_interpolation_and_keeps_existing_ticks():
    session, track, _ = mixer()
    project = session.project
    # At 0.25 s (halfway to the first authored -20 dB point), start from unity,
    # average amplitude 1 and 0.1, then convert that value back to dB.
    assert automation_draft_value(project, "master:gain", 240) == pytest.approx(20 * log10(.55))
    # After the tempo change, tick 720 is halfway in sample time between
    # 480 and 960; the amplitude average is still .55, not -10 dB.
    assert automation_draft_value(project, "master:gain", 720) == pytest.approx(20 * log10(.55))
    assert automation_draft_value(project, "master:gain", 960) is None
    assert automation_draft_value(project, "master:gain", 980) == 0
    assert automation_draft_value(project, f"track:{track}:balance", 480) == pytest.approx(-.2 - .8 / 3)


def test_seeded_gain_insertion_leaves_sample_curve_equal_to_float_precision():
    from tunemoves.render.mix_routing import GainCurve

    session, _, _ = mixer()
    project = session.project
    value = automation_draft_value(project, "master:gain", 240)
    assert value is not None
    updated = session.apply({"type": "set_mix_automation", "target": "master", "parameter": "gain",
                             "points": [{"tick": 240, "value": value}, {"tick": 480, "value": -20},
                                        {"tick": 960, "value": 0}]}, session.revision)
    first = GainCurve(master_gain_points(project), project.tempo_map, project.sample_rate)
    second = GainCurve(master_gain_points(updated), updated.tempo_map, updated.sample_rate)
    assert max(abs(a - b) for a, b in zip(first.block(0, 75000), second.block(0, 75000), strict=True)) < 1e-12


def test_existing_point_can_open_at_curve_limit_without_adding_one(monkeypatch):
    from tunemoves.integrations import mix_timeline

    session, _, _ = mixer()
    monkeypatch.setattr(mix_timeline, "MAX_POINTS", 2)
    assert automation_draft_value(session.project, "master:gain", 480) is None
    with pytest.raises(ValueError, match="maximum number"):
        automation_draft_value(session.project, "master:gain", 481)


def test_native_draft_is_read_only_and_rejects_stale_removed_or_out_of_range_requests():
    session, track = blank()
    controller = ProjectController(session.project)
    original = controller.project.to_dict()
    opened = []

    def collect(*args):
        opened.append(args)

    result = draft(controller, request(controller, f"track:{track}:balance", 750), collect)
    assert result["ok"] and opened == [(f"track:{track}:balance", 750, -0.2)]
    assert controller.project.to_dict() == original and not controller.session.can_undo
    stale = request(controller, f"track:{track}:balance", 700)
    controller.apply({"type": "remove_track", "track_id": track})
    assert not draft(controller, stale, collect)["ok"]
    assert not draft(controller, request(controller, f"track:{track}:balance", 750), collect)["ok"]
    for tick in (True, -1, 10**10, 2**53):
        assert not draft(controller, request(controller, "master:gain", tick), collect)["ok"]
    assert not dispatch(controller, collect, request(controller, "master:gain", 750))["ok"]
    assert len(opened) == 1


def test_duplicate_bridge_tick_opens_existing_row_without_a_new_value():
    session, _, _ = mixer()
    controller = ProjectController(session.project)
    invoked = []

    def collect(*args):
        invoked.append(args)

    assert draft(controller, request(controller, "master:gain", 480), collect)["ok"]
    assert invoked == [("master:gain", 480, None)]
    assert controller.project.to_dict() == session.project.to_dict()


def test_real_qt_drafts_empty_curve_at_tempo_mapped_playhead_and_applies_once(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mix_automation import MixAutomationDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, _ = blank()
    project = session.project
    original = save_project(project, tmp_path / "automation-draft.json")
    original_bytes = original.read_bytes()
    observed = []
    mode = "cancel"
    tick = None

    def editor(dialog):
        try:
            observed.append(dialog.table.rowCount())
            assert dialog.target.currentData() == ("master", "gain", None, None)
            assert dialog.table.rowCount() == 1
            assert dialog.table.currentRow() == 0 and dialog.table.currentColumn() == 1
            assert int(dialog.table.item(0, 0).text()) == tick
            if mode == "duplicate":
                assert not dialog.dirty and float(dialog.table.item(0, 1).text()) == -12
            else:
                assert dialog.dirty and float(dialog.table.item(0, 1).text()) == 0
                dialog.table.item(0, 1).setText("-12")
                if mode == "apply":
                    dialog.apply_button.click()
                    assert "Curve applied." in dialog.notice.text()
            return dialog.done(0)
        except BaseException as error:
            observed.append(error)
            return dialog.done(0)

    monkeypatch.setattr(MixAutomationDialog, "exec", editor)

    def exercise(_):
        nonlocal mode, tick
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def js(script):
            values, done = [], Event()
            def receive(value):
                values.append(value)
                done.set()
            window.page.runJavaScript(script, receive)
            end = time.monotonic() + 8
            while not done.is_set():
                assert time.monotonic() < end, script
                QTest.qWait(20)
            return values[0]

        def wait(script):
            end = time.monotonic() + 8
            while not js(script):
                assert time.monotonic() < end, (script, observed)
                QTest.qWait(25)

        def click_button(label):
            js(f"""[...document.querySelectorAll('.tm-mix-automation button')].
               find(b=>b.textContent.startsWith({json.dumps(label)})).click(); true""")

        read_tick = 'document.querySelector(\'[aria-label="Automation point tick"]\').value'
        try:
            wait("!!document.querySelector('.tm-mix-automation select')")
            assert not js("!!document.querySelector('.rts-curve')")
            js("""(() => {const el=document.querySelector('.tm-mix-automation select');
              Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(el,'master:gain');
              el.dispatchEvent(new Event('change',{bubbles:true})); return true;})()""")
            wait("document.querySelector('.tm-mix-automation').innerText.includes('no points yet')")
            wait("!!document.querySelector('.rts-track')")
            seconds = js("""(() => {
                const plane = document.querySelector('[aria-label="Timeline editor"]');
                const track = document.querySelector('.rts-track');
                const left = track.getBoundingClientRect().left;
                const width = track.getBoundingClientRect().width;
                const label = plane.querySelector('.rts-ruler-label').getBoundingClientRect().width;
                const x = Math.round(left + width * 1.25 / 8);
                const event = new MouseEvent('click',{clientX:x,bubbles:true});
                track.dispatchEvent(event);
                return (event.clientX - plane.getBoundingClientRect().left + plane.scrollLeft - label) * 8 / width;
              })()""")
            assert 1.22 < seconds < 1.28
            click_button("Use playhead")
            tick = int(js(read_tick))
            assert tick == round(480 + (seconds - 0.5) * 480)
            click_button("Draft point")
            wait("document.querySelector('.notice').textContent.includes('Automation editor closed.')")
            assert observed == [1] and window.controller.project.revision == project.revision
            assert not window.controller.session.can_undo
            mode = "apply"
            click_button("Draft point")
            wait("!!document.querySelector('.rts-curve polyline')")
            changed = window.controller.project
            assert changed.revision == project.revision + 1 and observed == [1, 1]
            point, = master_gain_points(changed)
            assert (point.tick, point.gain_db) == (tick, -12)
            mode = "duplicate"
            click_button("Draft point")
            wait("document.querySelector('.notice').textContent.includes('Automation editor closed.')")
            assert observed == [1, 1, 1] and window.controller.project.revision == changed.revision
            window.undo_action.trigger()
            wait("!document.querySelector('.rts-curve polyline')")
            assert not master_gain_points(window.controller.project)
            assert original.read_bytes() == original_bytes
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
