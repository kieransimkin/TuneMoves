"""Authored bar/beat positions, independent of the MIDI quarter-note clock."""
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate
from math import ceil

from .timing import MeterChange, _fraction, require_int

MAX_CHANGES = 4096
FIELDS = {"tick", "numerator", "denominator", "clocks_per_click", "notated_32nd_notes_per_beat", "groups"}
REQUIRED = {"tick", "numerator", "denominator"}


@dataclass(frozen=True, slots=True)
class BarPosition:
    bar: int
    beat: int
    beat_fraction: Fraction
    numerator: int
    denominator: int


class MeterMap:
    """A change starts a new bar, counting a truncated preceding bar once."""

    def __init__(self, changes, ppq):
        if not changes or changes[0].tick != 0:
            raise ValueError("A meter map must start at tick 0.")
        require_int(ppq, "ticks_per_beat", 1, 0x7FFF)
        self.changes = tuple(MeterChange(**change.to_dict()) for change in changes)
        for change in self.changes:
            change.validate()
        self.starts = tuple(change.tick for change in self.changes)
        self.units = tuple(Fraction(4 * ppq, change.denominator) for change in self.changes)
        bars = [1]
        for index in range(1, len(self.starts)):
            span = self.starts[index] - self.starts[index - 1]
            if span <= 0:
                raise ValueError("Meter changes must have increasing unique ticks.")
            bar_ticks = self.units[index - 1] * self.changes[index - 1].numerator
            bars.append(bars[-1] + ceil(span / bar_ticks))
        self.bars = tuple(bars)

    def position(self, tick):
        point = _fraction(tick, "meter position")
        index = bisect_right(self.starts, point) - 1
        meter = self.changes[index]
        units = (point - meter.tick) / self.units[index]
        bars, remainder = divmod(units, meter.numerator)
        beats, fraction = divmod(remainder, 1)
        return BarPosition(self.bars[index] + bars, beats + 1, fraction, meter.numerator, meter.denominator)

    def bar_start(self, bar):
        """Resolve a one-based authored bar number on the exact tick grid."""
        require_int(bar, "score bar", 1)
        index = bisect_right(self.bars, bar) - 1
        return self.starts[index] + (bar - self.bars[index]) * self.units[index] * self.changes[index].numerator

    def quarter_at_bar(self, bar, ppq):
        quarter, remainder = divmod(self.bar_start(bar), ppq)
        if remainder:
            raise ValueError("That bar starts between quarter notes. Choose a quarter-aligned bar "
                             "or use the manual quarter-note workflow.")
        return quarter

    def uses_groups(self, tick):
        """Whether the active signature at this tick has authored grouping."""
        index = bisect_right(self.starts, _fraction(tick, "meter position")) - 1
        return self.changes[index].groups is not None

    def group_beats(self, start, end):
        """Yield exact group starts; blank signatures use their written beat units."""
        start = _fraction(start, "meter window start")
        end = _fraction(end, "meter window end")
        index = bisect_right(self.starts, start) - 1
        while index < len(self.starts) and self.starts[index] < end:
            change = self.changes[index]
            anchor = change.tick
            unit = self.units[index]
            limit = min(end, self.starts[index + 1]) if index + 1 < len(self.starts) else end
            if change.groups is None:
                offsets = range(change.numerator)
            else:
                offsets = tuple(accumulate((0, *change.groups[:-1])))
            bar_span = change.numerator * unit
            bar_start = anchor + max(0, (start - anchor) // bar_span) * bar_span
            while bar_start < limit:
                for offset in offsets:
                    tick = bar_start + offset * unit
                    if tick >= limit:
                        break
                    if tick >= start:
                        yield tick, offset == 0
                bar_start += bar_span
            index += 1

    def beats(self, start, end):
        """Yield (exact PPQ tick, is_bar_start) within a half-open tick window."""
        start = _fraction(start, "meter window start")
        end = _fraction(end, "meter window end")
        index = bisect_right(self.starts, start) - 1
        while index < len(self.starts) and self.starts[index] < end:
            anchor = self.starts[index]
            unit = self.units[index]
            limit = min(end, self.starts[index + 1]) if index + 1 < len(self.starts) else end
            number = max(0, ceil((start - anchor) / unit))
            tick = anchor + number * unit
            while tick < limit:
                yield tick, number % self.changes[index].numerator == 0
                number += 1
                tick = anchor + number * unit
            index += 1


def authored_changes(rows, ppq):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CHANGES:
        raise ValueError(f"An authored meter map must contain 1 to {MAX_CHANGES} changes.")
    changes = []
    for row in rows:
        if not isinstance(row, dict) or not REQUIRED <= set(row) <= FIELDS:
            raise ValueError("Meter rows require tick, numerator and denominator.")
        changes.append(MeterChange(**row))
    MeterMap(changes, ppq)
    return changes
