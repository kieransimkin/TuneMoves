"""Reference timing and native UI tests for external MIDI playback."""
from contextlib import contextmanager
import json
from threading import Event
import time

import mido
import pytest

from tunemoves.cli import main
from tunemoves.core import MidiEvent, TempoChange, Track, new_project, save_project
from tunemoves.midi import devices, playback
from tunemoves.midi.playback import PlaybackPlan, Scheduled, plan_playback, play_plan


def msg(kind, channel=2, **data):
    return mido.Message(kind, channel=channel, **data)


def event(tick, kind, **data):
    message = msg(kind, **data).dict()
    message.pop("time")
    return MidiEvent(tick, message)


def project_fixture():
    project = new_project("External MIDI reference")
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(960, 1000000)]
    track = Track("Lead", events=[
        event(0, "control_change", control=0, value=3),
        event(0, "control_change", control=32, value=4),
        event(0, "program_change", program=9),
        event(120, "control_change", control=32, value=17),
        event(240, "note_on", note=57, velocity=80),
        event(360, "control_change", control=7, value=96),
        event(420, "control_change", control=101, value=1),  # RPN selection not chased
        event(480, "note_on", note=62, velocity=80),
        event(720, "note_off", note=57, velocity=12),
        event(960, "control_change", control=64, value=127),
        event(960, "note_off", note=62, velocity=23),
        event(1200, "pitchwheel", pitch=110),
        event(1440, "control_change", control=64, value=0),
    ])
    project.tracks.append(track)
    return project


def test_plan_tick_range_chases_order_without_retriggering_prior_notes():
    project = project_fixture()
    plan = plan_playback(project, start_tick=480, end_tick=1440)
    assert plan.duration_ns == 1_500_000_000
    assert [item.offset_ns for item in plan.events] == [0, 250_000_000, 500_000_000,
                                                        500_000_000, 1_000_000_000]
    assert [message.bytes() for message in plan.setup] == [
        [178, 0, 3], [178, 32, 4], [194, 9], [178, 32, 17], [178, 7, 96],
    ]
    assert not plan_playback(project, start_tick=480, chase=False).setup
    assert plan_playback(project).events[-1].offset_ns == 2_000_000_000


def test_mute_solo_bus_ignored_and_shared_channel_order():
    project = project_fixture()
    another = Track("Counterpart", events=[event(480, "note_on", note=69, velocity=81),
                                           event(540, "note_off", note=69, velocity=0)])
    audio = Track("Unused audio", metadata={"audio_clips": [], "mixer": {"solo": True}})
    project.tracks.extend((another, audio))
    plan = plan_playback(project, start_tick=480)
    assert plan.shared_channels == (2,)
    assert [item.message.note for item in plan.events[:2]] == [62, 69]
    another.metadata["mixer"] = {"solo": True}
    assert plan_playback(project, start_tick=480).shared_channels == ()
    another.metadata["mixer"]["mute"] = True
    with pytest.raises(ValueError, match="No MIDI"):
        plan_playback(project)


class FakeTime:
    def __init__(self, stop=None, fail_when=None):
        self.now = 10_000_000_000
        self.sent = []
        self.stop = stop
        self.fail_when = fail_when

    def clock(self):
        return self.now

    def wait(self, seconds):
        self.now += round(seconds * 1e9)

    def send(self, message):
        self.sent.append((self.now, message.copy()))
        self.now += 1_000_000  # Simulate nonzero driver send overhead.
        if self.stop and message.type == "note_on":
            self.stop.set()
        if self.fail_when is not None and len(self.sent) == self.fail_when:
            raise OSError("fake port disconnected")


def test_absolute_scheduler_skips_unowned_release_and_does_not_accumulate_drift():
    timer = FakeTime()
    plan = PlaybackPlan((), (
        Scheduled(100_000_000, msg("note_on", note=63, velocity=90)),
        Scheduled(200_000_000, msg("note_off", note=57, velocity=90)),
        Scheduled(300_000_000, msg("pitchwheel", pitch=500)),
        Scheduled(400_000_000, msg("note_off", note=63, velocity=23)),
    ), 500_000_000, ())
    result = play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    assert [stamp for stamp, _ in timer.sent] == [10_100_000_000, 10_300_000_000, 10_400_000_000]
    assert result.sent == 3 and not result.stopped and timer.now == 10_500_000_000


