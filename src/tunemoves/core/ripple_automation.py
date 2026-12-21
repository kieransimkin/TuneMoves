"""Opt-in hold-only retiming of authored mixer and spatial curves."""
from bisect import bisect_left
from dataclasses import asdict, dataclass, replace

from .mix_routing import BUSES, MASTER_GAIN, MAX_POINTS, STRIP, BalancePoint, GainPoint, StereoStrip, mix_buses
from .sections import MAX_TICK
from .spatial import SPATIAL, SpatialSettings
from .timing import require_int


@dataclass(frozen=True)
class CurveEdit:
    label: str
    owner: str | None
    path: tuple
    records: tuple

    def apply(self, metadata):
        field = metadata
        for key in self.path[:-1]:
            field = field[key]
        field[self.path[-1]] = [asdict(point) for point in self.records]


def _value(point):
    """The authored payload, excluding its coordinate; renderer semantics stay unchanged."""
    return replace(point, tick=0)


def _plateau(points, ticks, at, initial, label):
    index = bisect_left(ticks, at)
    if index < len(points) and ticks[index] == at:
        return _value(points[index])
    if at == 0:
        return initial
    left = _value(points[index - 1]) if index else initial
    if index < len(points) and left != _value(points[index]):
        raise ValueError(f"Automation {label} is changing at tick {at}; use a keyframe or a flat span.")
    return left


def _samples(points, clock, rate, label):
    previous = -1
    for point in points:
        sample = clock.to_samples(point.tick, rate)
        if sample <= previous or (sample == 0 and point.tick != 0):
            raise ValueError(f"Automation {label} has points that collapse onto the same project sample.")
        previous = sample


def _curve(points, initial, limit, label, project, new_clock, first, last, removing):
    if not points or points[-1].tick < first:
        return None
    old = project.tempo_map
    rate = project.sample_rate
    ticks = tuple(point.tick for point in points)
    _samples(points, old, rate, label)
    delta = first - last if removing else last - first
    edge = last if removing else first
    target = first if removing else last
    shift = (new_clock.seconds_fraction(target) - old.seconds_fraction(edge)) * rate
    if shift.denominator != 1 or new_clock.to_samples(target, rate) != old.to_samples(edge, rate) + shift:
        raise ValueError(f"Automation {label} requires an exact shift on the project sample clock.")
    # At a cut, only exact authored values are synthesized: no dB or
    # azimuth approximation. Flat segments have identical endpoint payloads.
    value = _plateau(points, ticks, first, initial, label)
    if removing:
        last_value = _plateau(points, ticks, last, initial, label)
        inside = (p for p in points if first <= p.tick < last)
        if last_value != value or any(_value(p) != value for p in inside):
            raise ValueError(f"Automation {label} is not flat across the selected empty bars.")
    rows = {p.tick: p for p in points if p.tick < first}
    rows[first] = replace(value, tick=first)
    for point in points[bisect_left(ticks, edge):]:
        tick = require_int(point.tick + delta, "shifted automation tick", 0, MAX_TICK)
        if new_clock.to_samples(tick, rate) != old.to_samples(point.tick, rate) + shift:
            raise ValueError(f"Automation {label} would move by a fractional project sample.")
        rows[tick] = replace(point, tick=tick)
    if not removing and last not in rows:
        rows[last] = replace(value, tick=last)
    result = tuple(rows[tick] for tick in sorted(rows))
    if len(result) > limit:
        raise ValueError(f"Automation {label} would exceed the supported point limit.")
    _samples(result, new_clock, rate, label)
    return result if result != points else None


def plan_curves(project, new_clock, first, last, removing, enabled):
    """Prepare exact, transactional edits for supported metadata fields only."""
    result = []

    def add(points, base, label, path, owner=None, limit=MAX_POINTS):
        if not points:
            return
        if not enabled:
            raise ValueError("Mix or spatial automation is present. Enable retiming to review a hold-only ripple.")
        rows = _curve(points, base, limit, label, project, new_clock, first, last, removing)
        if rows is not None:
            result.append(CurveEdit(label, owner, path, rows))

    from .mix_routing import master_gain_points

    add(master_gain_points(project), GainPoint(0, 0), "master gain", (MASTER_GAIN,))
    for index, bus in enumerate(mix_buses(project).values()):
        add(bus.keyframes, GainPoint(0, 0), f"bus {bus.name!r} gain", (BUSES, index, "keyframes"))
        add(bus.balance_keyframes, BalancePoint(0, bus.balance), f"bus {bus.name!r} balance",
            (BUSES, index, "balance_keyframes"))
    for track in project.tracks:
        strip = StereoStrip.from_track(track)
        label = f"track {track.name!r}"
        add(strip.keyframes, GainPoint(0, 0), f"{label} gain", (STRIP, "keyframes"), track.id)
        add(strip.balance_keyframes, BalancePoint(0, strip.balance), f"{label} balance",
            (STRIP, "balance_keyframes"), track.id)
        for index, send in enumerate(strip.sends):
            add(send.keyframes, GainPoint(0, 0), f"{label} send {send.bus_id}", (STRIP, "sends", index, "keyframes"),
                track.id)
        positions = SpatialSettings.from_track(track).keyframes
        if len(positions) > 1:
            add(positions, positions[0], f"{label} spatial", (SPATIAL, "keyframes"), track.id, 10000)
    return tuple(result)
