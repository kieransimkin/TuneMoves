"""MIDI Clock packet order and timing with a deterministic clock and fixture port."""
from contextlib import contextmanager
from fractions import Fraction
import json
from threading import Event

import pytest

from test_midi_playback import FakeTime, project_fixture
from tunemoves.cli import main
from tunemoves.core import TempoChange, new_project, save_project
from tunemoves.midi import devices, playback
from tunemoves.midi.playback import plan_playback, planned_total_ns, play_live, play_plan


def test_clock_pulses_use_exact_quarter_positions_across_tempo_changes():
    project = new_project("Odd PPQ")
    project.ticks_per_beat = 7
    project.tempo_changes = [TempoChange(0, 500_000), TempoChange(7, 600_000)]
    plan = plan_playback(project, end_tick=14, send_clock=True)
    assert len(plan.events) == 48 and plan.duration_ns == 1_100_000_000
    assert [item.offset_ns for item in plan.events] == [
        round(project.tempo_map.seconds_fraction(Fraction(7 * i, 24)) * 1_000_000_000)
        for i in range(48)
    ]
    assert plan.events[24].offset_ns == 500_000_000
    assert [item.message.bytes() for item in plan.events] == [[0xF8]] * 48


def test_note_interleaving_lead_in_and_stop_on_completion():
    project = project_fixture()
    plan = plan_playback(project, end_tick=960, send_clock=True)
    timer = FakeTime()
    result = play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    packets = [(at, message.bytes()) for at, message in timer.sent]
    assert [data for _, data in packets[:7]] == [[0xF8]] * 6 + [[0xFA]]
    start, clock = packets[6:8]
    assert clock[1] == [0xF8] and clock[0] - start[0] >= 2_000_000
    clock_times = [at for at, payload in packets[7:] if payload == [0xF8]]
    assert [at - clock[0] for at in clock_times] == [round(Fraction(500_000_000 * i, 24)) for i in range(48)]
    note_index = next(i for i, (_, data) in enumerate(packets) if data == [0x92, 57, 80])
    assert packets[note_index - 1][1] == [0xF8]
    assert packets[-2] == (clock[0] + 1_000_000_000, [0xFC])
    assert packets[-1][1] == [0x82, 62, 0]
    assert result.clock_pulses == 48 and result.passes_completed == 1


def test_later_start_uses_song_position_and_continue():
    plan = plan_playback(project_fixture(), start_tick=480, end_tick=960, send_clock=True)
    timer = FakeTime()
    play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    position, resume, pulse = timer.sent[11:14]  # Five chased channel messages; six lead-in pulses.
    assert position[1].bytes() == [0xF2, 4, 0]
    assert resume[1].bytes() == [0xFB]
    assert pulse[1].bytes() == [0xF8]
    assert pulse[0] - position[0] >= 10_000_000
    assert pulse[0] - resume[0] >= 2_000_000
    assert not any(packet.type == "start" for _, packet in timer.sent)


@pytest.mark.parametrize("after_start", [False, True])
def test_cancel_stops_only_transport_this_session_started(after_start):
    plan = plan_playback(project_fixture(), end_tick=960, send_clock=True)
    stop = Event()
    timer = FakeTime()

    class Port:
        def send(self, packet):
            timer.send(packet)
            if after_start and packet.type == "note_on" or not after_start and packet.type == "clock":
                stop.set()

    result = play_plan(plan, Port(), clock=timer.clock, wait=timer.wait, stop=stop)
    types = [packet.type for _, packet in timer.sent]
    assert result.stopped and result.passes_completed == 0
    if after_start:
        assert types.count("stop") == 1 and types[-2:] == ["stop", "note_off"]
    else:
        assert types == ["clock"]


def test_error_after_start_attempts_stop_before_closing():
    plan = plan_playback(project_fixture(), end_tick=960, send_clock=True)
    timer = FakeTime(fail_when=7)
    with pytest.raises(OSError, match="fake port disconnected"):
        play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    assert [packet.type for _, packet in timer.sent][-2:] == ["start", "stop"]


