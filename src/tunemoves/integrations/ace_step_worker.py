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
    class LocalOnlyHandler(AceStepHandler):
        def _ensure_models_present(self, *, checkpoint_path, config_path,
                                   prefer_source=None, vae_variant=None):
            # Upstream's default guard also requires the 1.7B planner and
            # downloads it even for a job with no planner. Verify the actual
            # three local assets here, without calling a downloader at all.
            if config_path != MODEL or vae_variant not in (None, "official"):
                return "TuneMoves requires the local Turbo model and official VAE.", False
            for name in (MODEL, "Qwen3-Embedding-0.6B", "vae"):
                folder = Path(checkpoint_path) / name
                if not folder.is_dir() or not any(
                    path.is_file() and path.suffix in {".safetensors", ".pt", ".bin"}
                    and path.stat().st_size for path in folder.iterdir()
                ):
                    return f"Missing local ACE-Step component: {folder}", False
            return None

    handler = LocalOnlyHandler()
    message, ok = handler.initialize_service(
        project_root=str(root), config_path=MODEL, device=spec["device"],
        offload_to_cpu=spec["offload"] and spec["device"] == "cuda",
        use_flash_attention=False, offload_dit_to_cpu=spec["offload_dit"],
        vae_checkpoint="official",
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
        "offload_dit_to_cpu": spec["offload_dit"],
    }, allow_nan=False), encoding="utf-8")
    return 0


def probe(device):
    info = {"python": sys.version.split()[0], "cuda_available": False}
    try:
        import torch
        import soundfile
        from acestep.handler import AceStepHandler
        from acestep.inference import generate_music

        info.update(torch=str(torch.__version__), soundfile=soundfile.__version__,
                    ace_api=bool(callable(AceStepHandler) and callable(generate_music)))
        if device == "cuda" and torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            info.update(cuda_available=True, gpu=torch.cuda.get_device_name(),
                        cuda_free_bytes=free, cuda_total_bytes=total)
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
    print("TUNEMOVES_PROBE " + json.dumps(info))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        raise SystemExit(probe(sys.argv[2]))
    raise SystemExit(main(sys.argv[1:]))
