"""Bounded stereo SRC proof using authored sine waves and trimmed clips."""
import json
import math

import pytest

from test_arrangement import session_with_clip, update, wav
from test_high_resolution_wav import float_values
from tunemoves.core.sections import sections
from tunemoves.render import render_project
from tunemoves.render.preflight import inspect_render
from tunemoves.render.resample import kernel_bank
from tunemoves.render.stems import export_mix_stems


def render(project, target, *, rate=48000, resampler="bandlimited", **options):
    return render_project(project, target, sample_rate=rate, tail_seconds=0,
                          cache_dir=target.parent / "cache", resampler=resampler, **options)


def tone(path, hz, rate, count):
    return wav(path, [round(18000 * math.sin(2 * math.pi * hz * n / rate)) for n in range(count)], rate=rate)


def rms(samples):
    return math.sqrt(math.fsum(value * value for value in samples) / len(samples))


def test_downsampling_preserves_passband_and_rejects_alias(tmp_path):
    low = tone(tmp_path / "in-band.wav", 1200, 96000, 19200)
    high = tone(tmp_path / "stop-band.wav", 30000, 96000, 19200)
    for i, path in enumerate((low, high)):
        session, _ = session_with_clip(path)
        linear = render(session.project, tmp_path / f"linear-{i}.wav", resampler="linear", encoding="float32")
        filtered = render(session.project, tmp_path / f"band-{i}.wav", encoding="float32")
        assert linear.frames == filtered.frames == 9600
        legacy_rms = rms(float_values(linear.path)[1024:-1024])
        filtered_rms = rms(float_values(filtered.path)[1024:-1024])
        if i == 0:
            assert filtered_rms / legacy_rms == pytest.approx(1, rel=0.001)
        else:
            assert filtered_rms / legacy_rms < 0.0003163  # more than 70 dB alias rejection
        metadata = json.loads(filtered.receipt_path.read_bytes())
        assert metadata["resampling"] == {"mode": "bandlimited", "profile": "blackman-sinc-v1"}


def test_matching_rate_is_bit_identical(tmp_path):
    source = tone(tmp_path / "same.wav", 2999, 48000, 12000)
    session, _ = session_with_clip(source)
    fast = render(session.project, tmp_path / "fast.wav", encoding="pcm24", resampler="linear")
    filtered = render(session.project, tmp_path / "filtered.wav", encoding="pcm24")
    assert fast.path.read_bytes() == filtered.path.read_bytes()


def test_trim_padding_never_pulls_neighbour_samples_into_clip(tmp_path):
    values = [round(7000 * math.sin(n / 19)) for n in range(500)]
    wrapped = wav(tmp_path / "neighbours.wav", [26000] * 60 + values + [-29000] * 41, rate=44100)
    standalone = wav(tmp_path / "trim-reference.wav", values, rate=44100)
    session, track = session_with_clip(wrapped)
    trimmed = update(session, track, {"source_start": 60, "source_end": 560})
    other, _ = session_with_clip(standalone)
    a = render(trimmed, tmp_path / "trimmed.wav", encoding="float32")
    b = render(other.project, tmp_path / "standalone.wav", encoding="float32")
    assert a.path.read_bytes() == b.path.read_bytes()


def test_sections_and_stems_keep_the_same_filter_clock(tmp_path):
    source = tone(tmp_path / "uneven-rate.wav", 3400, 44100, 48000)
    session, track = session_with_clip(source)
    session.apply({"type": "set_track_strip", "track_id": track,
                   "strip": {"inserts": [{"kind": "delay", "ms": 8, "feedback": 0.2, "wet": 0.5}]}},
                  session.revision)
    full = render(session.project, tmp_path / "full.wav")
    project = session.apply({"type": "set_section", "name": "After block boundary",
                             "start_tick": 177, "end_tick": 529}, session.revision)
    selection, = sections(project)
    first, last = selection.sample_range(project, 48000)
    stems = export_mix_stems(project, tmp_path / "stems", sample_rate=48000, section_id=selection.id,
                             resampler="bandlimited", tail_seconds=0, cache_dir=tmp_path / "cache")
    assert stems.frames == last - first
    assert stems.path.read_bytes()[44:] == full.path.read_bytes()[44 + first * 4:44 + last * 4]
    metadata = json.loads(stems.manifest.read_bytes())
    assert metadata["resampling"]["mode"] == "bandlimited"
    assert inspect_render(project, resampler="bandlimited").resampling == metadata["resampling"]


def test_kernel_memory_is_bounded_for_an_unusual_ratio():
    bank = kernel_bank(383999, 8000)
    assert (bank.phases + 1) * bank.taps <= 262144
    weights = bank.weights(325)
    assert math.fsum(weights) == pytest.approx(1.0)
