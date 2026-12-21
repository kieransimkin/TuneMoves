"""Preview and clear complete notes and audio clips without touching media."""
from dataclasses import dataclass, replace

from .arrangement import CLIPS, audio_assets, track_clips
from .crossfades import store_crossfades, track_crossfades
from .freeze import FROZEN
from .section_copy import _overlaps
from .sections import SECTIONS, Section, section_by_id, sections


@dataclass(frozen=True)
class TrackClear:
    track_id: str
    track_name: str
    note_events: frozenset[int] = frozenset()
    clip_ids: frozenset[str] = frozenset()
    crossfades: int = 0

    def to_dict(self):
        return {"track_id": self.track_id, "track_name": self.track_name,
                "notes": len(self.note_events) // 2,
                "clips": len(self.clip_ids), "crossfades": self.crossfades}


@dataclass(frozen=True)
class SectionClear:
    section: Section
    revision: int
    remove_marker: bool
    tracks: tuple[TrackClear, ...]

    def to_dict(self):
        tracks = [track.to_dict() for track in self.tracks]
        return {"section": self.section.to_dict(), "revision": self.revision,
                "remove_marker": self.remove_marker, "tracks": tracks,
                "notes": sum(track["notes"] for track in tracks),
                "clips": sum(track["clips"] for track in tracks),
                "crossfades": sum(track["crossfades"] for track in tracks)}


def _note_clear(track, section):
    from .commands import _pairs

    matched, selected = set(), set()
    pairs = _pairs(track)
    for pair in pairs:
        indexes = pair.on_index, pair.off_index
        matched.update(indexes)
        first, last = pair.on.tick, pair.off.tick
        if not _overlaps(first, last, section.start_tick, section.end_tick):
            continue
        if first < section.start_tick or last > section.end_tick:
            raise ValueError(f"A MIDI note crosses the section boundary on {track.name!r}.")
        selected.update(indexes)

    for index, event in enumerate(track.events):
        if index in matched or event.is_meta or event.message["type"] not in {"note_on", "note_off"}:
            continue
        in_range = section.start_tick <= event.tick < section.end_tick
        could_be_held = (event.tick < section.end_tick
                         and event.message["type"] == "note_on" and event.message["velocity"] > 0)
        if in_range or could_be_held:
            raise ValueError(f"Unpaired MIDI notes prevent a safe section clear on {track.name!r}.")
    if selected:
        if FROZEN in track.metadata:
            raise ValueError(f"Thaw {track.name!r} before clearing section notes on that track.")
        remaining = replace(track, events=[row for index, row in enumerate(track.events) if index not in selected])
        expected = {pair.identity for pair in pairs if pair.on_index not in selected}
        if {pair.identity for pair in _pairs(remaining)} != expected:
            raise ValueError(f"Clearing would rematch other MIDI events on {track.name!r}.")
    return frozenset(selected)


def _clip_clear(track, project, assets, clock, source_span, source_frames):
    rate = project.sample_rate
    selected = set()
    for clip in track_clips(track):
        asset = assets[clip.asset_id]
        first, last = clip.start_seconds(clock), clip.end_seconds(clock, asset)
        rendered = clip.start_sample_at(clock, rate), clip.end_sample(clock, asset, rate)
        if not _overlaps(first, last, *source_span) and not _overlaps(*rendered, *source_frames):
            continue
        if (first < source_span[0] or last > source_span[1]
                or rendered[0] < source_frames[0] or rendered[1] > source_frames[1]):
            raise ValueError(f"An audio clip crosses the section boundary on {track.name!r}.")
        selected.add(clip.id)
    count = 0
    for link in track_crossfades(track):
        left = link.outgoing_id in selected
        right = link.incoming_id in selected
        if left != right:
            raise ValueError(f"A crossfade links across the section boundary on {track.name!r}.")
        count += left and right
    return frozenset(selected), count


def plan_section_clear(project, section_id, *, remove_marker=False):
    """Read-only preflight; command application re-plans against its revision."""
    if type(remove_marker) is not bool:
        raise ValueError("Remove marker must be true or false.")
    section = section_by_id(project, section_id)
    clock = project.tempo_map
    source_span = clock.seconds_fraction(section.start_tick), clock.seconds_fraction(section.end_tick)
    source_frames = section.sample_range(project, project.sample_rate)
    assets = audio_assets(project)
    tracks = []
    for track in project.tracks:
        if CLIPS in track.metadata:
            clips, links = _clip_clear(track, project, assets, clock, source_span, source_frames)
            if clips:
                tracks.append(TrackClear(track.id, track.name, clip_ids=clips, crossfades=links))
        else:
            notes = _note_clear(track, section)
            if notes:
                tracks.append(TrackClear(track.id, track.name, note_events=notes))
    if not tracks:
        raise ValueError("The section has no complete MIDI notes or audio clips to clear. For the marker only, use Remove section.")
    return SectionClear(section, project.revision, remove_marker, tuple(tracks))


def clear_section_contents(project, command):
    from .commands import _shape

    _shape(command, {"type", "section_id"}, {"remove_marker"})
    plan = plan_section_clear(project, command["section_id"], remove_marker=command.get("remove_marker", False))
    changes = {row.track_id: row for row in plan.tracks}
    for track in project.tracks:
        change = changes.get(track.id)
        if change is None:
            continue
        if change.clip_ids:
            # Keep original records/ordering for unrelated clips and all media asset entries.
            track.metadata[CLIPS] = [row for row in track.metadata[CLIPS] if row["id"] not in change.clip_ids]
            store_crossfades(track, (row for row in track_crossfades(track)
                                     if row.outgoing_id not in change.clip_ids))
        else:
            track.events = [row for index, row in enumerate(track.events) if index not in change.note_events]
    if plan.remove_marker:
        remaining = [row.to_dict() for row in sections(project) if row.id != plan.section.id]
        if remaining:
            project.metadata[SECTIONS] = remaining
        else:
            project.metadata.pop(SECTIONS, None)
