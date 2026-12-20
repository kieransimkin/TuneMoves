"""Assigned instruments, cache recovery and real optional FluidSynth qualification."""

from array import array
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import threading
import wave

import mido
import pytest

from soundfont_factory import make_soundfont
from tunemoves.core import MidiEvent, Track, new_project
from tunemoves.instruments import (
    InstrumentAssetError, InstrumentError, MissingInstrumentError, SoundFontInstrument,
    inspect_soundfont, soundfont_instrument,
)
from tunemoves.platform.process import ProcessCancelled, ProcessResult, run_process
from tunemoves.render import RenderError, render_project
import tunemoves.render.project as service


@pytest.fixture
def assigned(tmp_path):
    bank = make_soundfont(tmp_path / "original bank with spaces.sf2")
    project = new_project("Assigned instruments")
    for program, name in enumerate(("Left", "Right")):
        track = Track(name)
        track.add_note(69, 0, 480, channel=0)
        track.instrument = soundfont_instrument(bank, program=program, channel=0)
        project.tracks.append(track)
    return project


@pytest.fixture
def worker(monkeypatch):
    state = {"calls": [], "fail": False, "version": "2.4.4"}

    def run(command, **options):
        if "--version" in command:
            return ProcessResult(0, f"FluidSynth runtime version {state['version']}\n"
                                 f"FluidSynth executable version {state['version']}\nSample type=double", 0.001)
        midi = mido.MidiFile(command[-1])
        messages = [message for track in midi.tracks for message in track]
        state["calls"].append(messages)
        assert Path(options["env"]["TMPDIR"]) == Path(options["cwd"])
        if state["fail"]:
            return ProcessResult(7, "fixture render failed", 0.001)
        assert sum(message.type == "program_change" for message in messages) == 1
        program = next(message.program for message in messages if message.type == "program_change")
        rate = int(command[command.index("-r") + 1])
        output = Path(command[command.index("-F") + 1])
        samples = array("h", [1000, 0] if program == 0 else [0, 2000])
        if sys.byteorder != "little":
            samples.byteswap()
        with wave.open(str(output), "wb") as target:
            target.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            target.writeframes(samples.tobytes() * (2 * rate))
        return ProcessResult(0, "fixture completed", 0.001)

    monkeypatch.setattr(service, "run_process", run)
    return state


def render(assigned, tmp_path, **options):
    return render_project(assigned, tmp_path / "master.wav", cache_dir=tmp_path / "cache",
                          executable=sys.executable, sample_rate=8000, tail_seconds=0.25, **options)


def samples(path):
    with wave.open(str(path), "rb") as reader:
        result = array("h", reader.readframes(reader.getnframes()))
    if sys.byteorder != "little":
        result.byteswap()
    return result


def test_soundfont_inspection_and_no_missing_preset_substitution(tmp_path):
    path = make_soundfont(tmp_path / "original.sf2")
    assert [preset.to_dict() for preset in inspect_soundfont(path)] == [
        {"name": "Sine Left", "bank": 0, "program": 0},
        {"name": "Sine Right", "bank": 0, "program": 1},
    ]
    with pytest.raises(InstrumentAssetError, match="no bank"):
        soundfont_instrument(path, bank=1)
    assignment = soundfont_instrument(path)
    path.write_bytes(path.read_bytes() + b"modified")
    with pytest.raises(InstrumentAssetError, match="content changed"):
        SoundFontInstrument.from_dict(assignment)
    path.unlink()
    with pytest.raises(MissingInstrumentError, match="missing"):
        SoundFontInstrument.from_dict(assignment)


def test_same_channel_tracks_get_separate_presets_and_controller_streams(assigned, tmp_path, worker):
    first = assigned.tracks[0]
    first.events[:0] = [MidiEvent(0, {"type": "program_change", "channel": 0, "program": 80}),
                       MidiEvent(0, {"type": "pitchwheel", "channel": 0, "pitch": 1024}),
                       MidiEvent(0, {"type": "control_change", "channel": 0, "control": 64, "value": 127})]
    original = deepcopy(assigned.to_dict())
    result = render(assigned, tmp_path)
    assert assigned.to_dict() == original
    assert len(worker["calls"]) == 2
    assert any(message.type == "pitchwheel" and message.pitch == 1024 for message in worker["calls"][0])
    assert not any(message.type == "pitchwheel" for message in worker["calls"][1])
    assert samples(result.path)[:4] == array("h", [1000, 2000, 1000, 2000])
    assert result.frames == 6000 and result.duration_seconds == 0.75
    receipt = json.loads(result.receipt_path.read_text())
    assert receipt["sha256"] == result.sha256 and receipt["project_revision"] == assigned.revision
    assert receipt["track_receipts"] == [item.to_dict() for item in result.track_receipts]


