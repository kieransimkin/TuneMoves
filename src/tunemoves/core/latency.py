"""Deterministic, bounded loopback pulse measurement; no recorded samples are saved."""
from array import array
from dataclasses import dataclass
from fractions import Fraction
import math
from statistics import median

from .timing import require_int

CAPTURE_MS = 1900
PROBE_POSITIONS_MS = (200, 650, 1120)
MAX_DELAY_MS = 350
EARLY_MARGIN_MS = 30


@dataclass(frozen=True)
class LoopbackResult:
    offset_us: int
    spread_us: int
    scores: tuple[float, ...]


def template(rate):
    count = round(Fraction(18 * rate, 1000))
    return tuple(round(6300 * math.sin(math.pi * i / (count - 1)) ** 2
                       * math.sin(2 * math.pi * (480 * i / rate + 620 * i * i / (rate * count))))
                 for i in range(count))


def probe_pcm(rate):
    """Native-endian stereo Int16 calibration signal and its exact start frames."""
    require_int(rate, "loopback sample rate", 8000, 96000)
    frames = round(Fraction(rate * 1650, 1000))
    probe = template(rate)
    positions = tuple(round(Fraction(ms * rate, 1000)) for ms in PROBE_POSITIONS_MS)
    samples = array("h", [0]) * (frames * 2)
    doubled = array("h", (value for value in probe for _ in range(2)))
    for position in positions:
        samples[position * 2:(position + len(probe)) * 2] = doubled
    return samples.tobytes(), frames, positions


def measure_loopback(pcm, rate, channels, host_start_ns, *, check=lambda: None):
    """Measure the repeatable residual beyond the already-accounted host start gap."""
    require_int(rate, "loopback sample rate", 8000, 96000)
    require_int(channels, "loopback channels", 1, 2)
    require_int(host_start_ns, "input-to-output host start gap", 0, 250_000_000)
    frame_bytes = 2 * channels
    max_size = round(Fraction(rate * CAPTURE_MS, 1000)) * frame_bytes
    if not pcm or len(pcm) > max_size or len(pcm) % frame_bytes:
        raise ValueError("Expected a bounded, whole-frame PCM calibration capture.")
    data = array("h", pcm)[::channels]  # The first input channel is the reference.
    if sum(abs(value) >= 32760 for value in data) > rate // 1000:
        raise ValueError("Calibration input clipped. Lower the loopback input gain.")
    wave = template(rate)
    stride = max(1, rate // 8000)
    coarse = wave[::stride]
    norm = math.sqrt(sum(value * value for value in wave))
    coarse_norm = math.sqrt(sum(value * value for value in coarse))
    host_frames = Fraction(host_start_ns * rate, 1_000_000_000)

    def score(first, signature, step, signature_norm):
        samples = data[first:first + len(wave):step]
        energy = sum(value * value for value in samples)
        if energy < len(signature) * 45**2:
            return 0.0
        return sum(a * b for a, b in zip(samples, signature)) / (math.sqrt(energy) * signature_norm)

    offsets, results = [], []
    for nominal_ms in PROBE_POSITIONS_MS:
        check()
        nominal = round(Fraction(nominal_ms * rate, 1000)) + host_frames
        low = max(0, math.floor(nominal - Fraction(EARLY_MARGIN_MS * rate, 1000)))
        high = min(len(data) - len(wave), math.ceil(nominal + Fraction(MAX_DELAY_MS * rate, 1000)))
        if high <= low:
            raise ValueError("Calibration ended before all three test pulses could be recorded.")
        peaks = []
        for index, start in enumerate(range(low, high + 1, stride)):
            if index % 256 == 0:
                check()
            peaks.append((abs(score(start, coarse, stride, coarse_norm)), start))
        ranked = sorted(peaks, reverse=True)
        def refine(start):
            candidates = [(frame, score(frame, wave, 1, norm))
                          for frame in range(max(low, start - stride), min(high, start + stride) + 1)]
            return max((abs(value), frame, value) for frame, value in candidates)

        best = refine(ranked[0][1])
        if best[0] < .67:
            raise ValueError("No clear loopback signal. Check the return path and first input channel.")
        alternate = next((start for _, start in ranked if abs(start - best[1]) >= .008 * rate), None)
        if alternate is not None and refine(alternate)[0] >= best[0] * .9:
            raise ValueError("Multiple loopback returns match the test signal. Use one direct return path.")
        offsets.append(Fraction(best[1]) - nominal)
        results.append(best[2])

    spread = (max(offsets) - min(offsets)) / rate * 1_000_000
    if spread > 2000 or not (all(value > 0 for value in results) or all(value < 0 for value in results)):
        raise ValueError("Loopback timing was inconsistent. Check the routing and run calibration again.")
    return LoopbackResult(round(median(offsets) / rate * 1_000_000), round(spread),
                          tuple(round(abs(value), 3) for value in results))
