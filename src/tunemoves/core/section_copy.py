"""Copy a named passage in-place across tracks without moving existing media."""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from .arrangement import CLIPS, SampleAnchor, audio_assets, track_clips
from .crossfades import Crossfade, project_overlap, store_crossfades, track_crossfades
from .freeze import FROZEN
from .sections import MAX_TICK, SECTIONS, Section, section_by_id, sections
from .timing import require_int


def _overlaps(first, last, start, end):
    if first == last:
        return start <= first < end
    return first < end and last > start


def _tempo_shape(clock, start, end):
    """The exact stepped tempo function, ignoring redundant same-value entries."""
    changes = clock.changes
    ticks = [change.tick for change in changes]
    index = bisect_right(ticks, start) - 1
    result = [(0, changes[index].microseconds_per_beat)]
    for item in changes[index + 1:bisect_right(ticks, end - 1)]:
        if item.microseconds_per_beat != result[-1][1]:
            result.append((item.tick - start, item.microseconds_per_beat))
    return result


def _copy_notes(track, source, target):
    from .commands import _Pair, _finish_notes, _pairs

    pairs = _pairs(track)
    chosen, matched = [], set()
    for pair in pairs:
        first, last = pair.on.tick, pair.off.tick
        matched.update((pair.on_index, pair.off_index))
        if _overlaps(first, last, target.start_tick, target.end_tick):
            raise ValueError(f"Destination contains MIDI notes on {track.name!r}.")
        if _overlaps(first, last, source.start_tick, source.end_tick):
            if first < source.start_tick or last > source.end_tick:
                raise ValueError(f"A MIDI note crosses a source boundary on {track.name!r}.")
            chosen.append(pair)

    for index, event in enumerate(track.events):
        if event.is_meta or index in matched:
            continue
        if target.start_tick <= event.tick < target.end_tick:
            raise ValueError(f"Destination contains MIDI messages on {track.name!r}.")
        if (chosen and event.message["type"] in {"note_on", "note_off"}
                and (source.start_tick <= event.tick < source.end_tick
                     or event.message["type"] == "note_on" and event.message["velocity"] > 0
                     and event.tick < max(source.end_tick, target.end_tick))):
            raise ValueError(f"Unpaired MIDI notes prevent a safe section copy on {track.name!r}.")

    if not chosen:
        return 0
    if FROZEN in track.metadata:
        raise ValueError(f"Thaw {track.name!r} before copying notes on that track.")
    translated = []
    offset = target.start_tick - source.start_tick
    # Preserve source raw-event ordering, including zero-velocity releases.
    events = {i: deepcopy(event) for pair in chosen
              for i, event in ((pair.on_index, pair.on), (pair.off_index, pair.off))}
    next_index = len(track.events)
    positions = {}
    for i, event in sorted(events.items()):
        event.tick += offset
        positions[i] = next_index
        next_index += 1
        track.events.append(event)
    for pair in chosen:
        a, b = pair.on_index, pair.off_index
        translated.append(_Pair(positions[a], positions[b], events[a], events[b]))
    _finish_notes(track, pairs + translated, {id(event) for event in events.values()})
    return len(translated)


def _copy_clips(project, track, assets, clock, source, target, source_span, target_span, same_tempo):
    clips = track_clips(track)
    rate = project.sample_rate
    source_frames = source.sample_range(project, rate)
    target_frames = target.sample_range(project, rate)
    copies = {}
    for clip in clips:
        asset = assets[clip.asset_id]
        first, last = clip.start_seconds(clock), clip.end_seconds(clock, asset)
        rendered = (clip.start_sample_at(clock, rate), clip.end_sample(clock, asset, rate))
        if _overlaps(first, last, *target_span) or _overlaps(*rendered, *target_frames):
            raise ValueError(f"Destination contains audio clips on {track.name!r}.")
        if not _overlaps(first, last, *source_span):
            continue
        if first < source_span[0] or last > source_span[1]:
            raise ValueError(f"An audio clip crosses a source boundary on {track.name!r}.")
        if not same_tempo:
            raise ValueError("Copying audio requires matching tempo maps within source and destination.")
        if rendered[0] < source_frames[0] or rendered[1] > source_frames[1]:
            raise ValueError(f"An audio clip crosses a rendered source boundary on {track.name!r}.")

        if clip.sample_anchor is None:
            new = replace(clip, id=str(uuid4()), start_tick=clip.start_tick + target.start_tick - source.start_tick)
            # A fractional section start can cause independent rounding by a sample.
            if new.start_sample_at(clock, rate) - target_frames[0] != rendered[0] - source_frames[0]:
                raise ValueError(f"These section boundaries would shift a beat-locked clip by a sample on {track.name!r}.")
        else:
            anchor = SampleAnchor(target_frames[0] + rendered[0] - source_frames[0], rate)
            new = replace(clip, id=str(uuid4()), sample_anchor=anchor, start_tick=clock.to_tick(anchor.seconds))
        if new.start_sample_at(clock, rate) < target_frames[0] or new.end_sample(clock, asset, rate) > target_frames[1]:
            raise ValueError(f"An audio clip would cross the rendered destination boundary on {track.name!r}.")
        copies[clip.id] = new
    if not copies:
        return 0

    links = track_crossfades(track)
    original = {clip.id: clip for clip in clips}
    linked = []
    for link in links:
        left, right = link.outgoing_id, link.incoming_id
        if (left in copies) != (right in copies):
            raise ValueError(f"A crossfade links outside the source section on {track.name!r}.")
        if left in copies:
            old = project_overlap(project, original[left], original[right], assets)
            new = project_overlap(project, copies[left], copies[right], assets)
            if bool(old) != bool(new) or (old and old[1] - old[0] != new[1] - new[0]):
                raise ValueError(f"The crossfade timing would change on {track.name!r}.")
            linked.append(Crossfade(copies[left].id, copies[right].id, link.curve))
    track.metadata[CLIPS] = [item.to_dict() for item in [*clips, *copies.values()]]
    store_crossfades(track, [*links, *linked])
    return len(copies)


def duplicate_section(project, command):
    from .commands import _shape

    _shape(command, {"type", "section_id", "start_tick", "name"}, {"new_section_id"})
    source = section_by_id(project, command["section_id"])
    length = source.end_tick - source.start_tick
    start = require_int(command["start_tick"], "destination start tick", 0, MAX_TICK - length)
    target = Section.from_dict({"id": command.get("new_section_id", str(uuid4())),
                                "name": command["name"], "start_tick": start, "end_tick": start + length})
    project.metadata[SECTIONS] = [row.to_dict() for row in [*sections(project), target]]
    sections(project)  # Check section ID, overlaps, time and count before inspecting each track.
    clock = project.tempo_map
    source_span = (clock.seconds_fraction(source.start_tick), clock.seconds_fraction(source.end_tick))
    target_span = (clock.seconds_fraction(target.start_tick), clock.seconds_fraction(target.end_tick))
    same_tempo = _tempo_shape(clock, source.start_tick, source.end_tick) == _tempo_shape(
        clock, target.start_tick, target.end_tick)
    assets = audio_assets(project)
    count = 0
    for track in project.tracks:
        if CLIPS in track.metadata:
            count += _copy_clips(project, track, assets, clock, source, target, source_span, target_span, same_tempo)
        else:
            count += _copy_notes(track, source, target)
    if not count:
        raise ValueError("The source section has no complete MIDI notes or audio clips to copy.")
