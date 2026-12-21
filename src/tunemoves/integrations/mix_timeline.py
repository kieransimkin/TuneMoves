"""Bounded read-only projection of authored mix points onto the timeline sample clock."""
from tunemoves.core.mix_routing import StereoStrip, master_gain_points, mix_buses

MAX_CURVES = 256
MAX_TOTAL_POINTS = 16_384
MAX_SECONDS = 604_800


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

    add("master:gain", "Master · Gain offset", "gain", 0, master_gain_points(project))
    for bus in buses.values():
        title = f"Bus · {bus.name}"
        add(f"bus:{bus.id}:gain", f"{title} · Gain offset", "gain", 0, bus.keyframes, disabled=bus.mute)
        add(f"bus:{bus.id}:balance", f"{title} · Balance", "balance", bus.balance,
            bus.balance_keyframes, disabled=bus.mute)
    for index, track in enumerate(project.tracks, 1):
        strip = StereoStrip.from_track(track)
        title = f"Track {index} · {(track.name or 'Untitled track')[:240]}"
        muted = bool(track.metadata.get("mixer", {}).get("mute", False))
        add(f"track:{track.id}:gain", f"{title} · Gain offset", "gain", 0, strip.keyframes, disabled=muted)
        add(f"track:{track.id}:balance", f"{title} · Balance", "balance", strip.balance,
            strip.balance_keyframes, disabled=muted)
        for send in strip.sends:
            bus = buses[send.bus_id]
            add(f"send:{track.id}:{bus.id}:gain", f"{title} → {bus.name} · Send gain offset", "gain", 0,
                send.keyframes, disabled=muted or bus.mute or not send.enabled)
    return {"curves": curves, "omitted": omitted}
