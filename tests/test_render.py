"""Real child-process tests with synthetic audio; native FluidSynth remains unqualified."""

import os
from pathlib import Path
import sys
import time
import wave

import mido
import pytest

from tunemoves.core import MidiEvent, create_demo_project
from tunemoves.platform.process import ProcessTimeout, run_process
from tunemoves.render import FluidSynthRenderer, RenderError, RenderRequest
import tunemoves.render.fluidsynth as adapter


@pytest.fixture
def fake_native(tmp_path, monkeypatch):
    """Substitute the native binary only; execute the real supervisor and file path."""
    script = tmp_path / "fixture worker.py"
    script.write_text('''import os, pathlib, sys, wave
args = sys.argv[1:]
assert "-ni" in args and args[args.index("-T") + 1] == "wav"
assert args[args.index("-O") + 1] == "s16"
assert pathlib.Path(args[-1]).read_bytes().startswith(b"MThd")
assert pathlib.Path(os.environ["TMPDIR"]) == pathlib.Path.cwd()
output = pathlib.Path(args[args.index("-F") + 1])
mode = pathlib.Path(args[-2]).read_text()
if mode == "fail":
    output.write_bytes(b"incomplete")
    print("instrument failed", flush=True)
    sys.exit(7)
if mode == "invalid":
    output.write_bytes(b"not a wav")
    sys.exit(0)
rate = int(args[args.index("-r") + 1])
with wave.open(str(output), "wb") as target:
    target.setnchannels(2)
    target.setsampwidth(2)
    target.setframerate(rate)
    target.writeframes(b"\\x00\\x00\\x01\\x00" * 512)
print("fixture completed")
''', encoding="utf-8")
    seen = []
    def invoke(command, **kwargs):
        seen.append(command)
        midi = mido.MidiFile(command[-1])
        assert any(msg.type == "control_change" for track in midi.tracks for msg in track)
        assert sum(msg.type == "set_tempo" for track in midi.tracks for msg in track) == 2
        return run_process([sys.executable, str(script), *command[1:]], **kwargs)
    monkeypatch.setattr(adapter, "run_process", invoke)
    return seen


def _request(tmp_path, mode="ok", *, overwrite=False):
    project = create_demo_project()
    project.tracks[0].events.insert(0, MidiEvent(0, {
        "type": "control_change", "channel": 0, "control": 64, "value": 127,
    }))
    bank = tmp_path / "bank with spaces.sf2"
    bank.write_text(mode, encoding="utf-8")
    return RenderRequest(project, tmp_path / "master with spaces.wav", bank, overwrite=overwrite)


def test_renderer_uses_complete_midi_and_publishes_validated_pcm(tmp_path, fake_native):
    request = _request(tmp_path)
    result = FluidSynthRenderer(sys.executable).render(request)
    assert result.path == request.destination
    assert (result.frames, result.channels, result.sample_rate, result.backend) == (512, 2, 48000, "fluidsynth")
    assert Path(fake_native[0][-2]) == request.soundfont
    with wave.open(str(result.path), "rb") as audio:
        assert audio.getnframes() == 512
    assert not list(tmp_path.glob("tm-render-*"))


@pytest.mark.parametrize("mode", ["fail", "invalid"])
def test_failure_preserves_existing_audio_and_cleans_worker_files(tmp_path, fake_native, mode):
    request = _request(tmp_path, mode, overwrite=True)
    request.destination.write_bytes(b"existing audio")
    with pytest.raises(RenderError):
        FluidSynthRenderer(sys.executable).render(request)
    assert request.destination.read_bytes() == b"existing audio"
    assert not list(tmp_path.glob("tm-render-*"))


def test_no_overwrite_and_missing_executable_fail_before_process(tmp_path):
    request = _request(tmp_path)
    request.destination.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        FluidSynthRenderer(sys.executable).render(request)
    request.destination.unlink()
    with pytest.raises(FileNotFoundError, match="FluidSynth"):
        FluidSynthRenderer(tmp_path / "missing-fluidsynth").render(request)


def test_supervisor_drains_large_output_into_bounded_tail(tmp_path):
    result = run_process(
        [sys.executable, "-c", "import sys; sys.stdout.write('x'*1000000+'DONE')"],
        cwd=tmp_path, timeout_seconds=10, tail_bytes=1024,
    )
    assert result.returncode == 0
    assert len(result.output_tail) == 1024 and result.output_tail.endswith("DONE")


def test_timeout_stops_child_before_it_can_publish_a_late_file(tmp_path):
    target = tmp_path / "should not exist"
    started = time.monotonic()
    with pytest.raises(ProcessTimeout) as error:
        run_process(
            [sys.executable, "-c", "import pathlib,sys,time; print('started',flush=True); "
             "time.sleep(2); pathlib.Path(sys.argv[1]).write_text('late')", str(target)],
            cwd=tmp_path, timeout_seconds=0.15,
        )
    assert "started" in error.value.output_tail
    assert time.monotonic() - started < 8
    assert not target.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group cleanup")
def test_timeout_stops_owned_descendants_which_hold_output_open(tmp_path):
    pidfile = tmp_path / "descendant.pid"
    child = "import time; time.sleep(20)"
    code = (
        "import pathlib,subprocess,sys,time; "
        "p=subprocess.Popen([sys.executable,'-c',sys.argv[2]]); "
        "pathlib.Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(20)"
    )
    started = time.monotonic()
    with pytest.raises(ProcessTimeout):
        run_process([sys.executable, "-c", code, str(pidfile), child],
                    cwd=tmp_path, timeout_seconds=0.2)
    assert time.monotonic() - started < 4
    assert pidfile.exists()
