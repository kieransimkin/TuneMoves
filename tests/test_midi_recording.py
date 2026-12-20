"""Exercise real take review and timing without listening to physical inputs."""
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Event, Thread
import time

import mido
import pytest
from jsonschema import Draft202012Validator

from tunemoves.cli import main
from tunemoves.core import TempoChange, Track, load_project, new_project, save_project
from tunemoves.core.commands import ProjectSession, RevisionConflictError
from tunemoves.midi import devices
from tunemoves.midi.recording import CaptureBuffer, record_live, take_track


class Clock:
    now = 10_000_000_000

    def __call__(self):
        return self.now

    def advance(self, milliseconds):
        self.now += milliseconds * 1_000_000


def note(pitch, *, velocity=87, **data):
    return mido.Message("note_on", channel=2, note=pitch, velocity=velocity, **data)


def test_tempo_changes_expression_and_release_keep_exact_ticks():
    clock = Clock()
    buf = CaptureBuffer(clock=clock)
    buf.receive(note(61))  # Not armed.
    buf.arm()
    buf.receive(mido.Message("sysex", data=[1, 2]))
    buf.receive(mido.Message("clock"))
    buf.receive(note(62, time=99))
    clock.advance(125)
    buf.receive(mido.Message("control_change", channel=2, control=64, value=127))
    clock.advance(125)
    buf.receive(mido.Message("note_off", channel=2, note=62, velocity=31))
    clock.advance(500)
    buf.receive(note(65))
    clock.advance(50)
    buf.receive(mido.Message("pitchwheel", channel=2, pitch=500))
    clock.advance(450)
    buf.stop()
    buf.receive(note(77))

    project = new_project("Take against the score")
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(480, 1000000)]
    track = take_track(project, buf.take(), start_tick=240)
    assert [event.tick for event in track.events] == [240, 360, 480, 720, 744, 960, 960]
    assert [(n.pitch, n.start_tick, n.end_tick, n.release_velocity) for n in track.notes()] == [
        (62, 240, 480, 31), (65, 720, 960, 0)]
    assert track.events[4].message["pitch"] == 500
    assert track.events[-1].message["control"] == 64 and track.events[-1].message["value"] == 0
    assert track.metadata["midi_capture"]["released_notes"] == 1
    command = {"type": "import_recorded_midi", "track": track.to_dict()}
    validator = Draft202012Validator(json.loads(
        (Path(__file__).resolve().parents[1] / "schemas/command.schema.json").read_text(encoding="utf-8")
    ))
    validator.validate(command)
    session = ProjectSession(project)
    with pytest.raises(RevisionConflictError):
        session.apply(command, expected_revision=1)
    result = session.apply(command, expected_revision=0)
    assert len(result.tracks) == 1 and not session.undo(expected_revision=1).tracks
    assert session.redo(expected_revision=2).tracks[0].notes() == track.notes()


def test_explicit_input_closes_and_limits_are_reported(monkeypatch):
    opened, closed = Event(), Event()
    callbacks = []
    clock = Clock()
    buf = CaptureBuffer(clock=clock, max_events=2)

    @contextmanager
    def mock_port(name, *, callback):
        assert name == "Fixture keyboard"
        callbacks.append(callback)
        opened.set()
        try:
            yield
        finally:
            closed.set()

    monkeypatch.setattr(devices, "open_input", mock_port)
    result = []
    worker = Thread(target=lambda: result.append(record_live("Fixture keyboard", buf)))
    worker.start()
    try:
        assert opened.wait(5)
        deadline = time.monotonic() + 5
        while buf.origin is None:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        callbacks[0](note(60))
        clock.advance(25)
        callbacks[0](note(62))
        callbacks[0](note(64))
    finally:
        buf.stop()
        worker.join(5)
    assert closed.is_set() and not worker.is_alive()
    take, = result
    assert take.reason == "event limit" and [event.message["note"] for event in take.events] == [60, 62]
    track = take_track(new_project(), take)
    assert len(track.notes()) == 2 and track.metadata["midi_capture"]["released_notes"] == 2
    duration = CaptureBuffer(clock=clock, seconds=2)
    duration.arm()
    clock.advance(4000)
    duration.check_limit()
    assert duration.take().duration_ns == 2_000_000_000 and duration.take().reason == "time limit"


