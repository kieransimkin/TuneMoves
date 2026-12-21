"""Ripple whole empty bars without splitting performances."""
from dataclasses import dataclass, replace

from .arrangement import CLIPS, SampleAnchor, audio_assets, track_clips
from .crossfades import track_crossfades
from .freeze import FROZEN
from .ripple_automation import plan_curves
from .ripple_meter import splice_meter
from .sections import MAX_TICK, SECTIONS, sections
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
    removing: bool = False
    curves: tuple = ()
    meter: tuple = ()
    meter_label: str = ""
    report_meter: bool = False

    def to_dict(self):
        return {
            "revision": self.revision, "first_bar" if self.removing else "before_bar": self.bar, "bars": self.bars,
            "start_tick": self.first, "end_tick": self.last, "duration_samples": self.samples,
            "sections": sum(original != new for original, new in self.sections),
            **({"meter": {"signature": self.meter_label, "changes": len(self.meter)}}
               if self.report_meter else {}),
            **({"automation": {"mode": "close flat span" if self.removing else "hold at cut",
                               "curves": [curve.label for curve in self.curves]}} if self.curves else {}),
            "tracks": [
                {"id": track_id, "name": name, "midi_events": len(ticks), "audio_clips": len(clips)}
                for track_id, name, ticks, clips in self.tracks if ticks or clips
            ],
        }


def _midi_shifts(track, first, delta, stop):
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
        if event.tick < stop:
            raise ValueError(f"The selected bars contain MIDI events on {track.name!r}.")
        shifts[index] = require_int(event.tick + delta, "shifted MIDI tick", 0, MAX_TICK)
    return shifts, {
        (track.events[index].message.get("channel", 0), track.events[index].message.get("note", 0))
        for index in stays
    }


def _clip_shifts(track, assets, clock, new_clock, first, delta, seconds, sample_delta, rate, stop):
    boundary = clock.seconds_fraction(first)
    sample = clock.to_samples(first, rate)
    source_boundary = clock.seconds_fraction(stop)
    target_boundary = new_clock.to_samples(first + max(0, delta), rate)
    moved = {}
    for clip in track_clips(track):
        asset = assets[clip.asset_id]
        start = clip.start_seconds(clock)
        starts = clip.start_sample_at(clock, rate)
        if start < boundary:
            if clip.end_seconds(clock, asset) > boundary or clip.end_sample(clock, asset, rate) > sample:
                raise ValueError(f"An audio clip crosses the insertion on {track.name!r}.")
            continue
        if start < source_boundary:
            raise ValueError(f"The selected bars contain an audio clip on {track.name!r}.")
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
                or new.start_sample_at(new_clock, rate) < target_boundary
                or new.end_seconds(new_clock, asset) > MAX_SECONDS):
            raise ValueError(f"The gap would misalign audio on {track.name!r}.")
        moved[clip.id] = new
    for link in track_crossfades(track):
        if (link.outgoing_id in moved) != (link.incoming_id in moved):
            raise ValueError(f"A crossfade crosses the insertion on {track.name!r}.")
    return moved


def plan_insert_bars(project, before_bar, bars, *, retime_automation=False):
    return _plan(project, before_bar, bars, removing=False, retime_automation=retime_automation)


def plan_remove_bars(project, first_bar, bars, *, retime_automation=False):
    return _plan(project, first_bar, bars, removing=True, retime_automation=retime_automation)


