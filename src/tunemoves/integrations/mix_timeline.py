"""Bounded read-only projection of authored mix points onto the timeline sample clock."""
from tunemoves.core.mix_routing import StereoStrip, master_gain_points, mix_buses

MAX_CURVES = 256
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


def mix_automation_snapshot(project, clock):
    buses = mix_buses(project)
    rate = project.sample_rate
    max_sample = rate * MAX_SECONDS
    curves = []
    omitted = total_points = 0

    def add(identity, title, parameter, initial, points, *, disabled=False):
        nonlocal omitted, total_points
        if not points:
            return
        if (len(curves) >= MAX_CURVES or len(points) + total_points > MAX_TOTAL_POINTS
                or clock.to_samples(points[-1].tick, rate) > max_sample):
            omitted += 1
            return
        if parameter == "gain":
            values = [{"tick": p.tick, "sample": clock.to_samples(p.tick, rate), "value": p.gain_db} for p in points]
        else:
            values = [{"tick": p.tick, "sample": clock.to_samples(p.tick, rate), "value": p.balance} for p in points]
        curves.append({"id": identity, "title": title, "parameter": parameter,
                       "initial": initial, "points": values, "disabled": disabled})
        total_points += len(values)

    add(mix_curve_id("master", "gain"), "Master · Gain offset", "gain", 0, master_gain_points(project))
    for bus in buses.values():
        title = f"Bus · {bus.name}"
        add(mix_curve_id("bus", "gain", bus_id=bus.id), f"{title} · Gain offset", "gain", 0, bus.keyframes, disabled=bus.mute)
        add(mix_curve_id("bus", "balance", bus_id=bus.id), f"{title} · Balance", "balance", bus.balance,
            bus.balance_keyframes, disabled=bus.mute)
    for index, track in enumerate(project.tracks, 1):
        strip = StereoStrip.from_track(track)
        title = f"Track {index} · {(track.name or 'Untitled track')[:240]}"
        muted = bool(track.metadata.get("mixer", {}).get("mute", False))
        add(mix_curve_id("track", "gain", track_id=track.id), f"{title} · Gain offset", "gain", 0, strip.keyframes, disabled=muted)
        add(mix_curve_id("track", "balance", track_id=track.id), f"{title} · Balance", "balance", strip.balance,
            strip.balance_keyframes, disabled=muted)
        for send in strip.sends:
            bus = buses[send.bus_id]
            add(mix_curve_id("send", "gain", track.id, bus.id), f"{title} → {bus.name} · Send gain offset", "gain", 0,
                send.keyframes, disabled=muted or bus.mute or not send.enabled)
    return {"curves": curves, "omitted": omitted}
