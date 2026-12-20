"""Verify a TuneMoves take receipt and build a non-destructive import command."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from .arrangement import AudioAsset, AudioClip, inspect_audio
from .timing import require_int

ORIGIN = "generated_take"
MAX_RECEIPT_BYTES = 128 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}")


def _identifier(value, label):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"Invalid generated take {label}.")
    return value


def _digest(value):
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError("Generated take requires a SHA-256 digest.")
    return value


def normalize_origin(data):
    """Allowlist compact provenance; never copy prompts, lyrics, URLs or receipts."""
    fields = {"backend", "model", "receipt_sha256", "audio_sha256",
              "effective_seed", "runtime_version"}
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError("Invalid generated take origin fields.")
    result = {
        "backend": _identifier(data["backend"], "backend"),
        "model": _identifier(data["model"], "model"),
        "receipt_sha256": _digest(data["receipt_sha256"]),
        "audio_sha256": _digest(data["audio_sha256"]),
        "effective_seed": data["effective_seed"],
        "runtime_version": data["runtime_version"],
    }
    if result["effective_seed"] is not None:
        require_int(result["effective_seed"], "reported seed", 0, 2**53 - 1)
    if result["runtime_version"] is not None:
        _identifier(result["runtime_version"], "runtime version")
    return result


def _unique_fields(pairs):
    data = {}
    for name, value in pairs:
        if name in data:
            raise ValueError(f"Duplicate take receipt key: {name}")
        data[name] = value
    return data


@dataclass(frozen=True)
class VerifiedTake:
    asset: AudioAsset
    origin: dict
    label: str
    job_id: str | None = None

    def import_command(self, start_tick: int = 0, *, name: str | None = None) -> dict:
        tick = require_int(start_tick, "take start tick", 0, 2**53 - 1)
        label = self.label if name is None else name.strip()
        if not 1 <= len(label) <= 512 or any(ord(ch) < 32 for ch in label):
            raise ValueError("Use a nonempty single-line take name of up to 512 characters.")
        clip = AudioClip(str(uuid4()), self.asset.id, tick, 0, self.asset.frames, label=label)
        clip.validate(self.asset)
        return {"type": "import_generated_take", "name": label, "track_id": str(uuid4()),
                "asset": self.asset.to_dict(), "clip": clip.to_dict(),
                "origin": normalize_origin(self.origin)}


def inspect_take(location: str | Path) -> VerifiedTake:
    location = Path(location).expanduser()
    receipt = location / "take.json" if location.is_dir() else location
    if receipt.name != "take.json" or receipt.is_symlink() or not receipt.is_file():
        raise ValueError("Choose a generated take directory or its ordinary take.json receipt.")
    with receipt.open("rb") as stream:
        raw = stream.read(MAX_RECEIPT_BYTES + 1)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Generated take receipt exceeds 128 KiB.")
    try:
        data = json.loads(raw, object_pairs_hook=_unique_fields)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid generated take receipt.") from exc
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported generated take receipt schema.")
    audio = data.get("audio")
    if not isinstance(audio, dict) or audio.get("file") != "take.wav":
        raise ValueError("A generated take must reference its sibling take.wav.")
    source = receipt.parent / "take.wav"
    if source.is_symlink() or not source.is_file():
        raise ValueError("Generated take WAV is missing or is a symbolic link.")
    asset = inspect_audio(source, expected_encoding="pcm16")
    expected = (_digest(audio.get("sha256")), require_int(audio.get("sample_rate"), "sample rate", 8000),
                require_int(audio.get("channels"), "channels", 1, 2),
                require_int(audio.get("frames"), "frames", 1))
    if (asset.sha256, asset.sample_rate, asset.channels, asset.frames) != expected:
        raise ValueError("Generated take WAV does not match its receipt.")
    worker = data.get("worker")
    if not isinstance(worker, dict):
        raise ValueError("Generated take receipt has no worker information.")
    origin = normalize_origin({
        "backend": data.get("backend"),
        "model": data.get("model"),
        "receipt_sha256": sha256(raw).hexdigest(),
        "audio_sha256": asset.sha256,
        "effective_seed": worker.get("effective_seed"),
        "runtime_version": worker.get("runtime_version"),
    })
    label = receipt.parent.resolve().name.strip()[:512]
    job_id = data.get("job_id")
    if job_id is not None and (not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id)):
        raise ValueError("Invalid local generation job ID.")
    return VerifiedTake(asset, origin, label or "Generated take", job_id)