def test_cli_creates_copy_and_never_opens_input_for_existing_destination(tmp_path, monkeypatch, capsys):
    from tunemoves.midi import recording

    project = new_project("Original")
    track = Track("Existing notes")
    track.add_note(67, 0, 480)
    project.tracks.append(track)
    original = save_project(project, tmp_path / "original.tunemoves.json")
    data = original.read_bytes()
    calls = []

    def fake_record(name, buffer):
        calls.append(name)
        buffer.arm()
        buffer.receive(note(55))
        buffer.stop()
        return buffer.take()

    monkeypatch.setattr(recording, "record_live", fake_record)
    options = ["record-midi", str(original), "--input", "Fixture", "--seconds", "2",
               "--start-tick", "480", "--output"]
    assert main([*options, str(original)]) == 2 and not calls
    target = tmp_path / "new score.tunemoves.json"
    assert main([*options, str(target)]) == 0 and calls == ["Fixture"]
    export = load_project(target)
    assert export.tracks[0].to_dict() == project.tracks[0].to_dict()
    assert export.tracks[1].notes()[0].start_tick == 480 and original.read_bytes() == data
    assert json.loads(capsys.readouterr().out)["events"] == 2


def test_native_dialog_captures_reviews_exports_and_inserts(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow

    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.desktop import midi_record

    clock, closed = Clock(), Event()
    callbacks = []
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(devices, "list_inputs", lambda: ["Synthetic keyboard"])
    monkeypatch.setattr(midi_record, "CaptureBuffer", lambda: CaptureBuffer(clock=clock))

    @contextmanager
    def port(name, *, callback):
        assert name == "Synthetic keyboard"
        callbacks.append(callback)
        try:
            yield
        finally:
            closed.set()

    monkeypatch.setattr(devices, "open_input", port)
    project = new_project("Native capture")
    path = save_project(project, tmp_path / "untouched.tunemoves.json")
    before = path.read_bytes()
    midi_path = tmp_path / "draft.mid"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(midi_path), ""))
    app = QApplication.instance() or QApplication(["native-midi-test"])

    def wait_for(condition):
        end = time.monotonic() + 8
        while not condition():
            assert time.monotonic() < end, "Timed out waiting for native MIDI recording"
            QTest.qWait(20)

    def dialog_exec(dialog):
        wait_for(lambda: dialog.record_button.isEnabled())
        assert not callbacks  # Merely opening or listing has not opened a port.
        dialog.start_tick.setValue(480)
        dialog.record_button.click()
        wait_for(lambda: dialog.buffer is not None and dialog.buffer.origin is not None)
        callbacks[0](note(57))
        clock.advance(200)
        callbacks[0](note(57, velocity=0))
        dialog.stop_button.click()
        wait_for(lambda: dialog.commit_button.isEnabled())
        assert closed.is_set()
        assert not dialog.parent().controller.project.tracks
        guard = dialog.can_insert
        dialog.can_insert = lambda: False
        dialog.commit_button.click()
        assert dialog.command is None and "score changed" in dialog.message.text()
        dialog.export_button.click()
        exported = mido.MidiFile(midi_path)
        dialog.can_insert = guard
        assert next(msg for row in exported.tracks for msg in row if msg.type == "note_on").note == 57
        dialog.commit_button.click()
        assert dialog.command is not None
        return 1

    def window_exec(_):
        window, = [item for item in app.topLevelWidgets()
                   if isinstance(item, QMainWindow) and item.isVisible()]
        try:
            action, = [item for item in window.findChildren(QAction) if "MIDI take" in item.text()]
            action.trigger()
            recorded, = window.controller.project.tracks
            span, = recorded.notes()
            assert (span.start_tick, span.end_tick, span.pitch) == (480, 672, 57)
            assert path.read_bytes() == before
            assert window.edit({"type": "undo"}) and not window.controller.project.tracks
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(midi_record.MidiRecordDialog, "exec", dialog_exec)
    monkeypatch.setattr(QApplication, "exec", window_exec)
    assert desktop_main([str(path)]) == 0
