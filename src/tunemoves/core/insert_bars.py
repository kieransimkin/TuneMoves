"""Insert whole bars before existing content without splitting performances."""
from dataclasses import dataclass, replace
from fractions import Fraction

from .arrangement import CLIPS, SampleAnchor, audio_assets, track_clips
from .crossfades import track_crossfades
from .freeze import FROZEN
from .mix_routing import StereoStrip, master_gain_points, mix_buses
from .sections import MAX_TICK, SECTIONS, sections
from .spatial import SpatialSettings
from .timing import TempoMap, require_int

MAX_BARS = 256
MAX_SECONDS = 604800


@dataclass(frozen=True)
class GapPlan:
    revision: int
    bar: int
    bars: int
    first: int
    last: int
    samples: int
    tempos: tuple
    sections: tuple
    tracks: tuple

    def to_dict(self):
        return {
            "revision": self.revision, "before_bar": self.bar, "bars": self.bars,
            "start_tick": self.first, "end_tick": self.last, "duration_samples": self.samples,
            "sections": sum(original != new for original, new in self.sections),
            "tracks": [
                {"id": track_id, "name": name, "midi_events": len(ticks), "audio_clips": len(clips)}
                for track_id, name, ticks, clips in self.tracks if ticks or clips
            ],
        }


def _midi_shifts(track, first, delta):
    from .commands import _pairs

    matched, stays = set(), set()
    for pair in _pairs(track):
        matched.update((pair.on_index, pair.off_index))
        if pair.on.tick < first < pair.off.tick:
            raise ValueError(f"A MIDI note crosses the insertion on {track.name!r}.")
        if pair.on.tick < first == pair.off.tick:
            stays.add(pair.off_index)

    shifts = {}
    for index, event in enumerate(track.events):
        kind = event.message["type"]
        if not event.is_meta:
            if kind in {"note_on", "note_off"} and index not in matched:
                raise ValueError(f"Unpaired MIDI notes prevent ripple on {track.name!r}.")
            if kind == "sysex" or (kind == "control_change"
                                   and event.message.get("control", 0) in {64, 66, 69, *range(120, 128)}):
                raise ValueError(f"Pedals, channel-mode or SysEx messages prevent ripple on {track.name!r}.")
        if event.tick < first or index in stays:
            continue
        if event.tick == 0 and kind in {"track_name", "instrument_name", "set_tempo", "time_signature"}:
            continue
        shifts[index] = require_int(event.tick + delta, "shifted MIDI tick", 0, MAX_TICK)
    return shifts, {
        (track.events[index].message.get("channel", 0), track.events[index].message.get("note", 0))
        for index in stays
    }


def _clip_shifts(track, assets, clock, new_clock, first, delta, seconds, sample_delta, rate):
    boundary = clock.seconds_fraction(first)
    sample = clock.to_samples(first, rate)
    moved = {}
    for clip in track_clips(track):
        asset = assets[clip.asset_id]
        start = clip.start_seconds(clock)
        starts = clip.start_sample_at(clock, rate)
        if start < boundary:
            if clip.end_seconds(clock, asset) > boundary or clip.end_sample(clock, asset, rate) > sample:
                raise ValueError(f"An audio clip crosses the insertion on {track.name!r}.")
            continue
        if sample_delta.denominator != 1:
            raise ValueError("This gap does not align to the project's audio sample clock.")
        if clip.sample_anchor is None:
            new = replace(clip, start_tick=clip.start_tick + delta)
        else:
            a = clip.sample_anchor
            shift = seconds * a.sample_rate
            if shift.denominator != 1:
                raise ValueError(f"This gap does not align to a clip's saved sample clock on {track.name!r}.")
            anchor = SampleAnchor(a.sample + int(shift), a.sample_rate)
            new = replace(clip, sample_anchor=anchor, start_tick=new_clock.to_tick(anchor.seconds))
        require_int(new.start_tick, "shifted clip tick", 0, MAX_TICK)
        if (new.start_seconds(new_clock) != start + seconds
                or new.start_sample_at(new_clock, rate) != starts + int(sample_delta)
                or new.start_sample_at(new_clock, rate) < new_clock.to_samples(first + delta, rate)
                or new.end_seconds(new_clock, asset) > MAX_SECONDS):
            raise ValueError(f"The gap would misalign audio on {track.name!r}.")
        moved[clip.id] = new
    for link in track_crossfades(track):
        if (link.outgoing_id in moved) != (link.incoming_id in moved):
            raise ValueError(f"A crossfade crosses the insertion on {track.name!r}.")
    return moved


