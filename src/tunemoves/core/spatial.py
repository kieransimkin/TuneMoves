"""Portable authored 3D object positions; no dependency on a licensed codec."""
from bisect import bisect_right
from dataclasses import asdict, dataclass, field
import math

from .timing import require_int

SPATIAL = 'spatial'


def number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{name} must be finite and between {low} and {high}.')
    return float(value)


@dataclass(frozen=True)
class Position:
    tick: int = 0
    azimuth: float = 0.0  # positive right; front = 0
    elevation: float = 0.0
    spread: float = 60.0  # separation of the two stereo objects, degrees
    gain_db: float = 0.0

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.keys() - {'tick', 'azimuth', 'elevation', 'spread', 'gain_db'}:
            raise ValueError('Invalid spatial position fields.')
        return cls(require_int(data.get('tick', 0), 'spatial tick', 0),
                   number(data.get('azimuth', 0), 'azimuth', -180, 180),
                   number(data.get('elevation', 0), 'elevation', -90, 90),
                   number(data.get('spread', 60), 'spread', 0, 180),
                   number(data.get('gain_db', 0), 'spatial gain', -96, 12))


@dataclass(frozen=True)
class SpatialSettings:
    keyframes: tuple[Position, ...] = (Position(),)
    binaural_mode: str = 'mid'  # authoring intent only, not a Dolby metadata claim

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.keys() - {'keyframes', 'binaural_mode'}:
            raise ValueError('Spatial settings require keyframes and optional binaural_mode.')
        items = data.get('keyframes', [{}])
        if not isinstance(items, list) or not 1 <= len(items) <= 10000:
            raise ValueError('Provide 1–10000 spatial keyframes.')
        frames = tuple(Position.from_dict(item) for item in items)
        if frames[0].tick != 0 or any(a.tick >= b.tick for a, b in zip(frames, frames[1:])):
            raise ValueError('Spatial keyframes must begin at tick zero and increase strictly.')
        mode = data.get('binaural_mode', 'mid')
        if mode not in ('off', 'near', 'mid', 'far'):
            raise ValueError('Binaural intent must be off, near, mid or far.')
        return cls(frames, mode)

    @classmethod
    def from_track(cls, track):
        return cls.from_dict(track.metadata.get(SPATIAL, {}))

    def to_dict(self):
        return {'keyframes': [asdict(item) for item in self.keyframes], 'binaural_mode': self.binaural_mode}

    def sample_curve(self, tempo_map, rate):
        # Coalesce tick positions that quantize to the same output sample.
        return SampleCurve(tuple({tempo_map.to_samples(k.tick, rate): k for k in self.keyframes}.items()))


@dataclass(frozen=True)
class SampleCurve:
    points: tuple[tuple[int, Position], ...]
    samples: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "samples", tuple(p[0] for p in self.points))

    def at(self, sample):
        index = max(0, bisect_right(self.samples, sample) - 1)
        start, a = self.points[index]
        if index == len(self.points) - 1:
            return a
        end, b = self.points[index + 1]
        t = max(0, min(1, (sample - start) / (end - start)))
        delta = (b.azimuth - a.azimuth + 180) % 360 - 180
        return Position(a.tick, (a.azimuth + t * delta + 180) % 360 - 180,
                        a.elevation + t * (b.elevation - a.elevation),
                        a.spread + t * (b.spread - a.spread),
                        a.gain_db + t * (b.gain_db - a.gain_db))


def object_position(p, side):
    return ((p.azimuth + side * p.spread / 2 + 180) % 360 - 180, p.elevation)
