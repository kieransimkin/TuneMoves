"""Bounded-block PCM mixing for non-destructive arrangement clips.

Only final mixdown clips to int16; overlapping clips and instrument tracks sum
in floating-point PCM units. Linear interpolation is a deterministic preview
resampler, not the planned production-grade band-limited resampler.
"""
from __future__ import annotations

from array import array
from dataclasses import dataclass
from pathlib import Path
import sys
import wave

from tunemoves.core.arrangement import AudioAsset, AudioClip, audio_assets, track_clips
from tunemoves.instruments.soundfont import file_sha256


@dataclass(frozen=True)
class PlacedClip:
    track_id: str
    asset: AudioAsset
    clip: AudioClip
    start: int
    end: int
    gain_db: float

    def receipt(self):
        return {"track_id": self.track_id, "asset": self.asset.to_dict(),
                "clip": self.clip.to_dict(), "start_sample": self.start,
                "end_sample": self.end, "track_gain_db": self.gain_db}


def placed_clips(project, selected, sample_rate):
    assets = audio_assets(project)
    clock = project.tempo_map
    result = []
    for track, mix in selected:
        for clip in track_clips(track):
            asset = assets[clip.asset_id]
            start = clock.to_samples(clip.start_tick, sample_rate)
            end = clip.end_sample(clock, asset, sample_rate)
            if end <= start:
                raise ValueError(f"Clip {clip.label!r} is shorter than one output sample.")
            result.append(PlacedClip(track.id, asset, clip, start, end, mix.gain_db))
    return result


class AudioMixer:
    def __init__(self, placements, rate, stack, master_gain_db, cancelled):
        self.placements = placements
        self.rate = rate
        self.readers = {}
        self.master_gain_db = master_gain_db
        self.cancelled = cancelled
        self.assets = {p.asset.id: p.asset for p in placements}
        for key, asset in self.assets.items():
            self.cancelled()
            path = asset.verify()
            self.readers[key] = stack.enter_context(wave.open(str(path), "rb"))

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
            base = min(clip.frames - 1, offset // self.rate)
            limit = min(clip.frames, stop // self.rate + 2)
            reader.setpos(clip.source_start + base)
            data = array("h", reader.readframes(limit - base))
            if sys.byteorder != "little":
                data.byteswap()
            if len(data) != (limit - base) * channels:
                raise ValueError(f"Audio source truncated during rendering: {p.asset.path}")
            gain = 10 ** (((p.gain_db if track_gain else 0) + clip.gain_db + self.master_gain_db) / 20)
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
                g = gain * envelope
                out = (frame - start) * 2
                for channel in range(2):
                    ch = min(channel, channels - 1)
                    left_value = data[(pos - base) * channels + ch]
                    right_value = data[(right - base) * channels + ch]
                    value = (left_value + (right_value - left_value) * frac) * g
                    total[out + channel] += value
                    if stem is not None:
                        stem[out + channel] += value
                offset += source_rate

    def verify(self):
        for asset in self.assets.values():
            self.cancelled()
            if file_sha256(Path(asset.path)) != asset.sha256:
                raise ValueError(f"Audio source changed during rendering: {asset.path}")
