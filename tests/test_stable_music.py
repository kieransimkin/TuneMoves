"""Exercise both Stable Audio Small profiles without a Hub request or model install."""
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from test_arrangement import wav
from tunemoves.cli import main
from tunemoves.core.takes import inspect_take
from tunemoves.integrations import local_music, stable_audio_worker
from tunemoves.integrations.stable_music import StableAudioRequest, generate_stable_audio
from tunemoves.platform.process import ProcessResult

SHA = "a" * 40


@pytest.fixture
def hub_cache(tmp_path):
    cache = tmp_path / "hub"
    for model in ("small-sfx", "small-music"):
        repo = cache / f"models--stabilityai--stable-audio-3-{model}"
        ref = repo / "refs" / "main"
        ref.parent.mkdir(parents=True)
        ref.write_text(SHA, encoding="ascii")
        snapshot = repo / "snapshots" / SHA
        snapshot.mkdir(parents=True)
        for name in ("model_config.json", "model.safetensors"):
            (snapshot / name).write_bytes(b"test-only")
    return cache


@pytest.mark.parametrize("model", ["small-music", "small-sfx"])
def test_cli_stable_take_uses_existing_cache_and_importable_receipt(
    model, hub_cache, tmp_path, monkeypatch, capsys,
):
    def worker(args, **kwargs):
        assert Path(args[2]).name == "stable_audio_worker.py"
        env = kwargs["env"]
        assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
        assert env["HF_HUB_CACHE"] == str(hub_cache)
        assert "HF_TOKEN" not in env
        request = json.loads(Path(args[4]).read_text(encoding="utf-8"))
        assert request["model"] == model and request["checkpoint_revision"] == SHA
        wav(Path(args[5]), [1000, -1000] * 480, rate=48000, channels=2)
        Path(args[6]).write_text(json.dumps({"model": model, "effective_seed": 19}), encoding="utf-8")
        return ProcessResult(0, "", 1.2)

    monkeypatch.setattr(local_music, "run_process", worker)
    monkeypatch.setenv("HF_TOKEN", "fixture-only-not-a-credential")
    monkeypatch.setenv("TUNEMOVES_JOB_DB", str(tmp_path / "jobs.sqlite3"))
    target = tmp_path / "test output"
    assert main(["generate-stable", str(target), "--python", sys.executable,
                 "--model-cache", str(hub_cache), "--model", model, "--prompt", "door",
                 "--seconds", "4", "--seed", "19"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["backend"] == "stable-audio-3" and result["model"] == model
    assert inspect_take(target).origin["effective_seed"] == 19
    assert main(["generation-history", "--no-recover"]) == 0
    job, = json.loads(capsys.readouterr().out)
    assert job["id"] == result["job_id"] and job["state"] == "complete"
    assert not list(tmp_path.glob("tm-sa3-*"))
    with pytest.raises(FileExistsError):
        generate_stable_audio(StableAudioRequest("floor"), target, python=Path(sys.executable),
                              model_cache=hub_cache)


def test_missing_cache_weight_never_launches_model(hub_cache, tmp_path, monkeypatch):
    monkeypatch.setattr(local_music, "run_process", lambda *_a, **_kw: pytest.fail("worker launched"))
    snapshot = hub_cache / "models--stabilityai--stable-audio-3-small-sfx" / "snapshots" / SHA
    (snapshot / "model.safetensors").unlink()
    target = tmp_path / "missing"
    with pytest.raises(FileNotFoundError, match="checkpoint is incomplete"):
        generate_stable_audio(StableAudioRequest("door"), target, python=Path(sys.executable),
                              model_cache=hub_cache)
    assert not target.exists()


def test_worker_dispatches_official_small_model_and_receipt(hub_cache, tmp_path, monkeypatch):
    calls = {}
    samples = SimpleNamespace()
    for name in ("detach", "to", "clamp", "transpose", "contiguous", "numpy"):
        setattr(samples, name, lambda *_a, **_kw: samples)

    class AudioBatch:
        ndim = 3
        shape = (1, 2, 480)
        def __getitem__(self, index):
            assert index == 0
            return samples

    class StableAudioModel:
        device = "cuda"
        model = SimpleNamespace(sample_rate=48000)
        @classmethod
        def from_pretrained(cls, name, **settings):
            calls["profile"] = (name, settings)
            return cls()
        def generate(self, **request):
            calls["generate"] = request
            return AudioBatch()

    def write(path, data, rate, **kwargs):
        assert data is samples and rate == 48000 and kwargs["subtype"] == "PCM_16"
        Path(path).write_bytes(b"fixture")

    def find(repo, file, **kwargs):
        return str(hub_cache / ("models--" + repo.replace("/", "--")) / "snapshots" / SHA / file)

    for name, members in {
        "stable_audio_3": {"StableAudioModel": StableAudioModel},
        "huggingface_hub": {"try_to_load_from_cache": find},
        "soundfile": {"write": write},
        "torch": {"cuda": SimpleNamespace(is_available=lambda: True), "float32": object(),
                  "isfinite": lambda _: SimpleNamespace(all=lambda: SimpleNamespace(item=lambda: True)),
                  "any": lambda _: SimpleNamespace(item=lambda: True)},
    }.items():
        module = ModuleType(name)
        vars(module).update(members)
        monkeypatch.setitem(sys.modules, name, module)
    request, audio, receipt = (tmp_path / name for name in ("request.json", "take.wav", "worker.json"))
    request.write_text(json.dumps({
        "prompt": "door creak", "model": "small-sfx", "seconds": 4, "steps": 8,
        "seed": 19, "device": "cuda", "checkpoint_revision": SHA,
    }), encoding="utf-8")
    assert stable_audio_worker.main([str(hub_cache), str(request), str(audio), str(receipt)]) == 0
    assert calls["profile"] == ("small-sfx", {"device": "cuda", "model_half": True})
    assert calls["generate"]["seed"] == 19 and calls["generate"]["chunked_decode"]
    assert json.loads(receipt.read_text())["checkpoint_revision"] == SHA
