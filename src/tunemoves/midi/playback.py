"""Monotonic, non-destructive playback to one explicitly selected MIDI port."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from heapq import merge
from itertools import chain
from threading import Event
from time import monotonic_ns

import mido

from tunemoves.core import mixer_settings
from tunemoves.core.arrangement import CLIPS
from tunemoves.core.meter import MeterMap
from tunemoves.core.sections import sections
from tunemoves.core.timing import require_int
from . import devices
from .clock import ClockSync, LEAD_IN_PULSES, POSITION_GAP_NS, TRANSPORT_GAP_NS, plan_clock

MAX_MESSAGES = 200_000
MAX_SECONDS = 1_800
MAX_REPEATS = 64
_ALLOWED = frozenset(("note_on", "note_off", "control_change", "program_change",
                      "polytouch", "aftertouch", "pitchwheel"))
# Data-entry/RPN/NRPN and channel-mode state cannot be reconstructed from only
# the last value of an individual CC. They are played in-range but not chased.
_CHASE_CONTROLLERS = frozenset((1, 2, 4, 5, 7, 8, 10, 11, 12, 13, 64, 65, 66, 67, 68, 69,
                               *range(70, 84), *range(91, 96)))
_PEDALS = frozenset((64, 66, 69))


@dataclass(frozen=True)
class Scheduled:
    offset_ns: int
    message: mido.Message


@dataclass(frozen=True)
class PlaybackPlan:
    setup: tuple[mido.Message, ...]
    events: tuple[Scheduled, ...]
    duration_ns: int
    shared_channels: tuple[int, ...]
    start_tick: int = 0
    sync: ClockSync | None = None


@dataclass(frozen=True)
class PlaybackResult:
    sent: int
    stopped: bool
    passes_completed: int = 0
    clock_pulses: int = 0
    cue_pulses: int = 0


@dataclass(frozen=True)
class PassPosition:
    index: int
    started_at_ns: int | None


def _positive(msg):
    return msg.type == "note_on" and msg.velocity > 0


def _release(msg):
    return msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0)


def _chased(prefix, channels):
    """Restore bank/program and common channel controls, never held notes."""
    state = {channel: {} for channel in channels}
    for _, msg in prefix:
        current = state.get(msg.channel)
        if current is None:
            continue
        if msg.type == "control_change":
            if msg.control in {0, 32}:
                current[msg.control] = msg
            elif msg.control == 121:
                # Reset All Controllers clears chased controller/expression
                # state, not the bank or program.
                state[msg.channel] = {k: v for k, v in current.items()
                                      if k in {0, 32, "program", "program_bank"}}
            elif msg.control in _CHASE_CONTROLLERS:
                current[msg.control] = msg
        elif msg.type == "program_change":
            current["program"] = msg
            current["program_bank"] = tuple(current[k] for k in (0, 32) if k in current)
        elif msg.type in {"pitchwheel", "aftertouch"}:
            current[msg.type] = msg
    setup = []
    for channel in sorted(state):
        current = state[channel]
        saved_bank = current.get("program_bank", ())
        if "program" in current:
            setup.extend(saved_bank)
            setup.append(current["program"])
        setup.extend(current[k] for k in (0, 32) if k in current and current[k] not in saved_bank)
        setup.extend(current[k] for k in sorted(_CHASE_CONTROLLERS) if k in current)
        setup.extend(current[k] for k in ("pitchwheel", "aftertouch") if k in current)
    return tuple(setup)


def _schedule(clock, events, start):
    """Walk stepped tempo segments once, retaining rational elapsed time."""
    changes = clock.changes
    origin = clock.seconds_fraction(start)
    i, tick, seconds = 0, 0, Fraction(0)
    for target, msg in events:
        while i + 1 < len(changes) and changes[i + 1].tick <= target:
            edge = changes[i + 1].tick
            seconds += Fraction((edge - tick) * changes[i].microseconds_per_beat,
                                clock.ticks_per_beat * 1_000_000)
            tick = edge
            i += 1
        seconds += Fraction((target - tick) * changes[i].microseconds_per_beat,
                            clock.ticks_per_beat * 1_000_000)
        tick = target
        yield Scheduled(round((seconds - origin) * 1_000_000_000), msg)


def resolve_range(project, *, start_tick=None, end_tick=None, start_bar=None, end_bar=None, section=None):
    """Resolve one exclusive range by ticks, authored bars or a section ID/name."""
    if section is not None:
        if any(value is not None for value in (start_tick, end_tick, start_bar, end_bar)):
            raise ValueError("Choose a section or a tick/bar range, not both.")
        items = sections(project)
        keyed = [item for item in items if item.id == section]
        matches = keyed or [item for item in items if item.name == section]
        if not matches:
            raise ValueError(f"No arrangement section matches {section!r}.")
        if len(matches) != 1:
            raise ValueError("More than one section has that name; use its section ID.")
        return matches[0].start_tick, matches[0].end_tick
    if start_bar is not None or end_bar is not None:
        if start_tick is not None or end_tick is not None:
            raise ValueError("Choose a bar range or a tick range, not both.")
        meter = MeterMap(project.meter_changes, project.ticks_per_beat)

        def bar_tick(bar):
            require_int(bar, "playback bar", 1, 1_000_000)
            tick = meter.bar_start(bar)
            if tick.denominator != 1:
                raise ValueError("That bar starts between MIDI ticks at this project resolution.")
            return int(tick)

        return bar_tick(1 if start_bar is None else start_bar), None if end_bar is None else bar_tick(end_bar)
    return 0 if start_tick is None else start_tick, end_tick


def validate_passes(duration_ns, passes):
    require_int(passes, "MIDI playback passes", 1, MAX_REPEATS)
    if passes > 1 and duration_ns <= 0:
        raise ValueError("Choose a non-zero playback range before repeating it.")
    if duration_ns * passes > MAX_SECONDS * 1_000_000_000:
        raise ValueError("MIDI playback is limited to 30 minutes total, including repeats.")


def planned_total_ns(plan, passes):
    """Nominal wall duration, including clock cue time but not driver overhead."""
    per_pass = plan.duration_ns + (plan.sync.cue_ns if plan.sync else 0)
    return per_pass * passes


def _validate_plan(plan, passes):
    validate_passes(plan.duration_ns, passes)
    if planned_total_ns(plan, passes) > MAX_SECONDS * 1_000_000_000:
        raise ValueError("MIDI playback is limited to 30 minutes total, including clock cue time.")
    if plan.sync:
        # Conservatively bound cleanup as well as the score packets and the
        # clock/transport packets. Any note-on or pedal-on can need a release.
        release_budget = sum(
            _positive(msg) or (msg.type == "control_change" and msg.control in _PEDALS and msg.value >= 64)
            for msg in chain(plan.setup, (item.message for item in plan.events))
        )
        per_pass = len(plan.setup) + len(plan.events) + release_budget + LEAD_IN_PULSES + 3
        if per_pass * passes > MAX_MESSAGES:
            raise ValueError("Clocked playback exceeds the total MIDI message limit; shorten the range or use fewer passes.")


def score_rows(project, start, end, *, chase, exclusive):
    """Collect channel events in stable score order with the playback mute/solo rules."""
    tracks = [(track, mixer_settings(track)) for track in project.tracks if CLIPS not in track.metadata]
    solo = any(settings["solo"] for _, settings in tracks)
    prefix, selected = [], []
    sharing = Counter()
    for track, settings in tracks:
        if settings["mute"] or (solo and not settings["solo"]):
            continue
        used = set()
        for event in track.events:
            if event.tick > end or (exclusive and event.tick == end):
                break
            if event.is_meta or event.message.get("type") not in _ALLOWED:
                continue
            if event.tick < start and not chase:
                continue
            msg = event.to_message()
            if event.tick < start:
                prefix.append((event.tick, msg))
            else:
                selected.append((event.tick, msg))
                used.add(msg.channel)
            if len(selected) + len(prefix) > MAX_MESSAGES:
                raise ValueError("Playback exceeds the MIDI message limit; select a shorter range.")
        sharing.update(used)
    prefix.sort(key=lambda entry: entry[0])
    selected.sort(key=lambda entry: entry[0])
    return prefix, selected, sharing


def plan_playback(project, *, start_tick=None, end_tick=None, start_bar=None, end_bar=None,
                  section=None, chase=True, passes=1, send_clock=False):
    """Use authored MIDI messages and track mute/solo; do not load instruments."""
    start_tick, end_tick = resolve_range(project, start_tick=start_tick, end_tick=end_tick,
                                        start_bar=start_bar, end_bar=end_bar, section=section)
    start = require_int(start_tick, "playback start tick", 0, 2**53 - 1)
    if type(chase) is not bool:
        raise ValueError("MIDI chase must be enabled or disabled.")
    if type(send_clock) is not bool:
        raise ValueError("MIDI Clock must be enabled or disabled.")
    clock = project.tempo_map
    end = (project.midi_duration_ticks if end_tick is None else
           require_int(end_tick, "playback end tick", 0, 2**53 - 1))
    if end < start or (end == start and end_tick is not None):
        raise ValueError("Choose a playback range with an end after its start.")
    duration = round((clock.seconds_fraction(end) - clock.seconds_fraction(start)) * 1_000_000_000)
    validate_passes(duration, passes)
    prefix, selected, sharing = score_rows(project, start, end, chase=chase, exclusive=end_tick is not None)
    if not selected and not send_clock:
        raise ValueError("No MIDI performance events in this range after mute and solo.")
    sync = None
    events = selected
    if send_clock:
        sync, pulses = plan_clock(clock, start, end, MAX_MESSAGES - len(selected) - len(prefix))
        # At the same score tick, send the clock pulse before channel messages.
        events = merge(pulses, selected, key=lambda entry: entry[0])
    plan = PlaybackPlan(_chased(prefix, set(sharing)),
                        tuple(_schedule(clock, events, start)), duration,
                        tuple(channel for channel, copies in sorted(sharing.items()) if copies > 1), start, sync)
    _validate_plan(plan, passes)
    return plan


class OwnedMidiOutput:
    """Remember only this session’s possibly accepted note and pedal state."""

    def __init__(self, port):
        self.port = port
        self.keys = Counter()
        self.pedals = set()
        self.sent = 0

    def emit(self, msg):
        key = (getattr(msg, "channel", None), getattr(msg, "note", None))
        # Record possible state before a driver can fail after accepting a byte.
        if _positive(msg):
            self.keys[key] += 1
        elif _release(msg) and not self.keys[key]:
            return  # Never release a note the transport didn't start.
        elif msg.type == "control_change" and msg.control in _PEDALS and msg.value >= 64:
            self.pedals.add((msg.channel, msg.control))
        self.port.send(msg)
        if _release(msg):
            self.keys[key] -= 1
            if not self.keys[key]:
                del self.keys[key]
        if msg.type == "control_change":
            if msg.control in _PEDALS and msg.value < 64:
                self.pedals.discard((msg.channel, msg.control))
            elif msg.control == 121:
                self.pedals.difference_update((msg.channel, control) for control in _PEDALS)
        self.sent += 1

    def release(self, extra=(), original_error=None):
        failures = []
        cleanup = list(extra)
        cleanup.extend(
            mido.Message("control_change", channel=channel, control=control, value=0)
            for channel, control in sorted(self.pedals)
        )
        cleanup.extend(mido.Message("note_off", channel=channel, note=pitch, velocity=0)
                       for (channel, pitch), count in sorted(self.keys.items()) for _ in range(count))
        for msg in cleanup:
            try:
                self.port.send(msg)
            except Exception as error:
                failures.append(error)
        self.keys.clear()
        self.pedals.clear()
        if failures:
            message = ("The MIDI output failed during transport cleanup; "
                       "stop the receiving device and use its panic control if notes remain held.")
            if original_error is not None:
                original_error.add_note(message)
            else:
                raise RuntimeError(message) from failures[0]

def play_plan(plan, port, *, stop=None, clock=monotonic_ns, wait=None, on_progress=None, on_pass=None, passes=1):
    """Send using absolute deadlines, releasing only this session's notes and pedals."""
    _validate_plan(plan, passes)
    stop = stop if stop is not None else Event()
    wait = wait if wait is not None else stop.wait
    output = OwnedMidiOutput(port)
    emit = output.emit
    unclocked_epoch = None
    completed = 0
    running_pulses = 0
    cue_pulses = 0
    transport_started = False
    original_error = None

    def reached(deadline):
        while not stop.is_set():
            remaining = deadline - clock()
            if remaining <= 0:
                return True
            wait(remaining / 1_000_000_000)
        return False

    def arm_transport():
        nonlocal transport_started, cue_pulses
        sync = plan.sync
        epoch = clock()
        for pulse in range(LEAD_IN_PULSES):
            if not reached(epoch + pulse * sync.first_period_ns) or stop.is_set():
                return False
            emit(mido.Message("clock"))
            cue_pulses += 1
        ready = epoch + LEAD_IN_PULSES * sync.first_period_ns
        if sync.song_position:
            if not reached(ready - POSITION_GAP_NS) or stop.is_set():
                return False
            emit(mido.Message("songpos", pos=sync.song_position))
            ready = max(ready, clock() + POSITION_GAP_NS)
        if not reached(ready - TRANSPORT_GAP_NS) or stop.is_set():
            return False
        # A driver may raise after accepting Start/Continue, so arrange for Stop first.
        transport_started = True
        emit(mido.Message("continue" if sync.song_position else "start"))
        return reached(max(ready, clock() + TRANSPORT_GAP_NS))

    def release_owned():
        nonlocal transport_started
        extra = (mido.Message("stop"),) if transport_started else ()
        transport_started = False
        output.release(extra, original_error)

    try:
        for index in range(passes):
            if stop.is_set():
                break
            if on_pass:
                on_pass(PassPosition(index, None))
            # Chase after any scoped releases at the previous boundary.
            # In clock mode every pass is an explicit receiver re-cue.
            for msg in plan.setup:
                if stop.is_set():
                    break
                emit(msg)
            if stop.is_set():
                break
            offset = index * plan.duration_ns
            if plan.sync:
                if not arm_transport():
                    break
                pass_start = clock()
            else:
                if unclocked_epoch is None:
                    unclocked_epoch = clock()
                pass_start = unclocked_epoch + offset
            if on_pass:
                on_pass(PassPosition(index, pass_start))
            if on_progress:
                on_progress(offset, output.sent)
            for item in plan.events:
                if not reached(pass_start + item.offset_ns) or stop.is_set():
                    break
                emit(item.message)
                if item.message.type == "clock":
                    running_pulses += 1
                if on_progress:
                    on_progress(offset + item.offset_ns, output.sent)
            if not reached(pass_start + plan.duration_ns) or stop.is_set():
                break
            release_owned()
            completed += 1
    except BaseException as error:
        original_error = error
        raise
    finally:
        release_owned()
    return PlaybackResult(output.sent, stop.is_set(), completed, running_pulses, cue_pulses)


def play_live(name, plan, *, stop=None, on_progress=None, on_pass=None, passes=1):
    _validate_plan(plan, passes)
    if stop is not None and stop.is_set():
        return PlaybackResult(0, True)
    with devices.open_output(name, autoreset=False) as port:
        return play_plan(plan, port, stop=stop, on_progress=on_progress, on_pass=on_pass, passes=passes)
