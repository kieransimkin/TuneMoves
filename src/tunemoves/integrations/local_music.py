"""Supervise an explicitly installed local ACE-Step runtime."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
import shutil
from pathlib import Path

from tunemoves.core.arrangement import inspect_audio
from tunemoves.core.timing import require_int
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.process import ProcessCancelled, run_process
from tunemoves.platform.temporary import TemporaryDirectory, create_directory

BACKEND = "ace-step-1.5"
MODEL = "acestep-v15-turbo"
REQUIRED_CHECKPOINTS = (MODEL, "Qwen3-Embedding-0.6B", "vae")


def _missing_checkpoints(root: Path) -> list[Path]:
    missing = []
    for name in REQUIRED_CHECKPOINTS:
        folder = root / "checkpoints" / name
        if not folder.is_dir() or not any(
            item.is_file() and item.suffix in {".safetensors", ".pt", ".bin"} and item.stat().st_size
            for item in folder.iterdir()
        ):
            missing.append(folder)
    return missing


def probe_local_music(*, python: Path, ace_root: Path, output: Path, device: str = "cuda") -> dict:
    """Check an existing environment without loading weights or creating a take."""
    if device not in ("cuda", "cpu"):
        raise ValueError("Choose an explicit CUDA or CPU device.")
    executable = Path(python).expanduser().absolute()
    root = Path(ace_root).expanduser().absolute()
    target = Path(output).expanduser().absolute()
    parent = next(p for p in target.parents if p.is_dir())
    model_volume = next(p for p in (root, *root.parents) if p.is_dir())
    missing = _missing_checkpoints(root)
    issues = [f"Missing checkpoint: {path}" for path in missing]
    if target.exists() or target.is_symlink():
        issues.append("Take directory already exists.")
    runtime = None
    if not executable.is_file():
        issues.append("ACE-Step environment Python was not found.")
    else:
        environment = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                           HF_HUB_DISABLE_TELEMETRY="1")
        worker = Path(__file__).with_name("ace_step_worker.py")
        result = run_process([executable, "-I", "-B", worker, "--probe", device],
                             cwd=parent, env=environment, timeout_seconds=45)
        try:
            line = next(line for line in reversed(result.output_tail.splitlines())
                        if line.startswith("TUNEMOVES_PROBE "))
            runtime = json.loads(line.removeprefix("TUNEMOVES_PROBE "))
            if result.returncode or not isinstance(runtime, dict):
                raise ValueError
        except (StopIteration, ValueError):
            issues.append("The ACE-Step runtime probe did not return a valid report.")
        else:
            if runtime.get("error"):
                issues.append(runtime["error"])
            if device == "cuda" and not runtime.get("cuda_available") and not runtime.get("error"):
                issues.append("CUDA is not available in the selected Python environment.")
    return {"backend": BACKEND, "model": MODEL, "device": device,
            "checkpoint_root": str(root), "runtime": runtime, "issues": issues,
            "output_free_bytes": shutil.disk_usage(parent).free,
            "checkpoint_free_bytes": shutil.disk_usage(model_volume).free,
            "preflight_passed": not issues, "model_loaded": False}


@dataclass(frozen=True)
class MusicRequest:
    caption: str
    lyrics: str = ""
    seconds: int = 15
    seed: int = 42
    bpm: int | None = None
    device: str = "cuda"
    offload: bool = True
    offload_dit: bool = False

    def validate(self):
        if not isinstance(self.caption, str) or not 1 <= len(self.caption.strip()) <= 4000:
            raise ValueError("Provide a music caption with 1–4000 characters.")
        if not isinstance(self.lyrics, str) or len(self.lyrics) > 12000:
            raise ValueError("Lyrics must contain at most 12000 characters.")
        require_int(self.seconds, "requested duration (seconds)", 10, 120)
        require_int(self.seed, "seed", 0, 2**32 - 1)
        if self.bpm is not None:
            require_int(self.bpm, "requested BPM", 30, 300)
        if (self.device not in ("cuda", "cpu") or type(self.offload) is not bool
                or type(self.offload_dit) is not bool):
            raise ValueError("Choose an explicit CUDA or CPU device and an offload setting.")
        if self.offload_dit and (not self.offload or self.device != "cuda"):
            raise ValueError("DiT offload requires CUDA with CPU offloading enabled.")


def generate_local_music(
    request: MusicRequest, output: Path, *, python: Path, ace_root: Path,
    timeout: float = 900, cancelled=None,
) -> dict:
    """Return a verified new take; never writes to an existing project or take."""
    request.validate()
    executable = Path(python).expanduser().absolute()
    root = Path(ace_root).expanduser().resolve(strict=True)
    if not executable.is_file():
        raise FileNotFoundError("Supply the Python executable from the installed ACE-Step environment.")
    # Keep the venv interpreter spelling: POSIX venv python is often a symlink.
    output = Path(output).expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Choose a new take directory: {output}")
    missing = _missing_checkpoints(root)
    if missing:
        raise FileNotFoundError("Missing local ACE-Step checkpoint: " + ", ".join(map(str, missing)))
    return _run_take(
        output=output, executable=executable, root=root, request=asdict(request), backend=BACKEND,
        model=MODEL, worker_name="ace_step_worker.py", timeout=timeout, cancelled=cancelled,
        env_overrides={"ACESTEP_CHECKPOINTS_DIR": str(root / "checkpoints")},
        env_remove=("ACESTEP_VAE_CHECKPOINT",),
    )


def _run_take(*, output, executable, root, request, backend, model, worker_name,
              timeout, cancelled, env_overrides=None, env_remove=()):
    """Shared isolated renderer and no-overwrite receipt publication boundary."""
    from .generation_history import default_history

    if cancelled is not None and cancelled():
        raise ProcessCancelled("Local generation cancelled before starting.")
    with default_history().record(output, backend=backend, model=model) as job_id:
        return _render_take(output=output, executable=executable, root=root, request=request,
                            backend=backend, model=model, worker_name=worker_name, timeout=timeout,
                            cancelled=cancelled, env_overrides=env_overrides, env_remove=env_remove,
                            job_id=job_id)


def _render_take(*, output, executable, root, request, backend, model, worker_name,
                 timeout, cancelled, env_overrides, env_remove, job_id):
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Choose a new take directory: {output}")
    if cancelled is not None and cancelled():
        raise ProcessCancelled("Local generation cancelled before starting.")

    parent = create_directory(output.parent)
    owner = TemporaryDirectory(dir=parent, prefix="tm-ace-" if backend == BACKEND else "tm-sa3-")
    with owner as directory:
        scratch = Path(directory)
        request_path = write_json_atomic(scratch / "request.json", request)
        audio = scratch / "take.wav"
        info = scratch / "worker.json"
        environment = owner.environment()
        environment.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                           HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
        for variable in env_remove:
            environment.pop(variable, None)
        environment.update(env_overrides or {})
        worker = Path(__file__).with_name(worker_name)
        result = run_process(
            [executable, "-I", worker, root, request_path, audio, info],
            cwd=scratch, env=environment, timeout_seconds=timeout, cancelled=cancelled,
        )
        if result.returncode:
            raise RuntimeError(f"Local {backend} worker failed ({result.returncode}).\n{result.output_tail}")
        if not audio.is_file() or audio.is_symlink() or not info.is_file() or info.is_symlink():
            raise ValueError(f"{backend} did not produce an ordinary take WAV and receipt.")
        if info.stat().st_size > 8192:
            raise ValueError(f"Invalid {backend} worker receipt.")
        worker_info = json.loads(info.read_text(encoding="utf-8"))
        if not isinstance(worker_info, dict) or worker_info.get("model") != model:
            raise ValueError(f"{backend} worker did not report the selected model.")
        asset = inspect_audio(audio, expected_encoding="pcm16")
        if cancelled is not None and cancelled():
            raise ProcessCancelled("Local generation cancelled before publication.")
        receipt = {
            "schema_version": 1,
            "job_id": job_id,
            "backend": backend,
            "model": model,
            "request": request,
            "worker": worker_info,
            "audio": {"file": "take.wav", "sha256": asset.sha256, "sample_rate": asset.sample_rate,
                      "channels": asset.channels, "frames": asset.frames},
            "elapsed_seconds": result.elapsed_seconds,
        }
        staged_receipt = write_json_atomic(scratch / "take.json", receipt)
        output.mkdir()  # exclusive reservation; an existing directory is never overwritten
        published = []
        try:
            for staged in (audio, staged_receipt):  # receipt is the commit marker
                target = output / staged.name
                with staged.open("rb+") as file:
                    os.fsync(file.fileno())
                os.rename(staged, target)
                published.append(target)
        except BaseException:
            for target in reversed(published):
                target.unlink(missing_ok=True)
            output.rmdir()
            raise
    return {**receipt, "path": str(output / "take.wav"), "receipt_path": str(output / "take.json")}
