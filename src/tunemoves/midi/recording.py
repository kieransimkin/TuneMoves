"""Non-destructive live MIDI capture on the canonical project tempo clock."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass
from fractions import Fraction
import math
from threading import Event, Lock
from time import monotonic_ns

from tunemoves.core import MidiEvent, Project, Track
from tunemoves.core.timing import require_int
from . import devices

_CHANNEL = frozenset(("note_on", "note_off", "control_change", "program_change",
                      "polytouch", "aftertouch", "pitchwheel"))
MAX_EVENTS = 50_000
MAX_SECONDS = 1_800


@dataclass(frozen=True)
class CapturedEvent:
    nanoseconds: int
    message: dict


@dataclass(frozen=True)
class MidiTake:
    events: tuple[CapturedEvent, ...]
    duration_ns: int
    reason: str


class CaptureBuffer:
    """A callback can collect only bounded channel MIDI from the armed port."""
    def __init__(self, *, seconds=MAX_SECONDS, max_events=MAX_EVENTS, clock=monotonic_ns):
        if type(seconds) not in (float, int) or not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
            raise ValueError(f"Capture duration must be positive and at most {MAX_SECONDS} seconds.")
        self.length = round(seconds * 1_000_000_000)
        if not self.length:
            raise ValueError("Capture duration is below clock precision.")
        self.capacity = require_int(max_events, "capture event limit", 1, MAX_EVENTS)
        self.clock = clock
        self.lock = Lock()
        self.origin = None
        self.stop_at = None
        self.reason = None
        self.events = []
        self.finished = Event()

    def arm(self):
        with self.lock:
            if self.stop_at is None and self.origin is None:
                self.origin = self.clock()

    def _elapsed(self):
        return min(self.length, max(0, self.clock() - self.origin)) if self.origin is not None else 0

    def _finish(self, stamp, reason):
        self.stop_at = stamp
        self.reason = reason
        self.finished.set()

    def receive(self, message):
        if message.type not in _CHANNEL or message.is_meta:
            return
        with self.lock:
            if self.origin is None or self.stop_at is not None:
                return
            stamp = max(self.events[-1].nanoseconds if self.events else 0, self._elapsed())
            if stamp >= self.length:
                self._finish(self.length, "time limit")
                return
            data = message.dict()
            data.pop("time", None)  # Driver time is not the host monotonic clock.
            self.events.append(CapturedEvent(stamp, data))
            if len(self.events) >= self.capacity:
                self._finish(stamp, "event limit")

    def check_limit(self):
        with self.lock:
            if self.stop_at is None and self.origin is not None and self._elapsed() >= self.length:
                self._finish(self.length, "time limit")

    def stop(self, reason="stopped"):
        with self.lock:
            if self.stop_at is None:
                elapsed = self._elapsed()
                self._finish(max(elapsed, self.events[-1].nanoseconds if self.events else 0),
                             "time limit" if elapsed >= self.length else reason)

    def status(self):
        with self.lock:
            return len(self.events), (self._elapsed() if self.stop_at is None else self.stop_at), self.reason

    def take(self):
        with self.lock:
            if self.stop_at is None:
                raise RuntimeError("Stop recording before reviewing the take.")
            return MidiTake(tuple(self.events), self.stop_at, self.reason)


def record_live(name: str, buffer: CaptureBuffer) -> MidiTake:
    """Own the selected input for one session; never open outputs or forward MIDI."""
    if buffer.finished.is_set():
        return buffer.take()
    try:
        with devices.open_input(name, callback=buffer.receive):
            buffer.arm()
            while not buffer.finished.wait(0.02):
                buffer.check_limit()
    finally:
        buffer.stop()
    return buffer.take()


class _TakeClock:
    """Map host time to the musical clock without scanning all tempos per event."""
    def __init__(self, tempo_map, start_tick):
        self.start_tick = start_tick
        periods, changes = [], [Fraction(0)]
        last_tick = None
        for change in tempo_map.changes:
            if last_tick is not None:
                changes.append(changes[-1] + (change.tick - last_tick) * periods[-1])
            periods.append(Fraction(change.microseconds_per_beat, tempo_map.ticks_per_beat * 1_000_000))
            last_tick = change.tick
        self.periods, self.changes = periods, changes
        self.ticks = [change.tick for change in tempo_map.changes]
        i = bisect_right(self.ticks, start_tick) - 1
        self.start = changes[i] + (start_tick - self.ticks[i]) * periods[i]

    def tick(self, nanoseconds):
        time = self.start + Fraction(nanoseconds, 1_000_000_000)
        i = bisect_right(self.changes, time) - 1
        return round(self.ticks[i] + (time - self.changes[i]) / self.periods[i])


def take_track(project: Project, take: MidiTake, *, name="Recorded MIDI take", start_tick=0) -> Track:
    """Retain performance messages and close held notes/pedals at Stop."""
    start_tick = require_int(start_tick, "recording start tick", 0, 2**53 - 1)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 128:
        raise ValueError("Choose a take name of 1–128 characters.")
    name = name.strip()
    if not take.events:
        raise ValueError("No MIDI performance messages were recorded.")
    if len(take.events) > MAX_EVENTS:
        raise ValueError("This recording exceeds the permitted number of MIDI events.")
    clock = _TakeClock(project.tempo_map, start_tick)
    active = defaultdict(deque)
    held_pedals = set()
    events = []
    latest = start_tick
    for item in take.events:
        tick = max(latest, clock.tick(item.nanoseconds))
        data = dict(item.message)
        kind, channel = data["type"], data["channel"]
        if kind not in _CHANNEL:
            raise ValueError("Capture contains a non-performance MIDI message.")
        if kind in {"note_on", "note_off"}:
            key = (channel, data["note"])
            if kind == "note_on" and data.get("velocity", 0) > 0:
                active[key].append(tick)
            elif active[key]:
                active[key].popleft()
            else:
                # A pre-record key release must not become an unmatched note.
                continue
        elif kind == "control_change" and data["control"] in {64, 66}:
            key = (channel, data["control"])
            if data["value"] >= 64:
                held_pedals.add(key)
            else:
                held_pedals.discard(key)
        events.append(MidiEvent(tick, data))
        latest = tick
    if not events:
        raise ValueError("Only unmatched note releases were recorded.")
    end_tick = max(latest, clock.tick(take.duration_ns))
    released = 0
    for (channel, note), starts in active.items():
        for onset in starts:
            events.append(MidiEvent(max(end_tick, onset + 1), {"type": "note_off", "channel": channel,
                                                             "note": note, "velocity": 0}))
            released += 1
    for channel, pedal in sorted(held_pedals):
        events.append(MidiEvent(end_tick, {"type": "control_change", "channel": channel,
                                         "control": pedal, "value": 0}))
    events.sort(key=lambda event: event.tick)
    if project.tempo_map.to_seconds(events[-1].tick) > 604800:
        raise ValueError("The captured performance must end within seven days of project time.")
    return Track(name=name, events=events, metadata={"midi_capture": {
        "duration_ns": take.duration_ns, "start_tick": start_tick, "stop_reason": take.reason,
        "released_notes": released, "released_pedals": len(held_pedals),
    }})
