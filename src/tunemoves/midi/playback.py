"""Monotonic, non-destructive playback to one explicitly selected MIDI port."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from threading import Event
from time import monotonic_ns

import mido

from tunemoves.core import mixer_settings
from tunemoves.core.arrangement import CLIPS
from tunemoves.core.timing import require_int
from . import devices

MAX_MESSAGES = 200_000
MAX_SECONDS = 1_800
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


@dataclass(frozen=True)
class PlaybackResult:
    sent: int
    stopped: bool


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


def plan_playback(project, *, start_tick=0, end_tick=None, chase=True):
    """Use authored MIDI messages and track mute/solo; do not load instruments."""
    start = require_int(start_tick, "playback start tick", 0, 2**53 - 1)
    if type(chase) is not bool:
        raise ValueError("MIDI chase must be enabled or disabled.")
    clock = project.tempo_map
    end = (project.midi_duration_ticks if end_tick is None else
           require_int(end_tick, "playback end tick", 0, 2**53 - 1))
    if end < start or (end == start and end_tick is not None):
        raise ValueError("Choose a playback range with an end after its start.")
    duration = round((clock.seconds_fraction(end) - clock.seconds_fraction(start)) * 1_000_000_000)
    if duration > MAX_SECONDS * 1_000_000_000:
        raise ValueError("MIDI playback is limited to 30 minutes per pass.")
    tracks = [(track, mixer_settings(track)) for track in project.tracks if CLIPS not in track.metadata]
    solo = any(settings["solo"] for _, settings in tracks)
    prefix, selected = [], []
    sharing = Counter()
    for track, settings in tracks:
        if settings["mute"] or (solo and not settings["solo"]):
            continue
        used = set()
        for event in track.events:
            if event.tick > end or (end_tick is not None and event.tick == end):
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
    if not selected:
        raise ValueError("No MIDI performance events in this range after mute and solo.")
    prefix.sort(key=lambda entry: entry[0])
    selected.sort(key=lambda entry: entry[0])
    return PlaybackPlan(_chased(prefix, set(sharing)),
                        tuple(_schedule(clock, selected, start)), duration,
                        tuple(channel for channel, copies in sorted(sharing.items()) if copies > 1))


def play_plan(plan, port, *, stop=None, clock=monotonic_ns, wait=None, on_progress=None):
    """Send using absolute deadlines, releasing only this session's notes and pedals."""
    stop = stop if stop is not None else Event()
    wait = wait if wait is not None else stop.wait
    keys = Counter()
    pedals = set()
    sent = 0
    started = None
    original_error = None

    def emit(msg):
        nonlocal sent
        key = (msg.channel, getattr(msg, "note", None))
        # Record possible state before a driver can fail after accepting a byte.
        if _positive(msg):
            keys[key] += 1
        elif _release(msg) and not keys[key]:
            return  # Never release a note the transport didn't start.
        elif msg.type == "control_change" and msg.control in _PEDALS and msg.value >= 64:
            pedals.add((msg.channel, msg.control))
        port.send(msg)
        if _release(msg):
            keys[key] -= 1
            if not keys[key]:
                del keys[key]
        if msg.type == "control_change":
            if msg.control in _PEDALS and msg.value < 64:
                pedals.discard((msg.channel, msg.control))
            elif msg.control == 121:
                pedals.difference_update((msg.channel, control) for control in _PEDALS)
        sent += 1

    def reached(deadline):
        while not stop.is_set():
            remaining = deadline - clock()
            if remaining <= 0:
                return True
            wait(remaining / 1_000_000_000)
        return False

    try:
        for msg in plan.setup:
            if stop.is_set():
                break
            emit(msg)
        started = clock()
        if on_progress:
            on_progress(0, sent)
        for item in plan.events:
            if not reached(started + item.offset_ns) or stop.is_set():
                break
            emit(item.message)
            if on_progress:
                on_progress(item.offset_ns, sent)
        reached(started + plan.duration_ns)
    except BaseException as error:
        original_error = error
        raise
    finally:
        failures = []
        cleanup = [
            mido.Message("control_change", channel=channel, control=control, value=0)
            for channel, control in sorted(pedals)
        ]
        cleanup.extend(mido.Message("note_off", channel=channel, note=pitch, velocity=0)
                       for (channel, pitch), count in sorted(keys.items()) for _ in range(count))
        for msg in cleanup:
            try:
                port.send(msg)
            except Exception as error:
                failures.append(error)
        if failures:
            message = "The MIDI output failed while releasing notes; check the device and use its panic control."
            if original_error is not None:
                original_error.add_note(message)
            else:
                raise RuntimeError(message) from failures[0]
    return PlaybackResult(sent, stop.is_set())


def play_live(name, plan, *, stop=None, on_progress=None):
    if stop is not None and stop.is_set():
        return PlaybackResult(0, True)
    with devices.open_output(name, autoreset=False) as port:
        return play_plan(plan, port, stop=stop, on_progress=on_progress)
