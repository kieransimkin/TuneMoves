"""Real synthetic PCM sources; no third-party recording or native device needed."""
from array import array
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from uuid import uuid4
import wave

import pytest
from jsonschema import Draft202012Validator

from tunemoves.cli import main
from tunemoves.core import ProjectSession, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import AudioClip, audio_assets, import_command, track_clips
from tunemoves.integrations.timeline import project_snapshot
from tunemoves.midi import export_midi
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project


def wav(path, values, *, rate=8000, channels=1):
    samples = array("h", values)
    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(path), "wb") as out:
        out.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(samples.tobytes())
    return path


def read(path):
    with wave.open(str(path), "rb") as reader:
        data = array("h", reader.readframes(reader.getnframes()))
    if sys.byteorder != "little":
        data.byteswap()
    return list(zip(data[::2], data[1::2], strict=True))


def session_with_clip(path, start_tick=0):
    p = new_project("Arrangement")
    p.tracks.append(Track("Audio"))
    session = ProjectSession(p)
    track_id = p.tracks[0].id
    session.apply(import_command(path, track_id, start_tick), session.revision)
    return session, track_id


def update(session, track_id, changes, index=0):
    clip = track_clips(session.project.tracks[0])[index]
    return session.apply({"type": "update_audio_clip", "track_id": track_id,
                          "clip_id": clip.id, "changes": changes}, session.revision)


def render(project, tmp_path, **kw):
    return render_project(project, tmp_path / "master.wav", cache_dir=tmp_path / "cache",
                          sample_rate=8000, tail_seconds=0, **kw)


def test_trim_offset_fade_and_receipt(tmp_path):
    source = wav(tmp_path / "source with spaces.wav", [500, 1000, 2000, 3000, 4000, 5000, 6000])
    original = source.read_bytes()
    session, track = session_with_clip(source, 480)
    p = update(session, track, {"source_start": 1, "source_end": 6, "fade_in": 2, "fade_out": 2})
    result = render(p, tmp_path)
    assert result.backend == "audio" and result.frames == 4005 and not result.cache_hit
    samples = read(result.path)
    assert samples[:4000] == [(0, 0)] * 4000
    assert samples[4000:] == [(0, 0), (2000, 2000), (3000, 3000), (4000, 4000), (0, 0)]
    receipt = json.loads(result.receipt_path.read_text())
    assert receipt["audio_clips"][0]["start_sample"] == 4000
    assert receipt["audio_clips"][0]["end_sample"] == 4005
    assert source.read_bytes() == original
    assert p.duration_seconds == 4005 / 8000


def test_overlapping_linear_crossfade_and_stereo_gain(tmp_path):
    # Tick 1 maps to 8 samples at 120 BPM / PPQ 480. 16-frame clips overlap 8.
    source = wav(tmp_path / "one.wav", [12000, -6000] * 16, channels=2)
    session, track = session_with_clip(source)
    update(session, track, {"fade_out": 8})
    asset = next(iter(audio_assets(session.project).values()))
    clip = AudioClip(str(uuid4()), asset.id, 1, 0, 16, fade_in=8)
    session.apply({"type": "add_audio_clip", "track_id": track, "clip": clip.to_dict()}, session.revision)
    result = render(session.project, tmp_path)
    assert result.frames == 24
    assert read(result.path) == [(12000, -6000)] * 24
    assert result.clipped_samples == 0


def test_resample_block_boundaries_and_tempo_changes(tmp_path):
    source = wav(tmp_path / "source.wav", [0, 1000, 2000, 3000] * 6000, rate=16000)
    session, track = session_with_clip(source, 960)
    session.apply({"type": "set_tempo", "tick": 480, "bpm": 60}, session.revision)
    result = render(session.project, tmp_path)
    # Beat one .5 s, beat two 1 s, 1.5 s start and 1.5 s of source.
    assert result.frames == 24000
    data = read(result.path)
    assert data[:12000] == [(0, 0)] * 12000
    assert data[12000:] == [(0, 0), (2000, 2000)] * 6000
    assert track_clips(session.project.tracks[0])[0].start_tick == 960
    assert track == session.project.tracks[0].id


def test_fractional_resampling(tmp_path):
    source = wav(tmp_path / "source.wav", [0, 1000, 2000], rate=8000)
    session, _ = session_with_clip(source)
    result = render_project(session.project, tmp_path / "out.wav", cache_dir=tmp_path / "cache",
                            sample_rate=16000, tail_seconds=0)
    assert read(result.path) == [(x, x) for x in [0, 500, 1000, 1500, 2000, 2000]]


def test_undo_revision_validation_and_save_without_source(tmp_path):
    source = wav(tmp_path / "source.wav", [100] * 100)
    session, track = session_with_clip(source)
    before = session.project.to_dict()
    for changes in ({"source_end": 101}, {"fade_in": 100, "fade_out": 1}, {"start_tick": -1},
                    {"gain_db": True}, {"asset_id": str(uuid4())}):
        with pytest.raises(ValueError):
            update(session, track, changes)
        assert session.project.to_dict() == before
    update(session, track, {"start_tick": 480})
    session.undo(session.revision)
    assert track_clips(session.project.tracks[0])[0].start_tick == 0
    session.redo(session.revision)
    assert track_clips(session.project.tracks[0])[0].start_tick == 480
    with pytest.raises(ValueError):
        session.apply({"type": "add_note", "track_id": track, "start_tick": 0, "end_tick": 480, "pitch": 60}, session.revision)
    source.unlink()
    saved = save_project(session.project, tmp_path / "project.json")
    reopened = load_project(saved)
    assert reopened.to_dict() == session.project.to_dict()
    with pytest.raises(ValueError, match="Missing audio source"):
        render(reopened, tmp_path)


