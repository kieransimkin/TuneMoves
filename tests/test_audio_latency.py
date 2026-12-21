"""Known sample offsets, ambiguity and bad calibration routing."""
from array import array
from fractions import Fraction
from random import Random

import pytest

from tunemoves.core.latency import CAPTURE_MS, measure_loopback, probe_pcm, template
from tunemoves.platform.process import ProcessCancelled


def loopback(rate=48000, offsets_us=(48_125, 48_125, 48_125), *, host_ms=10, invert=False, echo=False):
    frames = round(Fraction(CAPTURE_MS * rate, 1000))
    rng = Random(7)
    left = [rng.randint(-35, 35) + 9 for _ in range(frames)]
    probe = template(rate)
    _, _, positions = probe_pcm(rate)
    for start, offset in zip(positions, offsets_us):
        first = start + round(Fraction((offset + host_ms * 1000) * rate, 1_000_000))
        for index, sample in enumerate(probe):
            left[first + index] += round(sample * (-.36 if invert else .36))
            if echo:
                left[first + index + rate // 10] += round(sample * .38)
    return array("h", (value for sample in left for value in (sample, 0))).tobytes()


@pytest.mark.parametrize("invert", [False, True])
def test_calibration_recovers_known_offset_without_counting_host_gap_twice(invert):
    pcm = loopback(invert=invert)
    result = measure_loopback(pcm, 48000, 2, 10_000_000)
    assert abs(result.offset_us - 48125) <= 21
    assert result.spread_us <= 42
    assert min(result.scores) > .98


def test_refuses_silence_inconsistent_offsets_and_echo():
    with pytest.raises(ValueError, match="No clear"):
        measure_loopback(bytes(48000 * 1900 // 1000 * 2), 48000, 1, 0)
    with pytest.raises(ValueError, match="inconsistent"):
        measure_loopback(loopback(offsets_us=(22000, 25000, 19000)), 48000, 2, 10_000_000)
    with pytest.raises(ValueError, match="Multiple"):
        measure_loopback(loopback(echo=True), 48000, 2, 10_000_000)
    with pytest.raises(ValueError, match="clipped"):
        measure_loopback(array("h", [32767] * 480).tobytes(), 48000, 1, 0)


def test_calibration_can_be_cancelled_before_search():
    def check():
        raise ProcessCancelled("cancelled")

    with pytest.raises(ProcessCancelled, match="cancelled"):
        measure_loopback(loopback(), 48000, 2, 10_000_000, check=check)
