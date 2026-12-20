"""Explicit non-destructive audio transition pairs, evaluated on the render clock."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .arrangement import CLIPS, _uuid

CROSSFADES = "audio_crossfades"
CURVES = ("linear", "equal-power")
MAX_PAIRS = 4096


@dataclass(frozen=True, slots=True)
class Crossfade:
    outgoing_id: str
    incoming_id: str
    curve: str

    @classmethod
    def from_dict(cls, record):
        try:
            transition = cls(**record)
        except TypeError as error:
            raise ValueError("Invalid audio crossfade fields.") from error
        _uuid(transition.outgoing_id, "Outgoing clip ID")
        _uuid(transition.incoming_id, "Incoming clip ID")
        if transition.outgoing_id == transition.incoming_id or transition.curve not in CURVES:
            raise ValueError("Crossfade requires two different clips and a supported curve.")
        return transition

    def links(self, clip_id):
        return clip_id in (self.outgoing_id, self.incoming_id)


def track_crossfades(track):
    values = track.metadata.get(CROSSFADES, [])
    if not isinstance(values, list) or len(values) > MAX_PAIRS:
        raise ValueError("Crossfades must be a bounded list.")
    return [Crossfade.from_dict(row) for row in values]


def validate_crossfades(track, clips):
    if CROSSFADES in track.metadata and CLIPS not in track.metadata:
        raise ValueError("Crossfades require an audio track.")
    ids = {item.id for item in clips}
    incoming, outgoing = set(), set()
    for row in track_crossfades(track):
        if row.outgoing_id not in ids or row.incoming_id not in ids:
            raise ValueError("A crossfade must reference two clips on its own track.")
        if row.outgoing_id in outgoing or row.incoming_id in incoming:
            raise ValueError("A clip can have one crossfade on each edge.")
        outgoing.add(row.outgoing_id)
        incoming.add(row.incoming_id)


def store_crossfades(track, rows):
    items = [asdict(row) for row in rows]
    if items:
        track.metadata[CROSSFADES] = items
    else:
        track.metadata.pop(CROSSFADES, None)


def forget_clip(track, clip_id):
    if CROSSFADES in track.metadata:
        store_crossfades(track, (row for row in track_crossfades(track) if not row.links(clip_id)))


def ordered_overlap(left_start, left_end, right_start, right_end):
    """A top-to-tail overlap, never containment (or an ambiguous shared edge)."""
    if left_start < right_start < left_end < right_end and left_end - right_start >= 2:
        return right_start, left_end
    return None


def project_overlap(project, outgoing, incoming, assets, *, rate=None):
    rate = project.sample_rate if rate is None else rate
    clock = project.tempo_map
    return ordered_overlap(
        clock.to_samples(outgoing.start_tick, rate), outgoing.end_sample(clock, assets[outgoing.asset_id], rate),
        clock.to_samples(incoming.start_tick, rate), incoming.end_sample(clock, assets[incoming.asset_id], rate),
    )
