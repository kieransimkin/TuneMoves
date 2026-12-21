"""Read-only mixer automation snapshots and real shared timeline presentation."""
import json
from pathlib import Path
from threading import Event
import time
from uuid import uuid4

from jsonschema import Draft202012Validator
import pytest

from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, TempoChange, Track, new_project, save_project
from tunemoves.integrations import mix_timeline
from tunemoves.integrations.timeline import project_snapshot


def automate(session, scope, parameter, points, **refs):
    return session.apply({"type": "set_mix_automation", "target": scope, "parameter": parameter,
                          "points": [{"tick": tick, "value": value} for tick, value in points],
                          **refs}, session.revision)


def mixer():
    project = new_project("Automation across tempo")
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(480, 1000000)]
    track = Track("Keys")
    track.add_note(60, 0, 1440)
    project.tracks = [track]
    session = ProjectSession(project)
    bus = str(uuid4())
    session.apply({"type": "add_mix_bus", "bus_id": bus, "name": "Room"}, session.revision)
    session.apply({"type": "set_track_strip", "track_id": track.id, "strip": {
        "balance": -0.2, "sends": [{"bus_id": bus, "gain_db": -8, "tap": "pre", "enabled": False}]}},
        session.revision)
    automate(session, "master", "gain", [(480, -20), (960, 0)])
    automate(session, "bus", "gain", [(0, 3)], bus_id=bus)
    automate(session, "bus", "balance", [(960, 0.5)], bus_id=bus)
    automate(session, "track", "gain", [(240, -9)], track_id=track.id)
    automate(session, "track", "balance", [(960, -1)], track_id=track.id)
    automate(session, "send", "gain", [(1, -6), (3, 0)], track_id=track.id, bus_id=bus)
    return session, track.id, bus


def test_snapshot_projects_all_targets_with_stable_names_and_actual_sample_clock():
    session, track, bus = mixer()
    before = session.project.to_dict()
    view = project_snapshot(session.project)
    exports = view["automation"]["curves"]
    assert [item["id"] for item in exports] == [
        "master:gain", f"bus:{bus}:gain", f"bus:{bus}:balance",
        f"track:{track}:gain", f"track:{track}:balance", f"send:{track}:{bus}:gain",
    ]
    master, _, bus_pan, _, track_pan, send = exports
    assert master["points"] == [
        {"tick": 480, "sample": 24000, "value": -20},
        {"tick": 960, "sample": 72000, "value": 0},
    ]
    assert bus_pan["title"] == "Bus · Room · Balance"
    assert track_pan["initial"] == -0.2
    assert send["title"] == "Track 1 · Keys → Room · Send gain offset" and send["disabled"]
    assert view["automation"]["omitted"] == 0 and session.project.to_dict() == before
    schema = Path(__file__).resolve().parents[1] / "schemas/timeline-snapshot.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(view)


def test_bounded_projection_never_truncates_a_curve(monkeypatch):
    session, _, _ = mixer()
    monkeypatch.setattr(mix_timeline, "MAX_TOTAL_POINTS", 3)
    view = project_snapshot(session.project)["automation"]
    assert [len(curve["points"]) for curve in view["curves"]] == [2, 1]
    assert view["omitted"] == 4
    assert "automation" not in project_snapshot(new_project())
    too_late = ProjectSession(new_project())
    changed = automate(too_late, "master", "gain", [(2**40, 1)])
    assert project_snapshot(changed)["automation"] == {"curves": [], "omitted": 1}


def test_cli_timeline_export_contains_read_only_automation(tmp_path):
    session, _, _ = mixer()
    source = save_project(session.project, tmp_path / "score.json")
    original = source.read_bytes()
    target = tmp_path / "view.json"
    assert cli(["timeline", str(source), "-o", str(target)]) == 0
    view = json.loads(target.read_bytes())
    assert not view["editing"]["enabled"] and view["automation"]["curves"][0]["id"] == "master:gain"
    assert view["automation"]["curves"][0]["points"][1]["sample"] == 72000
    assert original == source.read_bytes()


def test_native_qt_uses_shared_curve_and_navigation_without_editing(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, _, _ = mixer()
    score = save_project(session.project, tmp_path / "gui.json")
    old_bytes = score.read_bytes()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def js(script):
            result, done = [], Event()
            def callback(value):
                result.append(value)
                done.set()
            window.page.runJavaScript(script, callback)
            limit = time.monotonic() + 7
            while not done.is_set():
                assert time.monotonic() < limit
                QTest.qWait(20)
            return result[0]

        def wait(script):
            limit = time.monotonic() + 8
            while not js(script):
                assert time.monotonic() < limit, script
                QTest.qWait(25)

        try:
            wait("!!document.querySelector('.tm-mix-automation select')")
            assert not js("!!document.querySelector('.rts-curve')")
            js("""(() => {const sel=document.querySelector('.tm-mix-automation select');
                Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(sel,'master:gain');
                sel.dispatchEvent(new Event('change',{bubbles:true})); return true;})()""")
            wait("!!document.querySelector('.rts-curve polyline')")
            assert "tick 480" in js("document.querySelector('.tm-automation-readout output').textContent")
            graph = js("document.querySelector('.rts-curve polyline').getAttribute('points')")
            # 0.5 seconds and 1.5 seconds on the shared 8-second, 2,000-unit axis.
            assert [float(pair.split(",")[0]) for pair in graph.split()] == [0.0, 125.0, 375.0, 2000.0]
            width = js("document.querySelector('.rts-curve').getBoundingClientRect().width")
            js("""(() => {const slider=document.querySelector('[aria-label="Timeline zoom"]');
                 Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(slider,'40');
                 slider.dispatchEvent(new Event('input',{bubbles:true}));
                 slider.dispatchEvent(new Event('change',{bubbles:true})); return true;})()""")
            wait(f"document.querySelector('.rts-curve').getBoundingClientRect().width > {width}")
            assert js("document.querySelector('.rts-curve polyline').getAttribute('points')") == graph
            js("""document.querySelector('[aria-label="Inspect authored automation points"]').dispatchEvent(
                new KeyboardEvent('keydown',{key:'End',bubbles:true,cancelable:true})); true""")
            wait("document.querySelector('.tm-automation-readout output').textContent.includes('tick 960')")
            assert "1.500 s" in js("document.querySelector('.tm-automation-readout output').textContent")
            assert window.controller.project.revision == session.revision and score.read_bytes() == old_bytes
            assert window.edit({"type": "set_tempo", "tick": 480, "bpm": 120})
            wait("document.querySelector('.tm-automation-readout output').textContent.includes('1.000 s')")
            new_graph = js("document.querySelector('.rts-curve polyline').getAttribute('points')")
            assert [float(pair.split(",")[0]) for pair in new_graph.split()] == [0.0, 125.0, 250.0, 2000.0]
        finally:
            window.controller.open(score)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(score)]) == 0