def test_implicit_channel_zero_is_routed_to_assigned_channel(assigned, tmp_path, worker):
    first = assigned.tracks[0]
    first.name = "音 🎵"
    first.instrument["channel"] = 3
    for event in first.events:
        event.message.pop("channel", None)
    first.events.insert(0, MidiEvent(0, {"type": "aftertouch", "value": 16}))
    render(assigned, tmp_path)
    assert all(message.channel == 3 for message in worker["calls"][0]
               if hasattr(message, "channel"))


def test_verified_cache_reuse_and_gain_changes_only_remix(assigned, tmp_path, worker):
    first = render(assigned, tmp_path)
    assigned.tracks[0].metadata["mixer"] = {"gain_db": -6.020599913279624}
    assigned.revision += 1
    second = render(assigned, tmp_path, overwrite=True)
    assert second.cache_hit and len(worker["calls"]) == 2
    assert samples(second.path)[:2] == array("h", [500, 2000])
    assert first.sha256 != second.sha256
    assert first.receipt_path.exists() and second.receipt_path.exists()


@pytest.mark.parametrize("damage", ["pcm", "receipt", "identity", "missing"])
def test_cache_damage_is_rebuilt_not_reused(assigned, tmp_path, worker, damage):
    first = render(assigned, tmp_path)
    cached = first.track_receipts[0]
    if damage == "pcm":
        data = bytearray(cached.path.read_bytes())
        data[-1] ^= 1
        cached.path.write_bytes(data)
    elif damage == "missing":
        cached.receipt_path.unlink()
    elif damage == "identity":
        data = json.loads(cached.receipt_path.read_text())
        data["identity"]["tail_seconds"] = 99
        cached.receipt_path.write_text(json.dumps(data))
    else:
        cached.receipt_path.write_text("interrupted receipt")
    second = render(assigned, tmp_path, overwrite=True)
    assert not second.cache_hit and len(worker["calls"]) == 3
    assert second.track_receipts[1].cache_hit
    assert second.sha256 == first.sha256


def test_changed_or_missing_bank_cannot_hide_behind_a_cache_hit(assigned, tmp_path, worker):
    first = render(assigned, tmp_path)
    bank = Path(assigned.tracks[0].instrument["path"])
    original = bank.read_bytes()
    bank.write_bytes(original + b"changed")
    with pytest.raises(InstrumentAssetError, match="changed"):
        render(assigned, tmp_path, overwrite=True)
    bank.unlink()
    with pytest.raises(MissingInstrumentError, match="missing"):
        render(assigned, tmp_path, overwrite=True)
    assert first.path.read_bytes() and len(worker["calls"]) == 2


def test_mute_solo_and_clipping_are_explicit(assigned, tmp_path, worker):
    assigned.tracks[0].metadata["mixer"] = {"solo": True, "gain_db": 12}
    assigned.tracks[1].instrument = None  # Inaudible/unselected tracks do not need assets.
    result = render(assigned, tmp_path, master_gain_db=24)
    assert len(worker["calls"]) == 1 and result.clipped_samples == result.frames
    assert samples(result.path)[:2] == array("h", [32767, 0])
    assigned.tracks[0].metadata["mixer"]["mute"] = True
    with pytest.raises(ValueError, match="No audible"):
        render(assigned, tmp_path, overwrite=True)


def test_audible_track_requires_assignment(assigned, tmp_path, worker):
    assigned.tracks[1].instrument = None
    with pytest.raises(MissingInstrumentError, match="Right"):
        render(assigned, tmp_path)
    assert not worker["calls"]


def test_unqualified_old_backend_is_rejected_before_synthesis(assigned, tmp_path, worker):
    worker["version"] = "2.3.1"
    with pytest.raises(RenderError, match="2.4.4 or newer"):
        render(assigned, tmp_path)
    assert not worker["calls"]


def test_multi_channel_and_global_sysex_are_explicit_errors(assigned, tmp_path, worker):
    assigned.tracks[0].add_note(60, 0, 480, channel=1)
    with pytest.raises(InstrumentError, match="split this track by MIDI channel"):
        render(assigned, tmp_path)
    assigned.tracks.pop(0)
    assigned.tracks.append(Track("Conductor", events=[MidiEvent(0, {"type": "sysex", "data": [126, 127, 9, 1]})]))
    with pytest.raises(InstrumentError, match="global instrument resets"):
        render(assigned, tmp_path)
    assert not worker["calls"]


