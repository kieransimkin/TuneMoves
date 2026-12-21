"""Incoming MIDI Clock, tested without opening physical devices."""
from contextlib import contextmanager
import json

import mido
import pytest

from tunemoves.cli import main
from tunemoves.core import MidiEvent, TempoChange, Track, new_project, save_project
from tunemoves.midi import devices
from tunemoves.midi.follow import QUEUE_CAPACITY, ClockFollower, follow_live, plan_follow


class Output:
    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)

    def types(self):
        return [message.type for message in self.messages]


def score():
    project = new_project("Clock reference")
    project.tempo_changes = [TempoChange(0, 300000), TempoChange(100, 800000)]
    project.tracks.append(Track("Lead", events=[
        MidiEvent(0, dict(type="program_change", channel=2, program=10)),
        MidiEvent(1, dict(type="note_on", channel=2, note=60, velocity=90)),
        MidiEvent(19, dict(type="control_change", channel=2, control=64, value=127)),
        MidiEvent(120, dict(type="note_on", channel=2, note=66, velocity=90)),
        MidiEvent(180, dict(type="note_off", channel=2, note=66, velocity=0)),
    ]))
    return project


def test_positions_round_up_and_transport_never_reaches_output():
    port = Output()
    plan = plan_follow(score())
    assert plan.pulses == (0, 1, 1, 6, 9)
    f = ClockFollower(plan, port)
    for at, kind in enumerate(("clock", "continue", "clock", "start", "clock")):
        f.receive(mido.Message(kind), at * 20_000_000)
    assert port.types() == ["program_change"]
    f.receive(mido.Message("clock"), 100_000_000)
    assert port.types() == ["program_change", "note_on", "control_change"]
    f.receive(mido.Message("stop"), 120_000_000)
    assert f.status().phase == "paused"
    assert [(m.type, m.channel) for m in port.messages[-2:]] == [("control_change", 2), ("note_off", 2)]
    assert port.messages[-2].value == 0 and port.messages[-1].note == 60
    f.receive(mido.Message("songpos", pos=1), 140_000_000)
    f.receive(mido.Message("clock"), 160_000_000)
    assert len(port.messages) == 5
    f.receive(mido.Message("continue"), 180_000_000)
    for n in range(5):
        f.receive(mido.Message("clock"), 200_000_000 + n * 20_000_000)
    assert f.status().phase == "range_complete"
    assert f.status().bpm == 125
    assert [m.note for m in port.messages if m.type == "note_on"] == [60, 66]
    assert not {"songpos", "clock", "continue", "start", "stop"} & set(port.types())


def test_missing_clock_immediately_releases_session_state_on_deadline():
    port = Output()
    f = ClockFollower(plan_follow(score(), chase=False), port, clock_timeout=0.25)
    f.receive(mido.Message("start"), 0)
    f.receive(mido.Message("clock"), 20_000_000)
    f.receive(mido.Message("clock"), 40_000_000)
    f.check(289_999_999)
    assert f.status().phase == "running"
    f.check(290_000_000)
    assert f.status().phase == "clock_lost"
    assert port.types() == ["program_change", "note_on", "control_change", "control_change", "note_off"]


def test_exclusive_range_does_not_play_event_rounded_to_its_end():
    with pytest.raises(ValueError, match="No playable"):
        plan_follow(score(), start_tick=1, end_tick=19)


def fake_ports(monkeypatch, *, packets=11):
    output, calls = Output(), []

    @contextmanager
    def open_input(name, *, callback):
        assert name == "External clock"
        calls.append("input opened")
        callback(mido.Message("start"))
        callback(mido.Message("note_on", note=1))
        for _ in range(packets):
            callback(mido.Message("clock"))
        try:
            yield object()
        finally:
            calls.append("input closed")

    @contextmanager
    def open_output(name, *, autoreset):
        assert name == "External synth" and autoreset is False
        calls.append("output opened")
        try:
            yield output
        finally:
            calls.append("output closed")

    monkeypatch.setattr(devices, "open_input", open_input)
    monkeypatch.setattr(devices, "open_output", open_output)
    monkeypatch.setattr(devices, "list_ports", lambda: {
        "inputs": ["External clock"], "outputs": ["External synth"]
    })
    return output, calls


def test_cli_loads_without_changing_score_and_only_emits_authored_channel_data(monkeypatch, tmp_path, capsys):
    output, calls = fake_ports(monkeypatch)
    path = tmp_path / "score.tunemoves.json"
    save_project(score(), path)
    original = path.read_bytes()
    assert main(["follow-midi", str(path), "--input", "External clock", "--output", "External synth"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["phase"] == "range_complete"
    assert result["clocks"] == 11 and result["sent"] == 5
    assert calls == ["output opened", "input opened", "input closed", "output closed"]
    assert 1 not in [m.note for m in output.messages if m.type == "note_on"]
    assert path.read_bytes() == original


def test_reject_same_port_before_opening_and_fail_closed_on_queue_overrun(monkeypatch):
    output, calls = fake_ports(monkeypatch, packets=QUEUE_CAPACITY + 1)
    plan = plan_follow(score())
    with pytest.raises(ValueError, match="distinct"):
        follow_live("External clock", "External clock", plan)
    assert not calls
    result = follow_live("External clock", "External synth", plan)
    assert result.phase == "input_overrun"
    assert not output.messages
    assert calls[-2:] == ["input closed", "output closed"]


def test_desktop_explicitly_arms_and_closes_ports(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    QtTest = pytest.importorskip("PySide6.QtTest")
    from tunemoves.desktop.midi_follow import MidiFollowDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    output, calls = fake_ports(monkeypatch)
    dialog = MidiFollowDialog(None, score())

    def wait_idle():
        for _ in range(60):
            QtTest.QTest.qWait(25)
            if dialog.future is None:
                break
        assert dialog.future is None

    try:
        wait_idle()
        assert not dialog.arm.isEnabled() and not calls
        dialog.source.setCurrentIndex(dialog.source.findData("External clock"))
        dialog.output.setCurrentIndex(dialog.output.findData("External synth"))
        assert dialog.arm.isEnabled() and not calls
        dialog.arm.click()
        wait_idle()
        assert dialog.status.text() == "Range complete. Ports closed."
        assert calls[-2:] == ["input closed", "output closed"]
        assert [m.note for m in output.messages if m.type == "note_on"] == [60, 66]
    finally:
        dialog.reject()
        app.processEvents()