def plan_insert_bars(project, before_bar, bars):
    """Read-only preflight. No source or playback operations are performed."""
    require_int(before_bar, "insert before bar", 1, MAX_TICK)
    require_int(bars, "number of bars", 1, MAX_BARS)
    if len(project.meter_changes) != 1:
        raise ValueError("Insert empty bars currently requires a single time signature.")
    meter = project.meter_changes[0]
    bar_ticks = Fraction(4 * project.ticks_per_beat * meter.numerator, meter.denominator)
    if bar_ticks.denominator != 1:
        raise ValueError("This time signature has fractional bar ticks.")
    first, delta = int(bar_ticks) * (before_bar - 1), int(bar_ticks) * bars
    last = first + delta
    require_int(last, "end of inserted bars", 1, MAX_TICK)

    original_sections = sections(project)
    if first > max(project.duration_ticks, max((row.end_tick for row in original_sections), default=0)):
        raise ValueError("The insertion starts beyond the arrangement.")
    if master_gain_points(project) or any(bus.keyframes or bus.balance_keyframes for bus in mix_buses(project).values()):
        raise ValueError("Master or bus automation is not yet supported by ripple editing.")

    clock = project.tempo_map
    # Hold the tempo immediately before the cut; insertion at tick zero uses
    # the original opening tempo. A tempo change exactly at the cut moves.
    tempos = tuple(row if row.tick < first or row.tick == 0 else replace(row, tick=row.tick + delta)
                   for row in clock.changes)
    new_clock = TempoMap(tempos, project.ticks_per_beat)
    if tempos[-1].tick > MAX_TICK or new_clock.seconds_fraction(tempos[-1].tick) > MAX_SECONDS:
        raise ValueError("Ripple would extend the tempo map beyond the supported timeline.")
    seconds = new_clock.seconds_fraction(last) - clock.seconds_fraction(first)
    rate = project.sample_rate
    sample_delta = seconds * rate
    tracks = []
    assets = audio_assets(project)
    boundary_releases, boundary_note_writes = {}, {}
    for track in project.tracks:
        if FROZEN in track.metadata:
            raise ValueError(f"Thaw {track.name!r} before inserting empty bars.")
        strip = StereoStrip.from_track(track)
        if (strip.keyframes or strip.balance_keyframes or any(send.keyframes for send in strip.sends)
                or len(SpatialSettings.from_track(track).keyframes) > 1):
            raise ValueError(f"Mix or spatial automation prevents ripple on {track.name!r}.")
        ticks, releases = _midi_shifts(track, first, delta)
        for key in releases:
            boundary_releases.setdefault(key, set()).add(track.id)
        for index in ticks:
            event = track.events[index]
            if event.tick == first and event.message["type"] in {"note_on", "note_off"}:
                key = event.message.get("channel", 0), event.message.get("note", 0)
                boundary_note_writes.setdefault(key, set()).add(track.id)
        clips = _clip_shifts(track, assets, clock, new_clock, first, delta, seconds, sample_delta, rate)
        if ticks and new_clock.seconds_fraction(max(ticks.values())) > MAX_SECONDS:
            raise ValueError("Ripple would extend the arrangement beyond seven days.")
        tracks.append((track.id, track.name, ticks, clips))

    for key, writers in boundary_note_writes.items():
        releases = boundary_releases.get(key, set())
        if releases and len(writers | releases) > 1:
            raise ValueError("Shared-channel MIDI notes at this boundary prevent a safe ripple.")

    markers = []
    for row in original_sections:
        if row.start_tick < first < row.end_tick:
            raise ValueError(f"The insertion would split section {row.name!r}.")
        shifted = row if row.start_tick < first else replace(
            row, start_tick=row.start_tick + delta, end_tick=row.end_tick + delta)
        if shifted.end_tick > MAX_TICK or new_clock.seconds_fraction(shifted.end_tick) > MAX_SECONDS:
            raise ValueError("Ripple would extend a section beyond the supported timeline.")
        markers.append((row, shifted))
    if not any(ticks or clips for _, _, ticks, clips in tracks) and not any(a != b for a, b in markers):
        raise ValueError("Nothing follows this boundary. Choose a bar before existing material.")
    return GapPlan(project.revision, before_bar, bars, first, last,
                   new_clock.to_samples(last, rate) - clock.to_samples(first, rate), tempos,
                   tuple(markers), tuple(tracks))


def insert_bars(project, command):
    from .commands import _shape

    _shape(command, {"type", "before_bar", "bars"})
    plan = plan_insert_bars(project, command["before_bar"], command["bars"])
    project.tempo_changes = list(plan.tempos)
    for track, (_, _, ticks, clips) in zip(project.tracks, plan.tracks, strict=True):
        for index, tick in ticks.items():
            track.events[index].tick = tick
        # A release ending the left side stays at the cut, before shifted
        # same-tick events. Stable sorting preserves all other raw order.
        if ticks:
            track.events.sort(key=lambda event: event.tick)
        if clips:
            track.metadata[CLIPS] = [clips[row["id"]].to_dict() if row["id"] in clips else row
                                     for row in track.metadata[CLIPS]]
    if plan.sections:
        project.metadata[SECTIONS] = [new.to_dict() for _, new in plan.sections]
