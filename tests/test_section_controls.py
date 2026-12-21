"""Opt-in controller transfer preserves exact authored timing and channel boundaries."""
from copy import deepcopy
import json
from operator import attrgetter
from pathlib import Path

from jsonschema import Draft202012Validator
import mido
import pytest

from test_section_copy import mark, sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import MidiEvent, ProjectSession, Track, load_project, new_project, save_project
from tunemoves.midi import export_midi
from tunemoves.core.sections import sections


def cc(tick, value, control=1, channel=2):
    return MidiEvent(tick, dict(type="control_change", channel=channel, control=control, value=value))


def bend(tick, pitch):
    return MidiEvent(tick, dict(type="pitchwheel", channel=2, pitch=pitch))


def pressure(tick, value):
    return MidiEvent(tick, dict(type="aftertouch", channel=2, value=value))


def gesture():
    project = new_project("Closed controller phrase")
    lead = Track("Lead", events=[
        cc(0, 20), bend(2, 0), pressure(3, 30),
        cc(110, 72), MidiEvent(110, dict(type="note_on", channel=2, note=65, velocity=80)),
        pressure(110, 70), bend(120, 900),
        MidiEvent(200, dict(type="note_off", channel=2, note=65, velocity=17)),
        cc(210, 20), bend(211, 0), pressure(212, 30),
        cc(220, 45), cc(250, 20), bend(420, 40),
    ])
    project.tracks = [lead, Track("Other")]
    session = ProjectSession(project)
    mark(session, start=100, end=220)
    return session


def edit(project, *, move=False, include=True):
    source, = sections(project)
    command = {"type": "move_section_contents" if move else "duplicate_section",
               "section_id": source.id, "start_tick": 300, "include_controls": include}
    if not move:
        command["name"] = "Repeat"
    return command


def events_at(track, start, end):
    return [(event.tick - start, event.message) for event in track.events if start <= event.tick < end]


@pytest.mark.parametrize("move", (False, True))
def test_transfer_preserves_same_tick_order_and_exact_half_open_boundaries(move):
    session = gesture()
    original = session.project
    phrase = events_at(original.tracks[0], 100, 220)
    assert [message["type"] for tick, message in phrase if tick == 10] == [
        "control_change", "note_on", "aftertouch"]
    result = session.apply(edit(original, move=move), session.revision)
    lead = result.tracks[0]
    assert events_at(lead, 300, 420) == phrase
    assert events_at(lead, 100, 220) == ([] if move else phrase)
    assert [event.to_dict() for event in lead.events if event.tick in (0, 2, 3, 220, 250, 420)] == [
        event.to_dict() for event in original.tracks[0].events if event.tick in (0, 2, 3, 220, 250, 420)]
    assert result.assets == original.assets and result.tempo_changes == original.tempo_changes
    # MIDI state is closed at both boundaries, even though CC 45 is immediately
    # after the source and pitch bend 40 is immediately after the destination.
    assert events_at(lead, 410, 420) == [(0, cc(0, 20).message), (1, bend(0, 0).message),
                                        (2, pressure(0, 30).message)]
    assert result.revision == original.revision + 1
    assert sessions_equal(session.undo(session.revision), original)


def test_copy_default_leaves_controls_and_move_remains_conservative():
    session = gesture()
    original = session.project
    copied = session.apply(edit(original, include=False), session.revision)
    assert [msg["type"] for _, msg in events_at(copied.tracks[0], 300, 420)] == ["note_on", "note_off"]
    session = ProjectSession(original)
    with pytest.raises(ValueError, match="other than complete notes"):
        session.apply(edit(original, move=True, include=False), session.revision)
    assert sessions_equal(session.project, original)


def test_shared_channel_notes_without_a_shared_controller_are_safe():
    project = gesture().project
    project.tracks[1].add_note(55, 130, 40, channel=2)
    session = ProjectSession(project)
    changed = session.apply(edit(project, move=True), session.revision)
    assert [event.tick for event in changed.tracks[1].events] == [330, 370]


