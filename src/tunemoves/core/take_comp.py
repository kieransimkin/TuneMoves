"""Create independent comp clips from reviewed section/take choices."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor
from uuid import uuid4

from .arrangement import AudioAsset, AudioClip, SampleAnchor, audio_assets, track_clips
from .sections import MAX_SECTIONS, Section, sections
from .timing import require_int

DEFAULT_EDGE_MS = 3
MAX_EDGE_MS = 20


@dataclass(frozen=True)
class CompCandidate:
    section: Section
    track_id: str
    track_name: str
    clip_id: str
    asset: AudioAsset
    anchor: SampleAnchor
    first: int
    last: int
    gain_db: float

    def clip(self, clock, edge_ms):
        require_int(edge_ms, "comp edge fade milliseconds", 0, MAX_EDGE_MS)
        fade = min((self.last - self.first) // 2, round(Fraction(edge_ms * self.asset.sample_rate, 1000)))
        return AudioClip(str(uuid4()), self.asset.id, clock.to_tick(self.anchor.seconds), self.first, self.last,
                         fade_in=fade, fade_out=fade, gain_db=self.gain_db, label=self.section.name,
                         sample_anchor=self.anchor)

    def pick(self):
        return {"section_id": self.section.id, "track_id": self.track_id, "clip_id": self.clip_id}


def comp_candidates(project):
    """List dry recorded clips covering each authored section on the current clock."""
    assets, clock = audio_assets(project), project.tempo_map
    takes = []
    for track in project.tracks:
        if not isinstance(track.metadata.get("recorded_audio"), dict):
            continue
        for clip in track_clips(track):
            asset = assets[clip.asset_id]
            origin = clip.start_seconds(clock)
            takes.append((track, clip, asset, origin, origin + Fraction(clip.frames, asset.sample_rate)))
    results = {}
    for section in sections(project):
        start, end = (clock.seconds_fraction(tick) for tick in (section.start_tick, section.end_tick))
        available = results[section.id] = []
        for track, clip, asset, origin, last in takes:
            rate = asset.sample_rate
            tolerance = Fraction(1, rate)
            if origin > start + tolerance or last < end - tolerance:
                continue
            shift = max(0, ceil((start - origin) * rate))
            first = clip.source_start + shift
            target = ceil(origin * rate + shift)
            count = min(clip.source_end - first, floor(end * rate) - target)
            if count <= 0:
                continue
            available.append(CompCandidate(section, track.id, track.name, clip.id, asset,
                                           SampleAnchor(target, rate), first, first + count, clip.gain_db))
    return results


def plan_comp(project, picks, edge_ms=DEFAULT_EDGE_MS):
    require_int(edge_ms, "comp edge fade milliseconds", 0, MAX_EDGE_MS)
    if not isinstance(picks, list) or not 1 <= len(picks) <= MAX_SECTIONS:
        raise ValueError("Choose at least one section and one recorded take per section.")
    by_section = comp_candidates(project)
    selected = {}
    for row in picks:
        if (not isinstance(row, dict) or set(row) != {"section_id", "track_id", "clip_id"}
                or not all(isinstance(value, str) for value in row.values())):
            raise ValueError("Each comp choice needs a section, track and clip.")
        key = row["section_id"]
        if key in selected:
            raise ValueError("Choose only one take per section.")
        match = next((item for item in by_section.get(key, ()) if item.pick() == row), None)
        if match is None:
            raise ValueError("A selected take no longer covers its section.")
        selected[key] = match
    return [(selected[key], selected[key].clip(project.tempo_map, edge_ms)) for key in by_section if key in selected]