def test_failure_and_cancel_preserve_previous_master(assigned, tmp_path, worker):
    destination = tmp_path / "master.wav"
    destination.write_bytes(b"previous master")
    worker["fail"] = True
    with pytest.raises(RenderError, match="fixture render failed"):
        render(assigned, tmp_path, overwrite=True)
    assert destination.read_bytes() == b"previous master"
    worker["fail"] = False
    worker["calls"].clear()
    with pytest.raises(ProcessCancelled):
        render(assigned, tmp_path, overwrite=True, cancelled=lambda: bool(worker["calls"]))
    assert destination.read_bytes() == b"previous master"
    assert not list(tmp_path.glob("master.wav.*.render.json"))
    assert not list(tmp_path.glob("tm-master-*"))


def test_receipt_is_removed_when_atomic_publication_fails(assigned, tmp_path, worker, monkeypatch):
    destination = tmp_path / "master.wav"
    destination.write_bytes(b"previous master")
    publish = service._publish

    def fail(staged, output, overwrite):
        if output == destination:
            raise PermissionError("destination held by another program")
        return publish(staged, output, overwrite)

    monkeypatch.setattr(service, "_publish", fail)
    with pytest.raises(PermissionError):
        render(assigned, tmp_path, overwrite=True)
    assert destination.read_bytes() == b"previous master"
    assert not list(tmp_path.glob("master.wav.*.render.json"))


def test_cancelled_supervisor_stops_real_worker_before_late_output(tmp_path):
    stop = threading.Event()
    target = tmp_path / "late output"
    timer = threading.Timer(0.15, stop.set)
    timer.start()
    try:
        with pytest.raises(ProcessCancelled):
            run_process([sys.executable, "-c", "import pathlib,sys,time; time.sleep(3); "
                         "pathlib.Path(sys.argv[1]).write_text('late')", str(target)],
                        cwd=tmp_path, timeout_seconds=10, cancelled=stop.is_set)
    finally:
        timer.cancel()
        timer.join()
    assert not target.exists()


@pytest.mark.skipif(not os.environ.get("TUNEMOVES_TEST_FLUIDSYNTH"),
                    reason="Set TUNEMOVES_TEST_FLUIDSYNTH for real FluidSynth qualification.")
@pytest.mark.parametrize("channel", [0, 9])
def test_native_fluidsynth_presets_controllers_stereo_and_cache(assigned, tmp_path, channel):
    executable = os.environ["TUNEMOVES_TEST_FLUIDSYNTH"]
    for track in assigned.tracks:
        track.instrument["channel"] = channel
    original = deepcopy(assigned.to_dict())
    first = render_project(assigned, tmp_path / "native.wav", cache_dir=tmp_path / "native cache",
                           executable=executable, sample_rate=24_000, tail_seconds=0.5)
    pcm = samples(first.path)
    assert first.frames == 24_000 and first.channels == 2 and not first.cache_hit
    assert max(abs(value) for value in pcm[0::2]) > 100
    assert max(abs(value) for value in pcm[1::2]) > 100
    assert assigned.to_dict() == original
    second = render_project(assigned, tmp_path / "native again.wav", cache_dir=tmp_path / "native cache",
                            executable=executable, sample_rate=24_000, tail_seconds=0.5)
    assert second.cache_hit and first.sha256 == second.sha256
    assigned.tracks[0].events.insert(0, MidiEvent(0, {"type": "control_change", "channel": 0,
                                                    "control": 7, "value": 0}))
    third = render_project(assigned, tmp_path / "native volume.wav", cache_dir=tmp_path / "native cache",
                           executable=executable, sample_rate=24_000, tail_seconds=0.5)
    pcm = samples(third.path)
    assert not third.track_receipts[0].cache_hit and third.track_receipts[1].cache_hit
    assert max(abs(value) for value in pcm[0::2]) <= 1
    assert max(abs(value) for value in pcm[1::2]) > 100


@pytest.mark.skipif(not os.environ.get("TUNEMOVES_TEST_FLUIDSYNTH"),
                    reason="Set TUNEMOVES_TEST_FLUIDSYNTH for real FluidSynth qualification.")
def test_native_fluidsynth_honors_sustain_after_note_off(assigned, tmp_path):
    executable = os.environ["TUNEMOVES_TEST_FLUIDSYNTH"]
    assigned.tracks = assigned.tracks[:1]
    track = assigned.tracks[0]
    track.events = []
    track.add_note(69, 0, 120)
    track.events.append(MidiEvent(960, {"type": "end_of_track"}, True))
    dry = render_project(assigned, tmp_path / "released.wav", cache_dir=tmp_path / "native cache",
                         executable=executable, sample_rate=24_000, tail_seconds=0.25)
    track.events.insert(0, MidiEvent(0, {"type": "control_change", "channel": 0,
                                       "control": 64, "value": 127}))
    track.events.insert(-1, MidiEvent(720, {"type": "control_change", "channel": 0,
                                         "control": 64, "value": 0}))
    sustained = render_project(assigned, tmp_path / "sustained.wav", cache_dir=tmp_path / "native cache",
                               executable=executable, sample_rate=24_000, tail_seconds=0.25)
    # This is a deterministic signal-level assertion, not inferred music analysis.
    start, end = round(0.6 * 24_000) * 2, round(0.7 * 24_000) * 2
    released_peak = max(abs(value) for value in samples(dry.path)[start:end])
    held_peak = max(abs(value) for value in samples(sustained.path)[start:end])
    assert held_peak > 100 and held_peak > released_peak * 5


