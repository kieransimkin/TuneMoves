"""Follow a local MIDI clock without echoing transport or rendering audio."""
from bisect import bisect_left
from collections import Counter, deque
from dataclasses import dataclass
from itertools import islice
from math import ceil, isfinite
from queue import Empty, Full, Queue
from statistics import median
from threading import Event
from time import monotonic_ns

from tunemoves.core.timing import require_int
from . import devices
from .clock import CLOCKS_PER_POSITION, CLOCKS_PER_QUARTER
from .playback import MAX_MESSAGES, MAX_SECONDS, OwnedMidiOutput, _chased, resolve_range, score_rows

QUEUE_CAPACITY = 2048
MAX_MESSAGES_PER_PULSE = 256
ACCEPTED = frozenset(("clock", "start", "stop", "continue", "songpos"))


@dataclass(frozen=True)
class FollowPlan:
    rows: tuple
    pulses: tuple[int, ...]
    first_row: int
    first_pulse: int
    end_pulse: int
    channels: frozenset[int]
    chase: bool


@dataclass(frozen=True)
class FollowStatus:
    phase: str
    pulse: int | None
    bpm: float | None
    sent: int
    clocks: int


def plan_follow(project, *, start_tick=None, end_tick=None, start_bar=None, end_bar=None,
                section=None, chase=True):
    """Use absolute MIDI clock pulses, rounding each tick forward."""
    start, end = resolve_range(project, start_tick=start_tick, end_tick=end_tick,
                               start_bar=start_bar, end_bar=end_bar, section=section)
    require_int(start, "playback start tick", 0, 2**53 - 1)
    explicit = end is not None
    end = project.midi_duration_ticks if not explicit else require_int(end, "playback end tick", 0, 2**53 - 1)
    if end < start or (explicit and end == start):
        raise ValueError("Choose a playback range with an end after its start.")
    if type(chase) is not bool:
        raise ValueError("MIDI chase must be enabled or disabled.")
    _, selected, _ = score_rows(project, 0, end, chase=False, exclusive=explicit)
    ppq = project.ticks_per_beat

    def pulse(tick):
        return (tick * CLOCKS_PER_QUARTER + ppq - 1) // ppq

    first_pulse, end_pulse = pulse(start), pulse(end) + (not explicit)
    first_row = bisect_left(tuple(tick for tick, _ in selected), start)
    pulses = tuple(pulse(tick) for tick, _ in selected)
    last_row = bisect_left(pulses, end_pulse)
    if not first_row < last_row:
        raise ValueError("No playable MIDI events on the clock grid in this range after mute and solo.")
    if max(Counter(pulses[first_row:last_row]).values()) > MAX_MESSAGES_PER_PULSE:
        raise ValueError("Too many MIDI messages on one incoming clock pulse; simplify or shorten the score.")
    return FollowPlan(tuple(selected), pulses, first_row, first_pulse, end_pulse,
                      frozenset(msg.channel for _, msg in selected[first_row:last_row]), chase)


def _seconds(value, name, low, high):
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high} seconds.")
    return ceil(value * 1_000_000_000)


