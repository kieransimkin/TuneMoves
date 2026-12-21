"""Atomic mix automation batch previews, native Qt and CLI acceptance."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from test_mix_timeline import automate, mixer
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, load_project, save_project
from tunemoves.core.mix_batch import curve_points, plan_automation_batch


def master(**updates):
    return {"type": "batch_mix_automation", "target": "master", "parameter": "gain",
            "operation": "adjust", "start_tick": 480, "end_tick": 960,
            "tick_delta": 120, "value_delta": 2, **updates}


def state(project):
    return {key: value for key, value in project.to_dict().items() if key != "revision"}


def test_combined_plan_is_read_only_and_preserves_outside_exclusive_end():
    session, _, _ = mixer()
    original = session.project
    command = master()
    preview = plan_automation_batch(session.project, command).to_dict()
    assert preview == {"revision": original.revision, "start_tick": 480, "end_tick": 960,
                       "end_exclusive": True, "operation": "adjust", "selected": 1,
                       "untouched": 1, "remaining": 2, "changes": [
                           {"before": {"tick": 480, "value": -20}, "after": {"tick": 600, "value": -18}}
                       ]}
    assert state(session.project) == state(original)
    moved = session.apply(command, session.revision)
    assert [(p.tick, p.value) for p in curve_points(moved, "master", "gain")] == [(600, -18), (960, 0)]
    assert moved.revision == original.revision + 1
    assert moved.tracks == original.tracks
    assert state(session.undo(session.revision)) == state(original)


def test_batch_move_inside_span_can_cross_other_selected_source_ticks():
    session, _, _ = mixer()
    automate(session, "master", "gain", [(0, -6), (120, -4), (240, -2), (480, 0)])
    original = session.project
    command = master(start_tick=0, end_tick=240, tick_delta=120, value_delta=0)
    with pytest.raises(ValueError, match="collide at tick 240"):
        plan_automation_batch(original, command)
    # All three source points now move simultaneously. The original tick
    # 120 is vacant at the result, so receiving the point from tick 0 is safe.
    result = session.apply(master(start_tick=0, end_tick=241, tick_delta=120, value_delta=0), session.revision)
    assert [(p.tick, p.value) for p in curve_points(result, "master", "gain")] == [
        (120, -6), (240, -4), (360, -2), (480, 0)]


@pytest.mark.parametrize("updates,reason", [
    ({"tick_delta": 480}, "collide at tick 960"),
    ({"tick_delta": -481}, "resulting tick"),
    ({"tick_delta": 10**10}, "beyond seven days"),
    ({"value_delta": 100}, "value range"),
    ({"value_delta": float("inf")}, "value offset"),
    ({"tick_delta": True}, "tick shift"),
    ({"start_tick": 960, "end_tick": 960}, "end tick"),
    ({"start_tick": 1, "end_tick": 100}, "no automation points"),
    ({"tick_delta": 0, "value_delta": 0}, "nonzero"),
])
def test_invalid_batch_preview_does_not_change_project(updates, reason):
    session, _, _ = mixer()
    original = session.project
    command = master(**updates)
    with pytest.raises(ValueError, match=reason):
        plan_automation_batch(session.project, command)
    with pytest.raises(ValueError):
        session.apply(command, session.revision)
    assert session.revision == original.revision
    assert state(session.project) == state(original)


def test_remove_send_points_keeps_route_gain_tap_and_enable_state():
    session, track, bus = mixer()
    before = session.project
    command = {"type": "batch_mix_automation", "target": "send", "parameter": "gain", "track_id": track,
               "bus_id": bus, "operation": "remove", "start_tick": 0, "end_tick": 4}
    plan = plan_automation_batch(before, command)
    assert plan.to_dict()["selected"] == 2 and all(row.after is None for row in plan.changes)
    result = session.apply(command, session.revision)
    assert not curve_points(result, "send", "gain", track_id=track, bus_id=bus)
    send = result.tracks[0].metadata["stereo_strip"]["sends"][0]
    assert send == {"bus_id": bus, "gain_db": -8, "tap": "pre", "enabled": False, "keyframes": []}
    assert curve_points(before, "track", "balance", track_id=track) == curve_points(
        result, "track", "balance", track_id=track)


def test_exact_balance_limit_is_accepted_but_not_clamped():
    session, track, _ = mixer()
    automate(session, "track", "balance", [(12, .9)], track_id=track)
    command = {"type": "batch_mix_automation", "target": "track", "parameter": "balance", "track_id": track,
               "operation": "adjust", "start_tick": 0, "end_tick": 20, "value_delta": .1}
    assert plan_automation_batch(session.project, command).result[0].value == 1
    with pytest.raises(ValueError, match="value range"):
        plan_automation_batch(session.project, command | {"value_delta": .1000000000001})


def test_preview_cli_revision_and_new_output_guard(tmp_path, capsys):
    session, _, _ = mixer()
    source = save_project(session.project, tmp_path / "source.json")
    original = source.read_bytes()
    batch = tmp_path / "batch.json"
    command = master()
    schema_path = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(command)
    batch.write_text(json.dumps(command), encoding="utf-8")
    dest = tmp_path / "batch-result.json"
    args = ["automation-batch", str(source), "--command", str(batch)]
    assert cli([*args, "--preview"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["selected"] == 1 and plan["revision"] == session.revision and not dest.exists()
    assert cli([*args, "-o", str(dest), "--expected-revision", str(plan["revision"] - 1)]) != 0
    assert not dest.exists()
    assert cli([*args, "-o", str(dest), "--expected-revision", str(plan["revision"])]) == 0
    assert curve_points(load_project(dest), "master", "gain")[0].tick == 600
    kept = dest.read_bytes()
    assert cli([*args, "-o", str(dest)]) != 0
    assert cli([*args, "-o", str(source)]) != 0
    assert dest.read_bytes() == kept and source.read_bytes() == original


def test_native_preview_cancel_apply_stale_and_single_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.mix_automation import MixAutomationDialog
    from tunemoves.desktop.mix_batch import MixAutomationBatchDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    seed, track, _ = mixer()
    session = ProjectSession(seed.project)
    session.apply({"type": "set_section", "name": "Hook", "start_tick": 480, "end_tick": 960}, session.revision)
    project = session.project
    path = save_project(project, tmp_path / "gui.json")
    original = path.read_bytes()
    purpose = "cancel"
    errors = []
    controller = None

    def preview(dialog):
        try:
            assert not dialog.apply_button.isEnabled()
            dialog.sections.setCurrentIndex(1)
            assert "[480, 960)" in dialog.section_notice.text()
            dialog.shift.setText("120")
            dialog.level.setText("2")
            dialog.preview.click()
            assert dialog.apply_button.isEnabled() and dialog.rows.rowCount() == 1
            assert [dialog.rows.item(0, col).text() for col in range(4)] == ["480", "-20.0", "600", "-18.0"]
            if purpose == "cancel":
                dialog.reject()
            elif purpose == "stale":
                controller.apply({"type": "rename_track", "track_id": track, "name": "Newer score"})
                dialog.apply_button.click()
                assert "score changed" in dialog.status.text() and not dialog.apply_button.isEnabled()
                dialog.reject()
            else:
                # Any edit to the controls invalidates the prepared plan.
                dialog.level.setText("3")
                assert not dialog.apply_button.isEnabled()
                dialog.level.setText("2")
                dialog.preview.click()
                dialog.apply_button.click()
            return dialog.result()
        except BaseException as error:
            errors.append(error)
            dialog.reject()
            return dialog.result()

    def editor(dialog):
        assert dialog.batch.isEnabled()
        dialog.batch.click()
        if purpose == "apply":
            assert "Batch applied" in dialog.notice.text()
        dialog.done(0)

    monkeypatch.setattr(MixAutomationBatchDialog, "exec", preview)
    monkeypatch.setattr(MixAutomationDialog, "exec", editor)

    def exercise(_):
        nonlocal controller, purpose
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        controller = window.controller
        try:
            window.open_mix_automation()
            assert not errors and controller.project.revision == project.revision
            assert not controller.session.can_undo
            purpose = "apply"
            window.open_mix_automation()
            assert not errors and controller.project.revision == project.revision + 1
            assert curve_points(controller.project, "master", "gain")[0].tick == 600
            window.undo_action.trigger()
            assert state(controller.project) == state(project)
            purpose = "stale"
            window.open_mix_automation()
            assert not errors and controller.project.tracks[0].name == "Newer score"
            assert curve_points(controller.project, "master", "gain")[0].tick == 480
            assert path.read_bytes() == original
        finally:
            controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0