def _plan(project, before_bar, bars, *, removing, retime_automation):
    """Read-only preflight. No source or playback operations are performed."""
    require_int(before_bar, "ripple start bar", 1, MAX_TICK)
    if type(retime_automation) is not bool:
        raise ValueError("Retime automation must be true or false.")
    require_int(bars, "number of bars", 1, MAX_BARS)
    grid = splice_meter(project, before_bar, bars, removing=removing)
    first, last = grid.first, grid.last
    delta = last - first

    stop = last if removing else first
    if removing:
        delta = -delta
    original_sections = sections(project)
    if stop > max(project.duration_ticks, max((row.end_tick for row in original_sections), default=0)):
        raise ValueError("The selected boundary extends beyond the arrangement.")

    clock = project.tempo_map
    # Hold the tempo immediately before the cut; insertion at tick zero uses
    # the original opening tempo. A tempo change exactly at the cut moves.
    if removing:
        if any(first <= row.tick < stop and row.tick != 0 for row in clock.changes):
            raise ValueError("The selected bars contain an authored tempo change.")
        tempos = tuple(row if row.tick < first else replace(row, tick=row.tick + delta)
                       for row in clock.changes if row.tick < first or row.tick >= stop)
        if not tempos or tempos[0].tick != 0:
            tempos = (clock.changes[0], *tempos)
    else:
        tempos = tuple(row if row.tick < first or row.tick == 0 else replace(row, tick=row.tick + delta)
                       for row in clock.changes)
    new_clock = TempoMap(tempos, project.ticks_per_beat)
    if tempos[-1].tick > MAX_TICK or new_clock.seconds_fraction(tempos[-1].tick) > MAX_SECONDS:
        raise ValueError("Ripple would extend the tempo map beyond the supported timeline.")
    if new_clock.seconds_fraction(grid.changes[-1].tick) > MAX_SECONDS:
        raise ValueError("Ripple would extend the meter map beyond the supported timeline.")
    seconds = (clock.seconds_fraction(first) - clock.seconds_fraction(stop) if removing
               else new_clock.seconds_fraction(last) - clock.seconds_fraction(first))
    rate = project.sample_rate
    sample_delta = seconds * rate
    curves = plan_curves(project, new_clock, first, last, removing, retime_automation)
    tracks = []
    assets = audio_assets(project)
    boundary_releases, boundary_note_writes, boundary_state_writes = {}, {}, {}
    for track in project.tracks:
        if FROZEN in track.metadata:
            raise ValueError(f"Thaw {track.name!r} before whole-bar ripple.")
        ticks, releases = _midi_shifts(track, first, delta, stop)
        for key in releases:
            boundary_releases.setdefault(key, set()).add(track.id)
        for index in ticks:
            event = track.events[index]
            if event.tick != stop or event.is_meta:
                continue
            kind = event.message["type"]
            channel = event.message.get("channel", 0)
            if kind in {"note_on", "note_off"}:
                key = channel, event.message.get("note", 0)
                boundary_note_writes.setdefault(key, set()).add(track.id)
            elif removing and kind in {"control_change", "pitchwheel", "program_change", "polytouch", "aftertouch"}:
                boundary_state_writes.setdefault(channel, set()).add(track.id)
        clips = _clip_shifts(track, assets, clock, new_clock, first, delta, seconds, sample_delta, rate, stop)
        if ticks and new_clock.seconds_fraction(max(ticks.values())) > MAX_SECONDS:
            raise ValueError("Ripple would extend the arrangement beyond seven days.")
        tracks.append((track.id, track.name, ticks, clips))

    for key, writers in boundary_note_writes.items():
        releases = boundary_releases.get(key, set())
        if releases and len(writers | releases) > 1:
            raise ValueError("Shared-channel MIDI notes at this boundary prevent a safe ripple.")

    for (channel, _), releases in boundary_releases.items():
        writers = boundary_state_writes.get(channel, set())
        if writers and len(writers | releases) > 1:
            raise ValueError("Shared-channel MIDI state at this boundary prevents a safe ripple.")

    markers = []
    for row in original_sections:
        if row.start_tick < first < row.end_tick:
            raise ValueError(f"The edit would split section {row.name!r}.")
        if first <= row.start_tick < stop:
            raise ValueError(f"The selected bars contain section {row.name!r}.")
        shifted = row if row.start_tick < first else replace(
            row, start_tick=row.start_tick + delta, end_tick=row.end_tick + delta)
        if shifted.end_tick > MAX_TICK or new_clock.seconds_fraction(shifted.end_tick) > MAX_SECONDS:
            raise ValueError("Ripple would extend a section beyond the supported timeline.")
        markers.append((row, shifted))
    if not any(ticks or clips for _, _, ticks, clips in tracks) and not any(a != b for a, b in markers):
        raise ValueError("Nothing follows this boundary. Choose a bar before existing material.")
    samples = ((clock.to_samples(last, rate) if removing else new_clock.to_samples(last, rate))
               - clock.to_samples(first, rate))
    return GapPlan(project.revision, before_bar, bars, first, last, samples, tempos,
                   tuple(markers), tuple(tracks), removing, curves, grid.changes,
                   f"{grid.signature.numerator}/{grid.signature.denominator}", len(project.meter_changes) > 1)


def insert_bars(project, command):
    from .commands import _shape

    removing = command["type"] == "remove_empty_bars"
    start = "first_bar" if removing else "before_bar"
    _shape(command, {"type", start, "bars"}, {"retime_automation"})
    plan = _plan(project, command[start], command["bars"], removing=removing,
                 retime_automation=command.get("retime_automation", False))
    project.tempo_changes = list(plan.tempos)
    project.meter_changes = list(plan.meter)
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
    targets = {None: project.metadata, **{track.id: track.metadata for track in project.tracks}}
    for curve in plan.curves:
        curve.apply(targets[curve.owner])
    if plan.sections:
        project.metadata[SECTIONS] = [new.to_dict() for _, new in plan.sections]
