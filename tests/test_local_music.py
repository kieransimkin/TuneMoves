"""Test the real supervised process and take import with a deterministic worker fixture."""
import json
from pathlib import Path
import sys

import pytest

from tunemoves.cli import main
from tunemoves.core import load_project, new_project, save_project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.integrations import local_music
from tunemoves.integrations.local_music import MusicRequest, generate_local_music
from tunemoves.platform.process import ProcessCancelled, ProcessTimeout

WORKER = '''
import json
import os
from pathlib import Path
import sys
import time
import wave
_, request, audio, receipt = map(Path, sys.argv[1:])
spec = json.loads(request.read_text(encoding="utf-8"))
assert os.environ["HF_HUB_OFFLINE"] == os.environ["TRANSFORMERS_OFFLINE"] == "1"
assert request.parent == Path.cwd() == Path(os.environ["TEMP"])
if spec["caption"] == "stall":
    time.sleep(10)
if spec["caption"] == "OOM":
    raise RuntimeError("CUDA out of memory")
if spec["caption"] == "bad wav":
    audio.write_bytes(b"not a wave")
else:
    with wave.open(str(audio), "wb") as out:
        out.setparams((1, 2, 48000, 0, "NONE", ""))
        out.writeframes(b"\\x01\\x00" * 200)
receipt.write_text(json.dumps({"model": "acestep-v15-turbo", "effective_seed": spec["seed"]}),
                   encoding="utf-8")
'''


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("TUNEMOVES_JOB_DB", str(tmp_path / "jobs.sqlite3"))
    root = tmp_path / "ACE installation"
    for name in local_music.REQUIRED_CHECKPOINTS:
        d = root / "checkpoints" / name
        d.mkdir(parents=True)
        (d / "fixture.safetensors").write_bytes(b"test-only")
    script = tmp_path / "fixture_worker.py"
    script.write_text(WORKER, encoding="utf-8")
    run = local_music.run_process

    def run_fixture(command, **kwargs):
        assert Path(command[2]).name == "ace_step_worker.py"
        return run([*command[:2], script, *command[3:]], **kwargs)

    monkeypatch.setattr(local_music, "run_process", run_fixture)
    return {"ace_root": root, "python": Path(sys.executable)}


def test_cli_generate_then_import_without_changing_source(runtime, tmp_path, capsys):
    project = save_project(new_project("Original"), tmp_path / "original.tunemoves.json")
    before = project.read_bytes()
    output = tmp_path / "My take"
    lyrics = tmp_path / "words.txt"
    lyrics.write_text("Écoute", encoding="utf-8")
    assert main(["generate-local", str(output), "--python", str(runtime["python"]),
                 "--ace-root", str(runtime["ace_root"]), "--caption", "Rhodes",
                 "--lyrics-file", str(lyrics), "--seed", "7", "--bpm", "132"]) == 0
    payload = json.loads(capsys.readouterr().out)
    saved = json.loads((output / "take.json").read_text(encoding="utf-8"))
    assert saved["request"]["lyrics"] == "Écoute"
    assert saved["worker"]["effective_seed"] == 7
    assert saved["audio"]["frames"] == 200
    assert main(["generation-history", "--no-recover"]) == 0
    job, = json.loads(capsys.readouterr().out)
    assert job["id"] == saved["job_id"] and job["state"] == "complete"
    mixed = tmp_path / "mix.tunemoves.json"
    assert main(["import-audio", str(project), payload["path"], "--start-tick", "480",
                 "--output", str(mixed)]) == 0
    result = load_project(mixed)
    clip = track_clips(result.tracks[0])[0]
    assert audio_assets(result)[clip.asset_id].sha256 == saved["audio"]["sha256"]
    assert track_clips(result.tracks[0])[0].start_tick == 480
    assert project.read_bytes() == before
    with pytest.raises(FileExistsError):
        generate_local_music(MusicRequest("Again"), output, **runtime)
    assert (output / "take.json").is_file()
    assert not list(tmp_path.glob("tm-ace-*"))


@pytest.mark.parametrize("caption,error", [("OOM", RuntimeError), ("bad wav", ValueError),
                                        ("stall", ProcessTimeout)])
def test_model_failure_invalid_audio_and_timeout_publish_nothing(runtime, tmp_path, caption, error):
    target = tmp_path / "unpublished"
    with pytest.raises(error):
        generate_local_music(MusicRequest(caption), target, timeout=.5 if caption == "stall" else 10,
                             **runtime)
    assert not target.exists() and not list(tmp_path.glob("tm-ace-*"))
    from tunemoves.integrations.generation_history import default_history
    failed, = default_history().recent()
    assert failed["state"] == "failed" and "CUDA" not in failed["detail"]


