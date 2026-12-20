"""Explicit local Stable Audio 3 Small profiles for music and sound effects."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import re

from tunemoves.core.timing import require_int

from .local_music import _run_take

BACKEND = "stable-audio-3"
MODELS = ("small-music", "small-sfx")


@dataclass(frozen=True)
class StableAudioRequest:
    prompt: str
    model: str = "small-sfx"
    seconds: int = 8
    steps: int = 8
    seed: int = 42
    device: str = "cuda"

    def validate(self):
        if not isinstance(self.prompt, str) or not 1 <= len(self.prompt.strip()) <= 4000:
            raise ValueError("Provide an audio prompt with 1–4000 characters.")
        if self.model not in MODELS:
            raise ValueError("Choose the Stable Audio 3 Small music or SFX checkpoint.")
        require_int(self.seconds, "duration in seconds", 1, 120)
        require_int(self.steps, "inference steps", 1, 32)
        require_int(self.seed, "seed", 0, 2**32 - 1)
        if self.device not in ("cuda", "cpu"):
            raise ValueError("Choose an explicit CUDA or CPU device.")


def _cached_snapshot(cache: Path, model: str) -> str:
    repo = cache / f"models--stabilityai--stable-audio-3-{model}"
    ref = repo / "refs" / "main"
    if not ref.is_file() or ref.stat().st_size > 128:
        raise FileNotFoundError(f"Provision the official Stable Audio 3 {model} model in the Hub cache.")
    revision = ref.read_text(encoding="ascii").strip()
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Stable Audio Hub cache has an invalid main revision.")
    snapshot = repo / "snapshots" / revision
    for name in ("model_config.json", "model.safetensors"):
        file = snapshot / name
        if not file.is_file() or not file.stat().st_size:
            raise FileNotFoundError(f"Stable Audio offline checkpoint is incomplete: {name}")
        if not file.resolve().is_relative_to(cache):
            raise ValueError("Stable Audio cached component resolves outside the selected Hub cache.")
    return revision


def generate_stable_audio(request: StableAudioRequest, output: Path, *,
                          python: Path, model_cache: Path, timeout=900, cancelled=None):
    request.validate()
    executable = Path(python).expanduser().absolute()
    if not executable.is_file():
        raise FileNotFoundError("Supply Python from an installed Stable Audio 3 environment.")
    cache = Path(model_cache).expanduser().resolve(strict=True)
    if not cache.is_dir():
        raise ValueError("Select a pre-populated Hugging Face Hub cache directory.")
    revision = _cached_snapshot(cache, request.model)
    return _run_take(
        output=Path(output).expanduser().absolute(), executable=executable, root=cache,
        request={**asdict(request), "checkpoint_revision": revision},
        backend=BACKEND, model=request.model, worker_name="stable_audio_worker.py",
        timeout=timeout, cancelled=cancelled,
        env_overrides={"HF_HUB_CACHE": str(cache)},
        env_remove=("TRANSFORMERS_CACHE", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"),
    )