class ClockFollower:
    """Transport state; all output I/O stays on one worker."""

    def __init__(self, plan, port, *, clock_timeout=1, stop=None):
        self.plan, self.stop = plan, stop
        self.output = OwnedMidiOutput(port)
        self.timeout_ns = _seconds(clock_timeout, "Clock timeout", 0.25, 5)
        self.next = self.pulse = None
        self.phase = "waiting"
        self.previous_clock = self.last = self.bpm = None
        self.intervals = deque(maxlen=24)
        self.clocks = 0
        self.row = self.reason = None

    def status(self):
        return FollowStatus(self.reason or self.phase, self.pulse, self.bpm, self.output.sent, self.clocks)

    def finish(self, reason):
        self.reason = reason
        self.output.release()

    def check(self, now):
        if self.stop is not None and self.stop.is_set() and self.reason is None:
            self.finish("cancelled")
        if self.reason is None and self.last is not None and now - self.last >= self.timeout_ns:
            self.finish("clock_lost")

    def _position(self, pos, now):
        self.output.release()
        self.next = self.pulse = pos
        self.row = self.previous_clock = self.bpm = None
        self.intervals.clear()
        self.last = now
        self.phase = "running" if now is not None else "paused"

    def _send(self, msg):
        if self.stop is not None and self.stop.is_set():
            self.finish("cancelled")
            return False
        if self.output.sent >= MAX_MESSAGES:
            self.finish("message_limit")
            return False
        self.output.emit(msg)
        return True

    def receive(self, message, now):
        self.check(now)
        if self.reason is not None:
            return
        kind = message.type
        if kind == "start":
            self._position(0, now)
        elif kind == "songpos":
            self._position(message.pos * CLOCKS_PER_POSITION, None)
        elif kind == "continue" and self.next is not None and self.phase != "running":
            self._position(self.next, now)
        elif kind == "stop" and self.next is not None:
            self._position(self.next, None)
        elif kind == "clock" and self.phase == "running":
            self.last = now
            previous, self.previous_clock = self.previous_clock, now
            if previous is not None and now > previous:
                self.intervals.append(now - previous)
                if len(self.intervals) >= 3:
                    self.bpm = round(60_000_000_000 / (CLOCKS_PER_QUARTER * median(self.intervals)), 1)
            self.pulse = self.next
            self.next += 1
            self.clocks += 1
            if self.pulse >= self.plan.end_pulse:
                self.finish("range_complete")
                return
            if self.pulse < self.plan.first_pulse:
                return
            if self.row is None:
                self.row = bisect_left(self.plan.pulses, self.pulse, lo=self.plan.first_row)
                if self.plan.chase:
                    for msg in _chased(islice(self.plan.rows, self.row), self.plan.channels):
                        if not self._send(msg):
                            return
            while self.row < len(self.plan.rows) and self.plan.pulses[self.row] == self.pulse:
                msg = self.plan.rows[self.row][1]
                self.row += 1
                if not self._send(msg):
                    return


def follow_live(input_name, output_name, plan, *, seconds=300, clock_timeout=1,
                stop=None, on_status=None, clock=monotonic_ns):
    """Arm two explicit ports; the callback only queues clock packets."""
    if not input_name.strip() or not output_name.strip() or input_name == output_name:
        raise ValueError("Choose distinct, explicit MIDI clock input and performance output ports.")
    limit_ns = _seconds(seconds, "Session duration", 0.25, MAX_SECONDS)
    _seconds(clock_timeout, "Clock timeout", 0.25, 5)
    stop = stop if stop is not None else Event()
    if stop.is_set():
        return FollowStatus("cancelled", None, None, 0, 0)
    queue = Queue(maxsize=QUEUE_CAPACITY)
    overflow = Event()

    def callback(message):
        if message.type in ACCEPTED and not stop.is_set():
            try:
                queue.put_nowait((message, clock()))
            except Full:
                overflow.set()

    with devices.open_output(output_name, autoreset=False) as port:
        follower = ClockFollower(plan, port, clock_timeout=clock_timeout, stop=stop)
        original_error = None
        try:
            with devices.open_input(input_name, callback=callback):
                end_at = clock() + limit_ns
                while follower.reason is None:
                    if stop.is_set():
                        follower.finish("cancelled")
                    elif overflow.is_set():
                        follower.finish("input_overrun")
                    elif clock() >= end_at:
                        follower.finish("session_limit")
                    else:
                        try:
                            message, at = queue.get(timeout=0.02)
                        except Empty:
                            follower.check(clock())
                        else:
                            if overflow.is_set() or clock() - at >= follower.timeout_ns:
                                follower.finish("input_overrun")
                            else:
                                follower.receive(message, at)
                    if on_status:
                        on_status(follower.status())
        except BaseException as error:
            original_error = error
            raise
        finally:
            follower.output.release(original_error=original_error)
    return follower.status()
