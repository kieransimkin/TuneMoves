"""Bounded-block PCM mixing for non-destructive arrangement clips.

Only final integer mixdown clips; overlapping clips and instrument tracks
sum in floating-point PCM units. Sample-rate conversion is either the original
linear path or bounded centered filtering for offline exports.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from math import cos, pi, sin
from pathlib import Path

from tunemoves.core.arrangement import AudioAsset, AudioClip, audio_assets, track_clips
from tunemoves.core.crossfades import ordered_overlap, track_crossfades
from tunemoves.core.wave_source import open_source
from tunemoves.instruments.soundfont import file_sha256
from .resample import filtered_sample, kernel_bank, read_neighborhood


@dataclass(frozen=True, slots=True)
class FadeEdge:
    start_sample: int
    end_sample: int
    rising: bool
    curve: str
    partner_id: str

    def gain_at(self, frame):
        if not self.start_sample <= frame < self.end_sample:
            return 1.0
        amount = (frame - self.start_sample) / (self.end_sample - self.start_sample - 1)
        if self.curve == "linear":
            return amount if self.rising else 1.0 - amount
        if amount in (0.0, 1.0):
            return amount if self.rising else 1.0 - amount
        return sin(amount * pi / 2) if self.rising else cos(amount * pi / 2)


@dataclass(frozen=True)
class PlacedClip:
    track_id: str
    asset: AudioAsset
    clip: AudioClip
    start: int
    end: int
    gain_db: float
    crossfades: tuple[FadeEdge, ...] = ()

    def receipt(self):
        return {"track_id": self.track_id, "asset": self.asset.to_dict(),
                "clip": self.clip.to_dict(), "start_sample": self.start,
                "end_sample": self.end, "track_gain_db": self.gain_db,
                **({"crossfades": [asdict(edge) for edge in self.crossfades]} if self.crossfades else {})}


def placed_clips(project, selected, sample_rate):
    assets = audio_assets(project)
    clock = project.tempo_map
    result = []
    for track, mix in selected:
        placements = {}
        for clip in track_clips(track):
            asset = assets[clip.asset_id]
            start = clock.to_samples(clip.start_tick, sample_rate)
            end = clip.end_sample(clock, asset, sample_rate)
            if end <= start:
                raise ValueError(f"Clip {clip.label!r} is shorter than one output sample.")
            placements[clip.id] = PlacedClip(track.id, asset, clip, start, end, mix.gain_db)
        edges = defaultdict(list)
        for item in track_crossfades(track):
            left, right = placements[item.outgoing_id], placements[item.incoming_id]
            window = ordered_overlap(left.start, left.end, right.start, right.end)
            if window is None:
                continue
            edges[left.clip.id].append(FadeEdge(*window, False, item.curve, right.clip.id))
            edges[right.clip.id].append(FadeEdge(*window, True, item.curve, left.clip.id))
        result.extend(replace(p, crossfades=tuple(edges[p.clip.id])) if p.clip.id in edges else p
                      for p in placements.values())
    return result


class AudioMixer:
    def __init__(self, placements, rate, stack, master_gain_db, cancelled, *, resampler="linear"):
        self.placements = placements
        self.rate = rate
        self.resampler = resampler
        self.readers = {}
        self.master_gain_db = master_gain_db
        self.cancelled = cancelled
        self.assets = {p.asset.id: p.asset for p in placements}
        for key, asset in self.assets.items():
            self.cancelled()
            path = asset.verify(check=self.cancelled)
            reader = stack.enter_context(open_source(path))
            asset.match_source(reader)
            self.readers[key] = reader

    def add_block(self, total, start, count, *, placements=None, track_gain=True, contributions=None):
        for p in self.placements if placements is None else placements:
            first, last = max(start, p.start), min(start + count, p.end)
            if first >= last:
                continue
            self.cancelled()
            stem = contributions[p.track_id] if contributions is not None else None
            reader = self.readers[p.asset.id]
            clip, source_rate, channels = p.clip, p.asset.sample_rate, p.asset.channels
            # Integer arithmetic keeps interpolation phase stable at block boundaries.
            offset = (first - p.start) * source_rate
            stop = (last - 1 - p.start) * source_rate
            bank = (kernel_bank(source_rate, self.rate)
                    if self.resampler == "bandlimited" and source_rate != self.rate else None)
            if bank is None:
                base = min(clip.frames - 1, offset // self.rate)
                limit = min(clip.frames, stop // self.rate + 2)
                data = reader.mixer_samples(clip.source_start + base, limit - base)
            else:
                origin_phase = offset // self.rate
                signals = read_neighborhood(reader, clip, origin_phase, stop // self.rate, bank, channels)
            gain = 10 ** (((p.gain_db if track_gain else 0) + clip.gain_db + self.master_gain_db) / 20)
            crossfades = tuple(edge for edge in p.crossfades
                               if first < edge.end_sample and last > edge.start_sample)
            for frame in range(first, last):
                phase, remainder = divmod(offset, self.rate)
                pos = min(clip.frames - 1, phase)
                right = min(clip.frames - 1, pos + 1)
                frac = remainder / self.rate if right != pos else 0
                source_pos = pos + frac
                envelope = 1.0
                if clip.fade_in:
                    envelope = min(envelope, source_pos / max(1, clip.fade_in - 1))
                if clip.fade_out:
                    envelope = min(envelope, max(0, clip.frames - 1 - source_pos) / max(1, clip.fade_out - 1))
                for edge in crossfades:
                    envelope *= edge.gain_at(frame)
                g = gain * envelope
                out = (frame - start) * 2
                if bank is not None:
                    weights = bank.weights(remainder)
                    sample_offset = phase - origin_phase
                for channel in range(2):
                    ch = min(channel, channels - 1)
                    if bank is None:
                        left_value = data[(pos - base) * channels + ch]
                        right_value = data[(right - base) * channels + ch]
                        value = (left_value + (right_value - left_value) * frac) * g
                    else:
                        value = filtered_sample(signals[ch], weights, sample_offset, bank.taps) * g
                    total[out + channel] += value
                    if stem is not None:
                        stem[out + channel] += value
                offset += source_rate

    def verify(self):
        for asset in self.assets.values():
            self.cancelled()
            if file_sha256(Path(asset.path), check=self.cancelled) != asset.sha256:
                raise ValueError(f"Audio source changed during rendering: {asset.path}")
