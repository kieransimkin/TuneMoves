"""Copy or move a named passage across tracks without touching media files."""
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


def _edit_notes(track, source, target, *, move, control_indexes=()):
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

    control_indexes = set(control_indexes)
    for index, event in enumerate(track.events):
        if event.is_meta or index in matched or index in control_indexes:
            continue
        if target.start_tick <= event.tick < target.end_tick:
            raise ValueError(f"Destination contains MIDI messages on {track.name!r}.")
        if move and source.start_tick <= event.tick < source.end_tick:
            raise ValueError(f"Source contains MIDI messages other than complete notes on {track.name!r}.")
        if ((chosen or control_indexes) and event.message["type"] in {"note_on", "note_off"}
                and (source.start_tick <= event.tick < source.end_tick
                     or event.message["type"] == "note_on" and event.message.get("velocity", 64) > 0
                     and event.tick < max(source.end_tick, target.end_tick))):
            raise ValueError(f"Unpaired MIDI notes prevent a safe section copy on {track.name!r}.")

    if not chosen and not control_indexes:
        return 0
    if FROZEN in track.metadata:
        raise ValueError(f"Thaw {track.name!r} before editing section notes or controllers on that track.")
    offset = target.start_tick - source.start_tick
    indexes = sorted(control_indexes | {i for pair in chosen for i in (pair.on_index, pair.off_index)})

    def finish(intended, transferred):
        ids = {id(event) for event in transferred}
        _finish_notes(track, intended, ids)
        if control_indexes and ([id(event) for event in track.events if id(event) in ids]
                                != [id(event) for event in transferred]):
            raise ValueError(f"The edit would reorder notes and controller messages on {track.name!r}.")

    if move:
        transferred = [track.events[i] for i in indexes]
        for event in transferred:
            event.tick += offset
        finish(pairs, transferred)
        return len(chosen) + len(control_indexes)
    translated = []
    # Preserve source raw-event ordering, including zero-velocity releases
    # and controllers before or after a note at the same tick.
    events = {i: deepcopy(track.events[i]) for i in indexes}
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
    finish(pairs + translated, tuple(events.values()))
    return len(translated) + len(control_indexes)


def _edit_clips(project, track, assets, clock, source, target, source_span, target_span, same_tempo, *, move):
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
            raise ValueError("Transferring audio requires matching tempo maps within source and destination.")
        if rendered[0] < source_frames[0] or rendered[1] > source_frames[1]:
            raise ValueError(f"An audio clip crosses a rendered source boundary on {track.name!r}.")

        identity = clip.id if move else str(uuid4())
        if clip.sample_anchor is None:
            new = replace(clip, id=identity, start_tick=clip.start_tick + target.start_tick - source.start_tick)
            # A fractional section start can cause independent rounding by a sample.
            if new.start_sample_at(clock, rate) - target_frames[0] != rendered[0] - source_frames[0]:
                raise ValueError(f"These section boundaries would shift a beat-locked clip by a sample on {track.name!r}.")
        else:
            if move:
                # Moving translates the exact anchor, not a rounded proxy on the render clock.
                anchor_rate = clip.sample_anchor.sample_rate
                shift = (target_span[0] - source_span[0]) * anchor_rate
                if shift.denominator != 1:
                    raise ValueError(f"The move is not an exact shift on the clip's sample clock on {track.name!r}.")
                anchor = SampleAnchor(clip.sample_anchor.sample + int(shift), anchor_rate)
                relative = round(anchor.seconds * rate) - target_frames[0]
                if relative != rendered[0] - source_frames[0]:
                    raise ValueError(f"The move would shift a sample-locked clip by a render sample on {track.name!r}.")
            else:
                anchor = SampleAnchor(target_frames[0] + rendered[0] - source_frames[0], rate)
            new = replace(clip, id=identity, sample_anchor=anchor, start_tick=clock.to_tick(anchor.seconds))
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
    if move:
        # Keep clip IDs/links and their track ordering; no media or other clips change.
        track.metadata[CLIPS] = [copies.get(item.id, item).to_dict() for item in clips]
    else:
        track.metadata[CLIPS] = [item.to_dict() for item in [*clips, *copies.values()]]
        store_crossfades(track, [*links, *linked])
    return len(copies)


def edit_section_contents(project, command):
    from .commands import _shape
    from .section_controls import plan_section_controls

    move = command["type"] == "move_section_contents"
    if move:
        _shape(command, {"type", "section_id", "start_tick"}, {"include_controls"})
    else:
        _shape(command, {"type", "section_id", "start_tick", "name"}, {"new_section_id", "include_controls"})
    include_controls = command.get("include_controls", False)
    if type(include_controls) is not bool:
        raise ValueError("Include MIDI controllers must be true or false.")
    source = section_by_id(project, command["section_id"])
    length = source.end_tick - source.start_tick
    start = require_int(command["start_tick"], "destination start tick", 0, MAX_TICK - length)
    if move and _overlaps(start, start + length, source.start_tick, source.end_tick):
        raise ValueError("Choose a destination that does not overlap the original section.")
    target = Section.from_dict({"id": source.id if move else command.get("new_section_id", str(uuid4())),
                                "name": source.name if move else command["name"],
                                "start_tick": start, "end_tick": start + length})
    others = [row for row in sections(project) if not move or row.id != source.id]
    project.metadata[SECTIONS] = [row.to_dict() for row in sorted([*others, target], key=lambda row: row.start_tick)]
    sections(project)  # Check section ID, overlaps, time and count before inspecting each track.
    clock = project.tempo_map
    source_span = (clock.seconds_fraction(source.start_tick), clock.seconds_fraction(source.end_tick))
    target_span = (clock.seconds_fraction(target.start_tick), clock.seconds_fraction(target.end_tick))
    same_tempo = _tempo_shape(clock, source.start_tick, source.end_tick) == _tempo_shape(
        clock, target.start_tick, target.end_tick)
    assets = audio_assets(project)
    controls = plan_section_controls(project, source, target) if include_controls else {}
    count = 0
    for track in project.tracks:
        if CLIPS in track.metadata:
            count += _edit_clips(project, track, assets, clock, source, target, source_span, target_span,
                                 same_tempo, move=move)
        else:
            count += _edit_notes(track, source, target, move=move, control_indexes=controls.get(track.id, ()))
    if not count:
        action = "move" if move else "copy"
        raise ValueError(f"The source section has no complete MIDI notes or audio clips to {action}.")
