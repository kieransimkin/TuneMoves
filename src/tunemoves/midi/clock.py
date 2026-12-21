"""Exact MIDI 1.0 sync positions on the authored quarter-note clock."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

import mido

CLOCKS_PER_QUARTER = 24
CLOCKS_PER_POSITION = 6
LEAD_IN_PULSES = 6
# Allow the receiver time to latch a transport command before its first pulse.
TRANSPORT_GAP_NS = 2_000_000
POSITION_GAP_NS = 10_000_000


@dataclass(frozen=True)
class ClockSync:
    first_period_ns: int
    song_position: int

    @property
    def cue_ns(self):
        after_last = POSITION_GAP_NS if self.song_position else TRANSPORT_GAP_NS
        return max(LEAD_IN_PULSES * self.first_period_ns,
                   (LEAD_IN_PULSES - 1) * self.first_period_ns + after_last)


def plan_clock(tempo, start, end, max_events):
    """Return pre-roll and a bounded iterator of half-open, exact pulse ticks."""
    per_clock = Fraction(tempo.ticks_per_beat, CLOCKS_PER_QUARTER)
    position = Fraction(start) / (CLOCKS_PER_POSITION * per_clock)
    if position.denominator != 1 or not 0 <= position <= 0x3FFF:
        raise ValueError("MIDI Clock needs a start on a sixteenth-note boundary within Song Position Pointer range.")
    pulses = ceil((end - start) / per_clock)
    if pulses < 1:
        raise ValueError("MIDI Clock needs a playback range with positive duration.")
    if pulses + LEAD_IN_PULSES + 3 > max_events:
        raise ValueError("MIDI Clock exceeds the message limit; select a shorter playback range.")
    changes = tempo.changes
    for index, change in enumerate(changes):
        next_tick = changes[index + 1].tick if index + 1 < len(changes) else end
        if change.tick < end and next_tick > start and change.microseconds_per_beat < 48_000:
            raise ValueError("MIDI Clock does not support tempos above 1250 BPM.")
    first_tempo = next(change.microseconds_per_beat for change in reversed(changes) if change.tick <= start)
    sync = ClockSync(round(Fraction(first_tempo * 1000, CLOCKS_PER_QUARTER)), int(position))
    pulse = mido.Message("clock")
    return sync, ((start + index * per_clock, pulse) for index in range(pulses))
