"""Sample-locked recording placement and short authenticated backing review."""
from fractions import Fraction
from io import BytesIO
import struct
import wave

import pytest

from test_arrangement import session_with_clip, wav
from tunemoves.core import new_project
from tunemoves.core.arrangement import AudioClip, inspect_audio, track_clips
from tunemoves.core.audio_recording import recording_command
from tunemoves.core.commands import ProjectSession
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project
from tunemoves.render.overdub import audition_overdub, prepare_backing_cue


def test_offset_before_zero_only_trims_clip_and_never_changes_source(tmp_path):
    path = wav(tmp_path / "take.wav", [900] * 80 + [1000] * 80)
    asset = inspect_audio(path)
    original = path.read_bytes()
    session = ProjectSession(new_project("take"))
    edit = recording_command(asset, 0, "Lead-in", project=session.project, offset_us=-10_000)
    placed = session.apply(edit, session.revision)
    clip, = track_clips(placed.tracks[0])
    assert clip.sample_anchor.seconds == 0
    assert (clip.source_start, clip.source_end) == (80, 160)
    render = render_project(placed, tmp_path / "mix.wav", cache_dir=tmp_path / "cache",
                            sample_rate=8000, tail_seconds=0)
    with wave.open(str(render.path), "rb") as stream:
        assert stream.readframes(80) == struct.pack("<hh", 1000, 1000) * 80
    assert path.read_bytes() == original
    assert not session.undo(placed.revision).tracks
    with pytest.raises(ValueError, match="entire take"):
        recording_command(asset, 0, "too early", project=session.project, offset_us=-20_000)


def test_time_anchor_survives_tempo_changes_and_rounds_on_capture_clock(tmp_path):
    asset = inspect_audio(wav(tmp_path / "take.wav", [1] * 800, rate=8000))
    session = ProjectSession(new_project("Latency-adjusted recording"))
    command = recording_command(asset, 480, "Vocal", project=session.project, offset_us=-7293)
    placed = session.apply(command, session.revision)
    clip, = track_clips(placed.tracks[0])
    assert clip.start_seconds(placed.tempo_map) == Fraction(3942, 8000)
    edited = session.apply({"type": "set_tempo", "tick": 0, "bpm": 80}, placed.revision)
    clip, = track_clips(edited.tracks[0])
    assert clip.start_seconds(edited.tempo_map) == Fraction(3942, 8000)
    assert clip.display_tick(edited.tempo_map) != clip.display_tick(placed.tempo_map)


def decoded(payload):
    with wave.open(BytesIO(payload), "rb") as source:
        return source.getnframes(), source.readframes(source.getnframes())


def test_comparison_changes_only_the_take_alignment_and_refuses_changed_sources(tmp_path):
    session, _ = session_with_clip(wav(tmp_path / "reference.wav", [400] * 8000))
    project = session.project
    take_path = wav(tmp_path / "take.wav", [600] * 160, rate=16000)
    take = inspect_audio(take_path)
    reference = render_project(project, tmp_path / "reference-mix.wav", cache_dir=tmp_path / "cache",
                               sample_rate=8000, tail_seconds=0)
    command = recording_command(take, 480, "Take", project=project, offset_us=-10000)
    clip = AudioClip.from_dict(command["clip"])
    dry = decoded(audition_overdub(project, reference, take, clip, with_take=False))
    mixed = decoded(audition_overdub(project, reference, take, clip))
    assert dry[0] == mixed[0] == 8000
    stride, start, count = 4, 3920, 80
    a, b = start * stride, (start + count) * stride
    assert dry[1][:a] == mixed[1][:a] and dry[1][b:] == mixed[1][b:]
    assert dry[1][a:b] == struct.pack("<hh", 200, 200) * count
    assert mixed[1][a:b] == struct.pack("<hh", 500, 500) * count

    def cancelled():
        raise ProcessCancelled("stop preview")

    with pytest.raises(ProcessCancelled, match="stop preview"):
        audition_overdub(project, reference, take, clip, check=cancelled)
    later = session.apply({"type": "set_tempo", "tick": 0, "bpm": 126}, session.revision)
    with pytest.raises(ValueError, match="current full stereo mix"):
        audition_overdub(later, reference, take, clip)
    data = take_path.read_bytes()
    take_path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(ValueError, match="Audio source changed"):
        audition_overdub(project, reference, take, clip)


def test_backing_cue_maps_exact_score_samples_and_rejects_mutated_mix(tmp_path):
    source = wav(tmp_path / "reference.wav", [110] * 4000 + [-220] * 4000)
    session, _ = session_with_clip(source)
    project = session.project
    mix = render_project(project, tmp_path / "cue.wav", cache_dir=tmp_path / "cache",
                         tail_seconds=0, sample_rate=8000)
    cue = prepare_backing_cue(project, mix, 480, 1)
    assert (cue.start_frame, cue.rate, cue.frames, cue.seconds) == (4000, 8000, 4000, Fraction(1, 2))
    assert struct.unpack("=hh", cue.pcm[:4]) == (-220, -220)
    with pytest.raises(ValueError, match="inside the backing mix"):
        prepare_backing_cue(project, mix, 960, 1)
    with pytest.raises(ValueError, match="time limit"):
        prepare_backing_cue(project, mix, 0, 31)
    data = mix.path.read_bytes()
    mix.path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(ValueError, match="Audio source changed"):
        prepare_backing_cue(project, mix, 0, 1)
