"""Bounded whole-bar splices on the authored meter grid."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace

from .meter import MeterMap
from .sections import MAX_TICK
from .timing import MeterChange, require_int


@dataclass(frozen=True)
class MeterRipple:
    first: int
    last: int
    signature: MeterChange
    changes: tuple[MeterChange, ...]


def splice_meter(project, bar, count, *, removing):
    meter = MeterMap(project.meter_changes, project.ticks_per_beat)
    start = meter.bar_start(bar)
    if start.denominator != 1:
        raise ValueError("This bar boundary does not land on a whole project tick.")
    first = int(start)
    if removing:
        active = bisect_right(meter.starts, first) - 1
    else:
        # A meter change at the insertion point belongs with the old
        # material to the right. Keep the left-hand signature in the gap.
        active = max(0, bisect_left(meter.starts, first) - 1)
    signature = meter.changes[active]
    unit = meter.units[active] * signature.numerator
    if unit.denominator != 1:
        raise ValueError("The active time signature has fractional bar ticks.")
    if (first - signature.tick) % unit:
        raise ValueError("The insertion follows a truncated bar; choose a full bar boundary.")
    last = first + int(unit) * count
    require_int(last, "end of selected bars", 1, MAX_TICK)
    if removing:
        next_change = meter.starts[active + 1] if active + 1 < len(meter.starts) else None
        if next_change is not None and last > next_change:
            raise ValueError("The selected bars cross a time-signature change or truncated bar.")
        if first == signature.tick and first != 0 and next_change == last:
            raise ValueError("Removing this range would drop an entire authored meter region.")
        distance = last - first
        changes = tuple(
            row if row.tick <= first else replace(row, tick=row.tick - distance)
            for row in meter.changes
            if row.tick != 0 or first != 0 or next_change != last
        )
        if not changes or changes[0].tick != 0:
            raise ValueError("Removing this range would leave no opening time signature.")
    else:
        distance = last - first
        changes = tuple(row if row.tick < first or row.tick == 0 else replace(row, tick=row.tick + distance)
                        for row in meter.changes)
    for row in changes:
        require_int(row.tick, "shifted time-signature tick", 0, MAX_TICK)
    result = MeterMap(changes, project.ticks_per_beat)
    # Check splice endpoints against the rewritten bar grid, independent of
    # audio/tempo: no bar number jump or truncated pickup is left at the edit.
    if removing:
        if result.bar_start(bar) != first or meter.bar_start(bar + count) != last:
            raise ValueError("Removal would change the bar grid at the splice.")
    elif result.bar_start(bar) != first or result.bar_start(bar + count) != last:
        raise ValueError("Insertion would change the bar grid at the splice.")
    return MeterRipple(first, last, signature, changes)
