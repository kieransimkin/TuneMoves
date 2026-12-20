"""Official Stable Audio 3 inference, inside the dedicated model environment."""
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sys


def main(argv):
    cache, request, output, receipt = map(Path, argv)
    spec = json.loads(request.read_text(encoding="utf-8"))
    model_name = spec["model"]
    if model_name not in ("small-music", "small-sfx"):
        raise ValueError("This worker only supports Stable Audio 3 Small.")
    from huggingface_hub import try_to_load_from_cache
    import soundfile
    import torch
    from stable_audio_3 import StableAudioModel

    repo = f"stabilityai/stable-audio-3-{model_name}"
    revision = spec["checkpoint_revision"]
    for name in ("model_config.json", "model.safetensors"):
        found = try_to_load_from_cache(repo, name, cache_dir=str(cache))
        if not isinstance(found, str) or Path(found).absolute().parent.name != revision:
            raise RuntimeError("Stable Audio's cached revision changed before generation.")
    device = spec["device"]
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable in the Stable Audio environment.")
    model = StableAudioModel.from_pretrained(model_name, device=device, model_half=(device == "cuda"))
    if str(model.device).split(":")[0] != device:
        raise RuntimeError(f"Stable Audio selected {model.device}, not {device}.")
    take = model.generate(
        prompt=spec["prompt"], duration=spec["seconds"], steps=spec["steps"], batch_size=1,
        seed=spec["seed"], truncate_output_to_duration=True, chunked_decode=True,
    )
    if take.ndim != 3 or take.shape[0] != 1 or take.shape[1] not in (1, 2) or not take.shape[2]:
        raise ValueError("Stable Audio returned invalid audio dimensions.")
    samples = take[0].detach().to(device="cpu", dtype=torch.float32)
    if not torch.isfinite(samples).all().item() or not torch.any(samples).item():
        raise ValueError("Stable Audio returned non-finite or silent audio.")
    soundfile.write(str(output), samples.clamp(-1, 1).transpose(0, 1).contiguous().numpy(),
                    int(model.model.sample_rate), format="WAV", subtype="PCM_16")
    try:
        runtime = version("stable-audio-3")
    except PackageNotFoundError:
        runtime = None
    receipt.write_text(json.dumps({
        "model": model_name, "runtime_version": runtime, "device": device,
        "effective_seed": spec["seed"], "checkpoint_revision": revision,
        "inference_steps": spec["steps"], "chunked_decode": True,
    }, allow_nan=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