@pytest.mark.parametrize("case,reason", [
    ("entry-unknown", "matching entry state"),
    ("target-different", "matching entry state"),
    ("source-reset", "matching entry state"),
    ("open-exit", "return to its entry state"),
    ("boundary-release", "exclusive end"),
    ("pedal", "Unsupported MIDI message"),
    ("program", "Unsupported MIDI message"),
    ("shared-owner", "channel entry state is ambiguous"),
    ("shared-barrier", "channel entry state is ambiguous"),
    ("hi-res", "high-resolution companion"),
    ("destination-control", "Destination contains MIDI messages"),
])
def test_invalid_controller_transfers_are_atomic(case, reason):
    project = gesture().project
    events = project.tracks[0].events
    if case == "entry-unknown":
        events.pop(0)
    elif case == "target-different":
        events[12] = cc(250, 55)
    elif case == "source-reset":
        events.append(cc(90, 0, control=121))
    elif case == "open-exit":
        events[8] = cc(210, 21)
    elif case == "boundary-release":
        events[8] = cc(220, 20)
    elif case == "pedal":
        events.append(cc(180, 127, control=64))
    elif case == "program":
        events.append(MidiEvent(185, dict(type="program_change", channel=2, program=5)))
    elif case == "shared-owner":
        project.tracks[1].events.append(cc(14, 20))
    elif case == "shared-barrier":
        project.tracks[1].events.append(MidiEvent(15, dict(type="program_change", channel=2, program=5)))
    elif case == "hi-res":
        events.append(cc(30, 4, control=33))
    elif case == "destination-control":
        events.append(cc(305, 75))
    events.sort(key=attrgetter("tick"))
    session = ProjectSession(project)
    before = deepcopy(session.project)
    with pytest.raises(ValueError, match=reason):
        session.apply(edit(project, move=True), session.revision)
    assert session.revision == before.revision and sessions_equal(before, session.project)


def test_cli_transfer_flags_and_command_schema(tmp_path):
    session = gesture()
    project = session.project
    source = save_project(project, tmp_path / "source.json")
    old = source.read_bytes()
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
    for move in (False, True):
        command = edit(project, move=move)
        validator.validate(command)
        output = tmp_path / f"result-{move}.json"
        args = ["section-move" if move else "section-duplicate", str(source),
                "--id", command["section_id"], "--start-tick", "300", "--include-controls", "-o", str(output)]
        if not move:
            args += ["--name", "Repeat"]
        assert cli(args) == 0
        result = load_project(output)
        assert events_at(result.tracks[0], 300, 420) == events_at(project.tracks[0], 100, 220)
        assert old == source.read_bytes()


def test_backward_move_preserves_exported_order_and_channel_events(tmp_path):
    project = gesture().project
    for event in project.tracks[0].events:
        if event.tick >= 100:
            event.tick += 150
    original, = sections(project)
    session = ProjectSession(project)
    session.apply({"type": "set_section", "section_id": original.id, "name": "Later",
                   "start_tick": 250, "end_tick": 370}, session.revision)
    before = session.project
    result = session.apply({"type": "move_section_contents", "section_id": original.id,
                            "start_tick": 100, "include_controls": True}, session.revision)
    assert events_at(result.tracks[0], 100, 220) == events_at(before.tracks[0], 250, 370)
    assert not events_at(result.tracks[0], 250, 370)
    file = export_midi(result, tmp_path / "controller-order.mid")
    lead, _ = mido.MidiFile(file).tracks
    tick = 0
    types = []
    for message in lead:
        tick += message.time
        if tick == 110:
            types.append(message.type)
    assert types == ["control_change", "note_on", "aftertouch"]


def test_omitted_midi_fields_follow_mido_defaults():
    project = new_project("Default MIDI event fields")
    track = Track("Default channel", events=[
        MidiEvent(0, {"type": "pitchwheel"}),
        MidiEvent(110, {"type": "pitchwheel", "pitch": 42}),
        MidiEvent(190, {"type": "pitchwheel"}),
    ])
    project.tracks = [track]
    session = ProjectSession(project)
    mark(session, start=100, end=220)
    changed = session.apply(edit(session.project), session.revision)
    assert events_at(changed.tracks[0], 300, 420) == [(10, {"type": "pitchwheel", "pitch": 42}),
                                                     (90, {"type": "pitchwheel"})]


def test_controller_only_closed_section_can_transfer():
    project = gesture().project
    project.tracks[0].events = [row for row in project.tracks[0].events
                                if row.message["type"] not in {"note_on", "note_off"}]
    session = ProjectSession(project)
    result = session.apply(edit(project), session.revision)
    assert events_at(result.tracks[0], 300, 420) == events_at(project.tracks[0], 100, 220)


def test_native_section_dialog_controller_check_is_off_then_can_copy_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session = gesture()
    original = save_project(session.project, tmp_path / "native.json")

    def dialog_run(dialog):
        assert not dialog.include_controls.isEnabled() and not dialog.include_controls.isChecked()
        dialog.list.setCurrentRow(0)
        assert dialog.include_controls.isEnabled()
        dialog.include_controls.click()
        dialog.copy.click()
        assert "eligible MIDI controls" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(SectionDialog, "exec", dialog_run)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (300, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Native controls", True))

    def exercise(_):
        window, = [widget for widget in app.topLevelWidgets() if isinstance(widget, QMainWindow) and widget.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            updated = window.controller.project
            assert sections(updated)[1].name == "Native controls"
            assert events_at(updated.tracks[0], 300, 420) == events_at(session.project.tracks[0], 100, 220)
            actions["Undo"].trigger()
            assert sessions_equal(session.project, window.controller.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