@pytest.mark.parametrize(("arguments", "reason"), [
    ({"start_tick": 481, "end_tick": 960}, "sixteenth-note"),
    ({"start_tick": 120 * 16384, "end_tick": 120 * 16384 + 480}, "Song Position"),
    ({"passes": 65}, "passes"),
])
def test_invalid_clock_settings_are_rejected_before_open(arguments, reason):
    with pytest.raises(ValueError, match=reason):
        plan_playback(project_fixture(), send_clock=True, **arguments)



@pytest.mark.parametrize("start, end, transport, position", [(0, 960, "start", None), (480, 1440, "continue", 4)])
def test_clocked_repeat_recues_each_pass_without_changing_score_clock(start, end, transport, position):
    plan = plan_playback(project_fixture(), start_tick=start, end_tick=end, send_clock=True, passes=3)
    timer = FakeTime()
    seen = []
    result = play_plan(plan, timer, clock=timer.clock, wait=timer.wait, passes=3, on_pass=seen.append)
    assert (result.passes_completed, result.clock_pulses, result.cue_pulses) == (3, 144, 18)
    assert [(p.index, p.started_at_ns is None) for p in seen] == [
        (index, cueing) for index in range(3) for cueing in (True, False)
    ]
    messages = timer.sent
    starts = [i for i, (_, p) in enumerate(messages) if p.type == transport]
    stops = [i for i, (_, p) in enumerate(messages) if p.type == "stop"]
    assert len(starts) == len(stops) == 3
    assert [p.pos for _, p in messages if p.type == "songpos"] == ([] if position is None else [position] * 3)
    wanted = [item.offset_ns for item in plan.events if item.message.type == "clock"]
    for pass_no, (first, last) in enumerate(zip(starts, stops, strict=True)):
        pulse_times = [t for t, packet in messages[first:last] if packet.type == "clock"]
        assert pulse_times[0] == seen[2 * pass_no + 1].started_at_ns
        assert [t - pulse_times[0] for t in pulse_times] == wanted
        assert messages[last][0] - pulse_times[0] == plan.duration_ns
        before_start = messages[(stops[pass_no - 1] + 1 if pass_no else 0):first]
        assert sum(p.type == "clock" for _, p in before_start) == 6
    assert planned_total_ns(plan, 3) == (plan.duration_ns + plan.sync.cue_ns) * 3


def test_stop_during_second_cue_does_not_start_another_pass():
    stop = Event()
    timer = FakeTime()
    plan = plan_playback(project_fixture(), end_tick=480, send_clock=True, passes=3)

    class Port:
        def send(self, msg):
            timer.send(msg)
            if msg.type == "clock" and any(p.type == "stop" for _, p in timer.sent):
                stop.set()

    result = play_plan(plan, Port(), clock=timer.clock, wait=timer.wait, passes=3, stop=stop)
    assert result.stopped and (result.passes_completed, result.clock_pulses, result.cue_pulses) == (1, 24, 7)
    assert [p.type for _, p in timer.sent].count("start") == 1
    assert [p.type for _, p in timer.sent][-3:] == ["stop", "note_off", "clock"]


def test_disconnect_during_second_start_attempts_its_stop_and_closes(monkeypatch):
    timer = FakeTime()
    plan = plan_playback(project_fixture(), end_tick=480, send_clock=True, passes=3)
    lifecycle = []
    starts = 0

    class Port:
        def send(self, packet):
            nonlocal starts
            timer.send(packet)
            if packet.type == "start":
                starts += 1
                if starts == 2:
                    raise OSError("second start disconnected")

    @contextmanager
    def open_output(name, *, autoreset):
        lifecycle.append((name, autoreset))
        try:
            yield Port()
        finally:
            lifecycle.append("closed")

    original = playback.play_plan
    monkeypatch.setattr(devices, "open_output", open_output)
    monkeypatch.setattr(playback, "play_plan", lambda plan, port, **kwargs:
                        original(plan, port, **kwargs, clock=timer.clock, wait=timer.wait))
    with pytest.raises(OSError, match="second start disconnected"):
        play_live("Clock fixture", plan, passes=3)
    assert lifecycle == [("Clock fixture", False), "closed"]
    assert [p.type for _, p in timer.sent][-2:] == ["start", "stop"]
    assert starts == 2