@pytest.mark.parametrize("disconnect", [False, True])
def test_stop_or_driver_exception_releases_only_owned_channel_state(disconnect):
    stop = Event()
    timer = FakeTime(stop=None if disconnect else stop, fail_when=2 if disconnect else None)
    plan = PlaybackPlan((), (
        Scheduled(0, msg("control_change", control=64, value=127)),
        Scheduled(1_000_000, msg("note_on", note=62, velocity=90)),
        Scheduled(100_000_000, msg("note_on", channel=7, note=64, velocity=90)),
    ), 200_000_000, ())
    if disconnect:
        with pytest.raises(OSError, match="disconnected"):
            play_plan(plan, timer, stop=stop, clock=timer.clock, wait=timer.wait)
    else:
        assert play_plan(plan, timer, stop=stop, clock=timer.clock, wait=timer.wait).stopped
    assert [message.bytes() for _, message in timer.sent] == [
        [178, 64, 127], [146, 62, 90], [178, 64, 0], [130, 62, 0],
    ]


def test_cli_does_not_open_an_output_for_an_empty_selection(tmp_path, monkeypatch, capsys):
    path = save_project(project_fixture(), tmp_path / "score.tunemoves.json")
    before = path.read_bytes()
    opened = []
    timer = FakeTime()

    @contextmanager
    def open_output(name, *, autoreset):
        assert not autoreset
        opened.append(name)
        yield timer

    original = playback.play_plan

    def accelerated(plan, port, **kwargs):
        return original(plan, port, **kwargs, clock=timer.clock, wait=timer.wait)

    monkeypatch.setattr(devices, "open_output", open_output)
    monkeypatch.setattr(playback, "play_plan", accelerated)
    args = ["play-midi", str(path), "--output", "Fixture synth", "--start-tick", "480"]
    assert main([*args, "--end-tick", "480"]) == 2 and not opened
    assert main([*args, "--end-tick", "960"]) == 0 and opened == ["Fixture synth"]
    assert json.loads(capsys.readouterr().out)["duration_ns"] == 500_000_000
    assert path.read_bytes() == before


def test_windows_desktop_opens_only_on_play_then_cleans_up_on_stop(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow

    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.desktop.midi_playback import MidiPlaybackDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["native-midi-transport-test"])
    monkeypatch.setattr(devices, "list_outputs", lambda: ["Virtual fixture"])
    path = save_project(project_fixture(), tmp_path / "untouched.tunemoves.json")
    before = path.read_bytes()
    opened, packets = [], []
    closed = Event()

    class Port:
        def send(self, message):
            packets.append(message.copy())

    @contextmanager
    def fake_port(name, *, autoreset):
        opened.append((name, autoreset))
        try:
            yield Port()
        finally:
            closed.set()

    monkeypatch.setattr(devices, "open_output", fake_port)

    def wait_for(check):
        deadline = time.monotonic() + 8
        while not check():
            assert time.monotonic() < deadline, "Timed out waiting for MIDI transport"
            QTest.qWait(10)

    def dialog_exec(dialog):
        wait_for(lambda: dialog.output.count() == 2 and dialog.future is None)
        assert not dialog.play_button.isEnabled() and not opened
        dialog.output.setCurrentIndex(1)
        dialog.play_button.click()
        wait_for(lambda: any(value.type == "note_on" for value in packets))
        dialog.stop_button.click()
        wait_for(lambda: closed.is_set() and dialog.future is None)
        assert opened == [("Virtual fixture", False)]
        assert packets[-1] == msg("note_off", note=57, velocity=0)
        assert not any(item.type == "note_on" and item.note == 62 for item in packets)
        dialog.close()
        return 0

    def window_exec(_):
        window, = [item for item in app.topLevelWidgets()
                   if isinstance(item, QMainWindow) and item.isVisible()]
        try:
            action, = [item for item in window.findChildren(QAction) if "Play to MIDI" in item.text()]
            action.trigger()
            assert path.read_bytes() == before and window.controller.project.revision == 0
        finally:
            window.close()
        return 0

    monkeypatch.setattr(MidiPlaybackDialog, "exec", dialog_exec)
    monkeypatch.setattr(QApplication, "exec", window_exec)
    assert desktop_main([str(path)]) == 0
