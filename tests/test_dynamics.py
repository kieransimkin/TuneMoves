"""Linked dynamics, section-state verification, and render-receipt evidence."""
import json
import struct

import pytest

from test_arrangement import session_with_clip, wav
from test_mixer_inserts import pcm
from tunemoves.core.inserts import insert_chain
from tunemoves.core.mix_routing import mix_buses
from tunemoves.core.sections import sections
from tunemoves.render import render_project
from tunemoves.render.inserts import InsertChain


def compressor(**changes):
    return {"kind": "compressor", "threshold_db": -18, "ratio": 4, "attack_ms": 0,
            "release_ms": 100, "knee_db": 0, "makeup_db": 0, **changes}


def limiter(**changes):
    return {"kind": "limiter", "ceiling_db": -1, "release_ms": 50, **changes}


def level(db):
    return 32768 * 10 ** (db / 20)


def test_hard_and_soft_knee_transfer_is_linked_between_stereo_channels():
    for input_db, knee, attenuation in [(-24, 0, 0), (-6, 0, 9), (-18, 6, .5625)]:
        signal = [level(input_db), -level(input_db) / 4]
        chain = InsertChain(insert_chain([compressor(knee_db=knee, makeup_db=2)]), 48000)
        chain.apply(signal)
        assert signal == pytest.approx([level(input_db - attenuation + 2), -level(input_db - attenuation + 2) / 4])
        assert chain.dynamics()[0]["max_gain_reduction_db"] == pytest.approx(attenuation)


def test_attack_and_release_are_continuous_across_render_blocks():
    rack = insert_chain([compressor(attack_ms=20)])
    rate = 8000
    samples = [18000, -9000] * 1200 + [400, -200] * 1800
    full, a, b = samples[:], samples[:2000], samples[2000:]
    InsertChain(rack, rate).apply(full)
    split = InsertChain(rack, rate)
    split.apply(a)
    split.apply(b)
    assert a + b == full
    assert full[0] > full[400] > full[1000]
    assert full[2400] < full[-2] < 400


def test_limiter_stays_below_ceiling_without_hard_clipping_either_channel():
    chain = InsertChain(insert_chain([compressor(enabled=False), limiter(ceiling_db=-6)]), 48000)
    clip = [65536, -32768]
    chain.apply(clip)
    ceiling = level(-6)
    assert clip == pytest.approx([ceiling, -ceiling / 2])
    release = [1000, 500] * 4000
    chain.apply(release)
    assert release[0] < release[200] < release[-2] < 1000
    assert chain.dynamics() == [{"kind": "limiter", "rack_index": 1, "max_gain_reduction_db": 12.0206}]
    hot = [95000, 0]
    InsertChain(insert_chain([limiter(ceiling_db=0)]), 48000).apply(hot)
    assert hot[0] == pytest.approx(32767)
    with pytest.raises(ValueError, match="threshold_db"):
        insert_chain([compressor(threshold_db=float("nan"))])
    with pytest.raises(ValueError, match="release_ms"):
        insert_chain([limiter(release_ms=0)])


def test_track_and_bus_dynamics_match_full_mix_and_publish_receipt(tmp_path):
    source = wav(tmp_path / "source.wav", [18000] * 3900 + [450] * 4100)
    before = source.read_bytes()
    session, track = session_with_clip(source)
    p = session.apply({"type": "add_mix_bus", "name": "Dynamics bus"}, session.revision)
    bus, = mix_buses(p)
    session.apply({"type": "set_track_strip", "track_id": track,
                   "strip": {"bus_id": bus, "inserts": [compressor(release_ms=200)]}}, session.revision)
    session.apply({"type": "set_mix_bus", "bus_id": bus, "changes": {
        "inserts": [{"kind": "gain", "db": 12}, limiter(ceiling_db=-8)]}}, session.revision)
    p = session.apply({"type": "set_section", "name": "Recovery", "start_tick": 480, "end_tick": 960},
                      session.revision)
    full = render_project(p, tmp_path / "full.wav", sample_rate=8000, tail_seconds=0, cache_dir=tmp_path / "cache")
    section, = sections(p)
    part = render_project(p, tmp_path / "section.wav", sample_rate=8000, tail_seconds=0, cache_dir=tmp_path / "cache",
                          section_id=section.id)
    assert pcm(part.path) == pcm(full.path, 4000, 4000)
    assert struct.unpack("<hh", pcm(full.path, 0, 1))[0] == round(level(-8))
    report = json.loads(part.receipt_path.read_bytes())["stereo_routing"]["dynamics"]
    assert report["tracks"][track][0]["max_gain_reduction_db"] > 9
    assert report["buses"][bus][0]["rack_index"] == 1
    assert report["buses"][bus][0]["max_gain_reduction_db"] > 0
    assert "preceding effect history" in report["scope"]
    assert source.read_bytes() == before
