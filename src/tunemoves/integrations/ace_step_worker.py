"""Run only inside the separately installed ACE-Step 1.5 Python environment."""
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sys

MODEL = "acestep-v15-turbo"


def main(argv):
    root, request, output, receipt = map(Path, argv)
    spec = json.loads(request.read_text(encoding="utf-8"))

    import soundfile
    import torch
    from acestep.handler import AceStepHandler
    from acestep.inference import GenerationConfig, GenerationParams, generate_music

    if spec["device"] == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is not available in the ACE-Step environment.")
    handler = AceStepHandler()
    message, ok = handler.initialize_service(
        project_root=str(root), config_path=MODEL, device=spec["device"],
        offload_to_cpu=spec["offload"] and spec["device"] == "cuda",
        use_flash_attention=False,
    )
    if not ok:
        raise RuntimeError(f"ACE-Step initialization failed: {message}")
    selected_device = str(handler.device).split(":")[0]
    if selected_device != spec["device"]:
        raise RuntimeError(f"ACE-Step selected {selected_device}, not {spec['device']}.")
    params = GenerationParams(
        task_type="text2music", caption=spec["caption"],
        lyrics=spec["lyrics"] or "[Instrumental]", instrumental=not spec["lyrics"].strip(),
        duration=spec["seconds"], bpm=spec["bpm"], inference_steps=8, thinking=False,
        use_cot_metas=False, use_cot_caption=False, use_cot_language=False,
    )
    config = GenerationConfig(batch_size=1, use_random_seed=False, seeds=[spec["seed"]],
                              audio_format="wav")
    result = generate_music(handler, None, params, config, save_dir=str(output.parent))
    if not result.success or len(result.audios) != 1:
        raise RuntimeError(f"ACE-Step generation failed: {result.error or result.status_message}")
    take = result.audios[0]
    samples = take["tensor"].detach().to(device="cpu", dtype=torch.float32)
    if samples.ndim != 2 or samples.shape[0] not in (1, 2) or samples.shape[1] == 0:
        raise ValueError("ACE-Step returned invalid audio dimensions.")
    if not torch.isfinite(samples).all().item() or not torch.any(samples).item():
        raise ValueError("ACE-Step returned non-finite or silent audio.")
    rate = int(take["sample_rate"])
    soundfile.write(str(output), samples.clamp(-1, 1).transpose(0, 1).contiguous().numpy(),
                    rate, format="WAV", subtype="PCM_16")
    installed = None
    for name in ("ace-step", "acestep", "ace-step-1.5"):
        try:
            installed = version(name)
            break
        except PackageNotFoundError:
            pass
    reported_seed = take.get("params", {}).get("seed")
    receipt.write_text(json.dumps({
        "model": MODEL, "runtime_version": installed, "device": selected_device,
        "effective_seed": reported_seed if type(reported_seed) is int else None,
        "planner": "disabled", "inference_steps": 8,
    }, allow_nan=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
