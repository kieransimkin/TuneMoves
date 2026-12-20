"""Supervise an explicitly installed local ACE-Step runtime."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path

from tunemoves.core.arrangement import inspect_audio
from tunemoves.core.timing import require_int
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.process import ProcessCancelled, run_process
from tunemoves.platform.temporary import TemporaryDirectory, create_directory

BACKEND = "ace-step-1.5"
MODEL = "acestep-v15-turbo"
REQUIRED_CHECKPOINTS = (MODEL, "Qwen3-Embedding-0.6B", "vae")


@dataclass(frozen=True)
class MusicRequest:
    caption: str
    lyrics: str = ""
    seconds: int = 15
    seed: int = 42
    bpm: int | None = None
    device: str = "cuda"
    offload: bool = True

    def validate(self):
        if not isinstance(self.caption, str) or not 1 <= len(self.caption.strip()) <= 4000:
            raise ValueError("Provide a music caption with 1–4000 characters.")
        if not isinstance(self.lyrics, str) or len(self.lyrics) > 12000:
            raise ValueError("Lyrics must contain at most 12000 characters.")
        require_int(self.seconds, "requested duration (seconds)", 10, 120)
        require_int(self.seed, "seed", 0, 2**32 - 1)
        if self.bpm is not None:
            require_int(self.bpm, "requested BPM", 30, 300)
        if self.device not in ("cuda", "cpu") or type(self.offload) is not bool:
            raise ValueError("Choose an explicit CUDA or CPU device and an offload setting.")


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
    for name in REQUIRED_CHECKPOINTS:
        checkpoint = root / "checkpoints" / name
        if not checkpoint.is_dir() or not any(
            p.is_file() and p.suffix in {".safetensors", ".pt", ".bin"} and p.stat().st_size
            for p in checkpoint.iterdir()
        ):
            raise FileNotFoundError(f"Missing local ACE-Step checkpoint: {checkpoint}")
    if cancelled is not None and cancelled():
        raise ProcessCancelled("Local generation cancelled before starting.")

    parent = create_directory(output.parent)
    owner = TemporaryDirectory(dir=parent, prefix="tm-ace-")
    with owner as directory:
        scratch = Path(directory)
        request_path = write_json_atomic(scratch / "request.json", asdict(request))
        audio = scratch / "take.wav"
        info = scratch / "worker.json"
        environment = owner.environment()
        environment.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                           HF_HUB_DISABLE_TELEMETRY="1")
        worker = Path(__file__).with_name("ace_step_worker.py")
        result = run_process(
            [executable, "-I", worker, root, request_path, audio, info],
            cwd=scratch, env=environment, timeout_seconds=timeout, cancelled=cancelled,
        )
        if result.returncode:
            raise RuntimeError(f"Local ACE-Step worker failed ({result.returncode}).\n{result.output_tail}")
        if not audio.is_file() or audio.is_symlink() or not info.is_file() or info.is_symlink():
            raise ValueError("ACE-Step did not produce an ordinary take WAV and receipt.")
        if info.stat().st_size > 8192:
            raise ValueError("Invalid ACE-Step worker receipt.")
        worker_info = json.loads(info.read_text(encoding="utf-8"))
        if not isinstance(worker_info, dict) or worker_info.get("model") != MODEL:
            raise ValueError("ACE-Step worker did not report the selected model.")
        asset = inspect_audio(audio)
        if cancelled is not None and cancelled():
            raise ProcessCancelled("Local generation cancelled before publication.")
        receipt = {
            "schema_version": 1,
            "backend": BACKEND,
            "model": MODEL,
            "request": asdict(request),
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