def test_source_changes_and_cancellation_preserve_existing_master(tmp_path):
    source = wav(tmp_path / "source.wav", [1000] * 18000)
    session, _ = session_with_clip(source)
    original = render(session.project, tmp_path).path.read_bytes()
    raw = source.read_bytes()
    source.write_bytes(raw + b"changed")
    with pytest.raises(ValueError, match="source changed"):
        render(session.project, tmp_path, overwrite=True)
    source.write_bytes(raw)
    calls = 0
    def cancelled():
        nonlocal calls
        calls += 1
        return calls > 5
    with pytest.raises(ProcessCancelled):
        render(session.project, tmp_path, overwrite=True, cancelled=cancelled)
    assert (tmp_path / "master.wav").read_bytes() == original
    assert not list(tmp_path.glob("tm-master-*"))
    for action in (lambda: save_project(session.project, source, overwrite=True),
                   lambda: export_midi(session.project, source, overwrite=True),
                   lambda: render_project(session.project, source, overwrite=True)):
        with pytest.raises(ValueError, match="input audio source"):
            action()
    assert source.read_bytes() == raw


def test_cli_import_edit_relink_and_render(tmp_path, capsys):
    source = wav(tmp_path / "source.wav", [1000] * 32, rate=48000)
    project = tmp_path / "empty.json"
    assert main(["new", str(project)]) == 0
    out = tmp_path / "arrangement.json"
    assert main(["import-audio", str(project), str(source), "-o", str(out)]) == 0
    p = load_project(out)
    asset = next(iter(audio_assets(p).values()))
    copy = tmp_path / "relocated.wav"
    shutil.copyfile(source, copy)
    source.unlink()
    assert main(["relink-audio", str(out), asset.id, str(copy), "-o", str(out), "--force"]) == 0
    p = load_project(out)
    clip = track_clips(p.tracks[0])[0]
    command = {"type": "update_audio_clip", "track_id": p.tracks[0].id, "clip_id": clip.id,
               "changes": {"source_end": 12}}
    edits = tmp_path / "edits.json"
    edits.write_text(json.dumps(command))
    assert main(["edit", str(out), "--commands", str(edits), "-o", str(out), "--force"]) == 0
    assert main(["render", str(out), str(tmp_path / "out.wav"), "--tail", "0", "--cache-dir", str(tmp_path / "cache")]) == 0
    assert read(tmp_path / "out.wav") == [(1000, 1000)] * 12
    assert main(["show", str(out)]) == 0
    assert '"audio_clips"' in capsys.readouterr().out


def test_snapshot_excludes_source_path_and_commands_schema(tmp_path):
    source = wav(tmp_path / "source.wav", [1000] * 32)
    session, track = session_with_clip(source)
    command = import_command(source, track)
    schema = json.loads((Path(__file__).parents[1] / "schemas/command.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(command)
    snapshot = project_snapshot(session.project)
    assert snapshot["lanes"][0]["audio_clips"][0]["end"] == 32 / 8000
    assert str(source) not in json.dumps(snapshot)
    saved = deepcopy(session.project.to_dict())
    saved["tracks"][0]["metadata"]["audio_clips"].append(saved["tracks"][0]["metadata"]["audio_clips"][0])
    from tunemoves.core import Project
    with pytest.raises(ValueError, match="Duplicate clip"):
        Project.from_dict(saved)


def test_overlap_clips_at_master_only_and_tracks_muted(tmp_path):
    source = wav(tmp_path / "source.wav", [30000] * 32)
    session, track = session_with_clip(source)
    asset = next(iter(audio_assets(session.project).values()))
    clip = AudioClip(str(uuid4()), asset.id, 0, 0, 32)
    session.apply({"type": "add_audio_clip", "track_id": track, "clip": clip.to_dict()}, session.revision)
    result = render(session.project, tmp_path)
    assert result.clipped_samples == 64
    assert read(result.path) == [(32767, 32767)] * 32
    result = render(session.project, tmp_path, overwrite=True, master_gain_db=-6.020599913279624)
    assert result.clipped_samples == 0
    assert read(result.path) == [(30000, 30000)] * 32
    session.apply({"type": "set_mixer", "track_id": track, "mute": True}, session.revision)
    with pytest.raises(ValueError, match="No audible"):
        render(session.project, tmp_path, overwrite=True)


def test_truncated_audio_file_refused_at_import(tmp_path):
    source = wav(tmp_path / "source.wav", [1000] * 128)
    source.write_bytes(source.read_bytes()[:-20])
    with pytest.raises(ValueError, match="truncated"):
        session_with_clip(source)