def test_mixed_vst_and_soundfont_share_mixer_and_keep_soundfont_cache(assigned, tmp_path, worker, monkeypatch):
    from tunemoves.instruments.vst3 import VST3Instrument, plugin_digest
    import tunemoves.render.vst3 as vst

    plugin = tmp_path / 'synthetic.vst3'
    plugin.write_bytes(b'fixture; not a native plugin')
    assigned.tracks[1].instrument = VST3Instrument(plugin, plugin_digest(plugin), 'Fixture', b'state').to_dict()
    calls = []
    def render_vst(job, folder, scratch, **kwargs):
        calls.append(job)
        with wave.open(str(Path(folder) / 'track.wav'), 'wb') as output:
            output.setparams((2, 2, job['sample_rate'], job['frames'], 'NONE', 'not compressed'))
            output.writeframes(b'\x00\x00\xd0\x07' * job['frames'])
        return {'frames': job['frames'], 'host_version': 'fixture', 'clipped_samples': 0}
    monkeypatch.setattr(vst, 'worker_request', render_vst)
    result = render(assigned, tmp_path)
    assert result.backend == 'mixed'
    assert samples(result.path)[:2] == array('h', [1000, 2000])
    second = render(assigned, tmp_path, overwrite=True)
    assert second.track_receipts[0].cache_hit and not second.track_receipts[1].cache_hit
    assert len(worker['calls']) == 1 and len(calls) == 2


def test_audio_clips_and_assigned_instruments_share_master(assigned, tmp_path, worker):
    from tunemoves.core import ProjectSession
    from tunemoves.core.arrangement import import_command

    # The existing two synth tracks produce [1000, 2000] per sample.
    path = tmp_path / "clip.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(b"\xe8\x03" * 4000)
    track = Track("Audio")
    assigned.tracks.append(track)
    session = ProjectSession(assigned)
    session.apply(import_command(path, track.id), session.revision)
    mixed = render(session.project, tmp_path)
    assert mixed.backend == "mixed" and len(mixed.audio_clips) == 1
    assert samples(mixed.path)[:2] == array("h", [2000, 3000])
    assert samples(mixed.path)[8000:8002] == array("h", [1000, 2000])
    session.apply({"type": "set_mixer", "track_id": track.id, "gain_db": -6.020599913279624}, session.revision)
    quieter = render(session.project, tmp_path, overwrite=True)
    assert all(receipt.cache_hit for receipt in quieter.track_receipts)
    assert len(worker["calls"]) == 2
    assert samples(quieter.path)[:2] == array("h", [1500, 2500])
    session.apply({"type": "set_mixer", "track_id": track.id, "solo": True}, session.revision)
    solo = render(session.project, tmp_path, overwrite=True)
    assert solo.backend == "audio" and not solo.track_receipts
    assert samples(solo.path)[:2] == array("h", [500, 500])


def test_spatial_instrument_receipts_preserve_cached_stereo_and_positions(assigned, tmp_path, worker):
    """Mixed instrument output is spatialized before the normal stereo sum."""
    from test_spatial import chunks, pcm24
    assigned.tracks[0].metadata['spatial'] = {'keyframes': [{'azimuth': -45, 'elevation': 45, 'spread': 0}]}
    assigned.tracks[1].metadata['spatial'] = {'keyframes': [{'azimuth': 150, 'spread': 0}]}
    original = deepcopy(assigned.to_dict())
    result = render(assigned, tmp_path, spatial_format='7.1.4')
    assert result.channels == 12 and len(result.track_receipts) == 2
    frame = pcm24(chunks(result.path)[b'data'][:36])
    assert frame[8] == round(1000 * 256 / 2**0.5)
    assert frame[5] == round(2000 * 256 / 2**0.5)
    assert sum(v != 0 for v in frame) == 2
    assert assigned.to_dict() == original
    assigned.tracks[0].metadata['spatial'] = {'keyframes': [{'azimuth': -150, 'spread': 0}]}
    result = render(assigned, tmp_path, spatial_format='7.1.4', overwrite=True)
    assert result.cache_hit and len(worker['calls']) == 2
    assert pcm24(chunks(result.path)[b'data'][:36])[4] > 0