def test_cancelled_and_missing_weights_are_safe(runtime, tmp_path):
    target = tmp_path / "unpublished"
    with pytest.raises(ProcessCancelled):
        generate_local_music(MusicRequest("Cancel"), target, cancelled=lambda: True, **runtime)
    (runtime["ace_root"] / "checkpoints" / "vae" / "fixture.safetensors").unlink()
    with pytest.raises(FileNotFoundError, match="Missing local ACE-Step checkpoint"):
        generate_local_music(MusicRequest("No downloads"), target, **runtime)
    assert not target.exists()


def test_worker_calls_ace_step_with_seed_and_writes_pcm16(monkeypatch, tmp_path):
    from types import ModuleType, SimpleNamespace
    from tunemoves.integrations import ace_step_worker

    calls = {}
    tensor = SimpleNamespace(ndim=2, shape=(1, 480))
    for name in ("detach", "to", "clamp", "transpose", "contiguous", "numpy"):
        setattr(tensor, name, lambda *_a, **_kw: tensor)

    class Handler:
        device = "cuda:0"

        def initialize_service(self, **settings):
            calls["initialize"] = settings
            failure = self._ensure_models_present(
                checkpoint_path=tmp_path / "checkpoints", config_path=settings["config_path"],
                vae_variant=settings["vae_checkpoint"],
            )
            return failure or ("ready", True)

    def generate(handler, lm, params, config, **kwargs):
        calls.update(lm=lm, params=params, config=config)
        return SimpleNamespace(success=True, audios=[
            {"tensor": tensor, "sample_rate": 48000, "params": {"seed": 19}}
        ])

    def write(path, data, rate, **kwargs):
        assert data is tensor and rate == 48000 and kwargs["subtype"] == "PCM_16"
        Path(path).write_bytes(b"fixture")

    specs = {
        "acestep.handler": {"AceStepHandler": Handler},
        "acestep.inference": {"GenerationConfig": SimpleNamespace,
                              "GenerationParams": SimpleNamespace, "generate_music": generate},
        "soundfile": {"write": write},
        "torch": {"cuda": SimpleNamespace(is_available=lambda: True), "float32": object(),
                  "isfinite": lambda _: SimpleNamespace(all=lambda: SimpleNamespace(item=lambda: True)),
                  "any": lambda _: SimpleNamespace(item=lambda: True)},
    }
    for name, values in specs.items():
        module = ModuleType(name)
        vars(module).update(values)
        monkeypatch.setitem(sys.modules, name, module)

    for name in local_music.REQUIRED_CHECKPOINTS:
        folder = tmp_path / "checkpoints" / name
        folder.mkdir(parents=True)
        (folder / "fixture.safetensors").write_bytes(b"test-only")
    spec, output, receipt = (tmp_path / name for name in ("request.json", "take.wav", "worker.json"))
    spec.write_text(json.dumps(MusicRequest("Rhodes", bpm=132, seed=19, offload_dit=True).__dict__), encoding="utf-8")
    assert ace_step_worker.main([str(tmp_path), str(spec), str(output), str(receipt)]) == 0
    assert calls["config"].seeds == [19] and not calls["config"].use_random_seed
    assert calls["params"].bpm == 132 and calls["params"].instrumental
    assert calls["params"].inference_steps == 8 and not calls["params"].thinking and calls["lm"] is None
    assert calls["initialize"]["device"] == "cuda"
    assert calls["initialize"]["offload_dit_to_cpu"] is True
    (tmp_path / "checkpoints" / "vae" / "fixture.safetensors").unlink()
    with pytest.raises(RuntimeError, match="Missing local ACE-Step component"):
        ace_step_worker.main([str(tmp_path), str(spec), str(output), str(receipt)])
    assert json.loads(receipt.read_text(encoding="utf-8"))["effective_seed"] == 19


def test_preflight_reports_missing_without_creating_output(tmp_path, capsys):
    target = tmp_path / "new" / "take1"
    status = main(["probe-local", str(target), "--ace-root", str(tmp_path / "model"),
                   "--python", str(tmp_path / "missing-python")])
    assert status == 2
    report = json.loads(capsys.readouterr().out)
    assert len(report["issues"]) == 4 and report["runtime"] is None
    assert report["output_free_bytes"] > 0 and not target.parent.exists()
    assert report["preflight_passed"] is False and report["model_loaded"] is False


def test_preflight_parses_bounded_cuda_report(runtime, tmp_path, monkeypatch):
    from tunemoves.platform.process import ProcessResult

    def probe(command, **kwargs):
        assert command[-2:] == ["--probe", "cuda"]
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        result = {"cuda_available": True, "cuda_free_bytes": 6 * 1024**3}
        return ProcessResult(0, "library log\nTUNEMOVES_PROBE " + json.dumps(result), 1)

    monkeypatch.setattr(local_music, "run_process", probe)
    report = local_music.probe_local_music(output=tmp_path / "new", **runtime)
    assert report["preflight_passed"] and not report["model_loaded"]
    assert not (tmp_path / "new").exists()