def test_clocked_plan_bounds_repeated_packets_and_cue_before_port_is_opened(monkeypatch):
    project = new_project("Clock only")
    plan = plan_playback(project, end_tick=240, send_clock=True)

    def not_opened(*args, **kwargs):
        pytest.fail("The port must not open on invalid totals")

    monkeypatch.setattr(devices, "open_output", not_opened)
    monkeypatch.setattr(playback, "MAX_MESSAGES", 30)
    with pytest.raises(ValueError, match="total MIDI message limit"):
        play_live("Clock fixture", plan, passes=2)
    monkeypatch.setattr(playback, "MAX_MESSAGES", 200_000)
    monkeypatch.setattr(playback, "MAX_SECONDS", 0.6)
    with pytest.raises(ValueError, match="including clock cue time"):
        play_live("Clock fixture", plan, passes=2)


def test_fast_later_cue_budget_includes_song_position_gap():
    project = new_project("Fast fixture")
    project.tempo_changes = [TempoChange(0, 50_000)]
    plan = plan_playback(project, start_tick=120, end_tick=480, send_clock=True)
    assert plan.sync.cue_ns == 5 * plan.sync.first_period_ns + 10_000_000
    timer = FakeTime()
    play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    position = next(at for at, msg in timer.sent if msg.type == "songpos")
    resume = next(at for at, msg in timer.sent if msg.type == "continue")
    first = min(at for at, msg in timer.sent if msg.type == "clock" and at > resume)
    assert first - position >= 10_000_000 and first - resume >= 2_000_000


def test_default_playback_does_not_send_transport():
    plan = plan_playback(project_fixture(), end_tick=960)
    timer = FakeTime()
    result = play_plan(plan, timer, clock=timer.clock, wait=timer.wait)
    assert result.clock_pulses == 0
    assert all(packet.type not in {"clock", "start", "stop", "songpos", "continue"} for _, packet in timer.sent)


def test_cli_clock_only_and_invalid_range(tmp_path, monkeypatch, capsys):
    path = save_project(new_project("Empty clock source"), tmp_path / "clock.json")
    before = path.read_bytes()
    timer = FakeTime()
    opened = []

    @contextmanager
    def open_output(name, *, autoreset):
        opened.append((name, autoreset))
        yield timer

    original = playback.play_plan

    def accelerated(plan, port, **kwargs):
        return original(plan, port, **kwargs, clock=timer.clock, wait=timer.wait)

    monkeypatch.setattr(playback, "play_plan", accelerated)
    monkeypatch.setattr(devices, "open_output", open_output)
    args = ["play-midi", str(path), "--output", "Fixture", "--midi-clock"]
    assert main([*args, "--start-tick", "1", "--end-tick", "480"]) == 2 and not opened
    assert main([*args, "--end-tick", "480"]) == 0
    assert opened == [("Fixture", False)]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["clock_pulses"] == 24 and receipt["passes_completed"] == 1
    assert [packet.bytes() for _, packet in timer.sent] == [[0xF8]] * 6 + [[0xFA]] + [[0xF8]] * 24 + [[0xFC]]
    timer.sent.clear()
    assert main([*args, "--end-tick", "480", "--passes", "3"]) == 0
    repeat = json.loads(capsys.readouterr().out)
    assert repeat["clock_pulses"] == 72 and repeat["cue_pulses"] == 18 and repeat["passes_completed"] == 3
    assert repeat["planned_total_ns"] > repeat["planned_score_ns"] == 1_500_000_000
    assert [p.type for _, p in timer.sent].count("start") == 3
    assert opened == [("Fixture", False)] * 2
    assert path.read_bytes() == before
