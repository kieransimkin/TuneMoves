"""Bounded read-only projection of authored mix points onto the timeline sample clock."""
from dataclasses import dataclass
from math import log10

from tunemoves.core.mix_routing import MAX_POINTS, StereoStrip, master_gain_points, mix_buses

MAX_CURVES = 256
MAX_TARGETS = 1024
MAX_TOTAL_POINTS = 16_384
MAX_SECONDS = 604_800


def mix_curve_id(scope, parameter, track_id=None, bus_id=None):
    """Use the same route identity in the timeline DTO and in the native target selector."""
    if scope == "master":
        return f"master:{parameter}"
    if scope == "track":
        return f"track:{track_id}:{parameter}"
    if scope == "bus":
        return f"bus:{bus_id}:{parameter}"
    if scope == "send":
        return f"send:{track_id}:{bus_id}:{parameter}"
    raise ValueError("Unknown mix automation scope.")


@dataclass(frozen=True, slots=True)
class MixAutomationEntry:
    id: str
    title: str
    parameter: str
    initial: float
    points: tuple
    disabled: bool = False

    def target(self):
        return {"id": self.id, "title": self.title, "has_points": bool(self.points)}


def mix_automation_entries(project):
    buses = mix_buses(project)
    yield MixAutomationEntry(mix_curve_id("master", "gain"), "Master · Gain offset",
                             "gain", 0, master_gain_points(project))
    for bus in buses.values():
        title = f"Bus · {bus.name}"
        yield MixAutomationEntry(mix_curve_id("bus", "gain", bus_id=bus.id), f"{title} · Gain offset",
                                 "gain", 0, bus.keyframes, bus.mute)
        yield MixAutomationEntry(mix_curve_id("bus", "balance", bus_id=bus.id), f"{title} · Balance",
                                 "balance", bus.balance, bus.balance_keyframes, bus.mute)
    for index, track in enumerate(project.tracks, 1):
        strip = StereoStrip.from_track(track)
        title = f"Track {index} · {(track.name or 'Untitled track')[:240]}"
        muted = bool(track.metadata.get("mixer", {}).get("mute", False))
        yield MixAutomationEntry(mix_curve_id("track", "gain", track_id=track.id), f"{title} · Gain offset",
                                 "gain", 0, strip.keyframes, muted)
        yield MixAutomationEntry(mix_curve_id("track", "balance", track_id=track.id), f"{title} · Balance",
                                 "balance", strip.balance, strip.balance_keyframes, muted)
        for send in strip.sends:
            bus = buses[send.bus_id]
            yield MixAutomationEntry(mix_curve_id("send", "gain", track.id, bus.id),
                                     f"{title} → {bus.name} · Send gain offset", "gain", 0,
                                     send.keyframes, muted or bus.mute or not send.enabled)


def mix_automation_snapshot(project, clock, *, entries=None):
    rate = project.sample_rate
    max_sample = rate * MAX_SECONDS
    curves = []
    omitted = total_points = 0
    for entry in mix_automation_entries(project) if entries is None else entries:
        points = entry.points
        if not points:
            continue
        if (len(curves) >= MAX_CURVES or len(points) + total_points > MAX_TOTAL_POINTS
                or clock.to_samples(points[-1].tick, rate) > max_sample):
            omitted += 1
            continue
        values = [{"tick": p.tick, "sample": clock.to_samples(p.tick, rate),
                   "value": p.gain_db if entry.parameter == "gain" else p.balance} for p in points]
        curves.append({"id": entry.id, "title": entry.title, "parameter": entry.parameter,
                       "initial": entry.initial, "points": values, "disabled": entry.disabled})
        total_points += len(values)
    return {"curves": curves, "omitted": omitted}


def automation_draft_value(project, curve_id, tick):
    """Seed a native draft from the same curve interpolation as stereo rendering."""
    from tunemoves.render.mix_routing import GainCurve, SampleCurve

    clock = project.tempo_map
    rate = project.sample_rate
    if clock.seconds_fraction(tick) > MAX_SECONDS:
        raise ValueError("An automation draft must be within seven days of project time.")
    entry = next((item for item in mix_automation_entries(project) if item.id == curve_id), None)
    if entry is None:
        raise ValueError("That automation target is no longer in the project.")
    existing = next((p for p in entry.points if p.tick == tick), None)
    if existing is not None:
        return None  # Open the exact row without making a draft change.
    if len(entry.points) >= MAX_POINTS:
        raise ValueError("That automation curve already has the maximum number of points.")
    if not entry.points:
        return entry.initial
    sample = clock.to_samples(tick, rate)
    if entry.parameter == "gain":
        curve = GainCurve(entry.points, clock, rate)
        # The envelope interpolates linear amplitude; only the editor uses dB offsets.
        return max(-96.0, min(12.0, 20 * log10(next(curve.block(sample, 1)))))
    curve = SampleCurve(entry.points, clock, rate, entry.initial, lambda point: point.balance)
    return next(curve.block(sample, 1))
