"""Bounded, centered sample-rate conversion for offline clip rendering.

The mixer supplies the exact integer phase relative to each authored clip.
We never read beyond its source trim or keep a stateful block-to-block clock.
"""
from array import array
from functools import lru_cache
from math import ceil, cos, fsum, gcd, pi, sin
from operator import mul

RESAMPLERS = ("linear", "bandlimited")
BANDLIMITED_PROFILE = "blackman-sinc-v1"
_LOBES = 24
_MAX_PHASES = 512
_MAX_COEFFICIENTS = 262144


def validate_resampler(name):
    if name not in RESAMPLERS:
        raise ValueError("Choose linear or bandlimited audio resampling.")
    return name


def describe_resampler(name):
    validate_resampler(name)
    return {"mode": name, "profile": BANDLIMITED_PROFILE if name == "bandlimited" else "linear-v1"}


class KernelBank:
    def __init__(self, source_rate, output_rate):
        self.rate = output_rate
        self.step = gcd(source_rate, output_rate)
        natural = output_rate // self.step
        self.cutoff = 0.94 * min(1.0, output_rate / source_rate)
        self.radius = ceil(_LOBES / self.cutoff)
        self.taps = 2 * self.radius
        limit = min(_MAX_PHASES, _MAX_COEFFICIENTS // self.taps - 1)
        self.phases = min(natural, limit)
        self.exact = self.phases == natural
        self._rows = {}

    def weights(self, remainder):
        phase = (
            remainder // self.step if self.exact
            else (remainder * self.phases + self.rate // 2) // self.rate
        )
        row = self._rows.get(phase)
        if row is None:
            frac = phase / self.phases
            weights = []
            for i in range(1 - self.radius, self.radius + 1):
                distance = i - frac
                if abs(distance) >= self.radius:
                    weights.append(0.0)
                    continue
                angle = pi * distance / self.radius
                window = 0.42 + 0.5 * cos(angle) + 0.08 * cos(2 * angle)
                sinc = self.cutoff if distance == 0 else sin(pi * self.cutoff * distance) / (pi * distance)
                weights.append(sinc * window)
            normal = fsum(weights)
            row = self._rows.setdefault(phase, array("d", (value / normal for value in weights)))
        return row


@lru_cache(maxsize=8)
def kernel_bank(source_rate, output_rate):
    """Common rational conversions use exact phases; unusual ratios use a bounded table."""
    return KernelBank(source_rate, output_rate)


def read_neighborhood(reader, clip, first_phase, last_phase, bank, channels):
    """Take a bounded block with constant extension at the two trim boundaries."""
    needed_first = first_phase - bank.radius + 1
    needed_last = last_phase + bank.radius + 1
    origin = max(0, needed_first)
    limit = min(clip.frames, needed_last)
    data = reader.mixer_samples(clip.source_start + origin, limit - origin)

    def padded(channel):
        signal = data[channel::channels] if channels == 2 else data
        if needed_first < 0:
            signal = array(signal.typecode, [signal[0]]) * -needed_first + signal
        if needed_last > clip.frames:
            signal.extend(array(signal.typecode, [signal[-1]]) * (needed_last - clip.frames))
        return signal

    return (padded(0), padded(1)) if channels == 2 else (padded(0),)


def filtered_sample(signal, weights, offset, taps):
    return sum(map(mul, weights, signal[offset:offset + taps]))
