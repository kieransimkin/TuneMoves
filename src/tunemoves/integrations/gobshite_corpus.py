"""Read a selected Gobshite research clip without authorizing model training."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import io
import json
from pathlib import Path
from typing import Callable
import wave

from .gobshite_annotations import annotation_view, digest, integer, pin

# Historical wire names are deliberately stable despite the product rename.
SCHEMA = "gobshite.sonicmoves-research-corpus.v1"
PURPOSE = "non-commercial-speech-synthesis-research"
MAX_MANIFEST = 128 * 1024**2
MAX_WAV = 32 * 1024**2
CHECKS = {
    "whole_clip", "speaker_attribution", "transcript", "audio_quality",
    "context", "privacy", "synthesis_rights", "split_independence",
}


@dataclass(frozen=True)
class ResearchClip:
    """An in-memory research input; not a training authorization or live lease."""

    clip_id: str
    manifest_sha256: str
    sample_rate: int
    channels: int
    frames: int
    pcm: bytes = field(repr=False)
    entry_json: bytes = field(repr=False)
    staged_annotations_json: bytes | None = field(repr=False)
    training_authorized: bool = False


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid Gobshite research corpus export")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        _require(key not in out)
        out[key] = value
    return out


def _invalid_constant(value):
    raise ValueError("Non-finite JSON value")


def _read(path: Path, limit: int) -> bytes:
    _require(not path.is_symlink() and not path.is_junction() and path.is_file())
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(0 < len(raw) <= limit)
    return raw


def _root(directory):
    root = Path(directory)
    _require(root.is_absolute() and root.is_dir()
             and not root.is_symlink() and not root.is_junction())
    return root


def _manifest(root, manifest_sha256):
    _require(pin(manifest_sha256))
    raw = _read(root / "manifest.json", MAX_MANIFEST)
    _require(_sha(raw) == manifest_sha256)
    doc = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_invalid_constant)
    _require(isinstance(doc, dict))
    _require(doc.get("schema") == SCHEMA and doc.get("purpose") == PURPOSE
             and doc.get("commercial_use") is False
             and doc.get("public_redistribution") is False
             and doc.get("training_authorized") is False
             and doc.get("requires_live_rights_revalidation") is True
             and pin(doc.get("qualification_sha256")))
    entries = doc.get("entries")
    _require(isinstance(entries, list) and 1 <= len(entries) <= 500)
    seen = set()
    for entry in entries:
        _require(isinstance(entry, dict) and pin(entry.get("id"))
                 and entry["id"] not in seen)
        seen.add(entry["id"])
    return raw, doc, entries


def _entry(entry, doc):
    clip_id = entry['id']
    record, review, audio = entry["record"], entry["review"], entry["audio"]
    _require(digest(record) == clip_id and digest(review) == entry["review_sha256"]
             and record.get("schema") == "gobshite.synthesis-corpus.v1"
             and record["qualification_sha256"] == doc["qualification_sha256"]
             and review["decision"] == "approved" and isinstance(review["transcript"], str)
             and isinstance(review["checks"], dict) and set(review["checks"]) == CHECKS
             and all(value is True for value in review["checks"].values())
             and review["corrected_text_has_verified_alignment"] is False
             and entry["split"] == "train-candidate")
    source, candidate = record["source"], record["candidate"]
    rate, channels, frames = audio["sample_rate"], audio["channels"], audio["frames"]
    _require(integer(rate, 8000, 192000) and integer(channels, 1, 2)
             and integer(frames, 1, 60 * rate)
             and integer(source["start"], 0) and integer(source["end"], source["start"] + 1)
             and integer(candidate["start"], source["start"], source["end"] - 1)
             and integer(candidate["end"], candidate["start"] + 1, source["end"])
             and integer(source["rate"], rate, rate)
             and integer(source["channels"], channels, channels)
             and frames == candidate["end"] - candidate["start"]
             and integer(audio["sample_width"], 2, 2)
             and audio["path"] == clip_id + ".wav"
             and pin(audio["wav_sha256"]) and pin(audio["pcm_sha256"])
             and audio["pcm_sha256"] == record["pcm_sha256"])
    # Validate private metadata before touching the selected audio.
    view = annotation_view(entry)
    return rate, channels, frames, view


def _live_check(root, manifest_sha256, count, revalidate):
    _require(callable(revalidate))
    receipt = revalidate(root, expected_manifest_sha256=manifest_sha256)
    _require(isinstance(receipt, dict)
             and receipt.get("manifest_sha256") == manifest_sha256
             and integer(receipt.get("clips"), count, count)
             and receipt.get("training_authorized") is False)


def _read_clip(root, manifest_sha256, entry, doc):
    """Internal pinned snapshot read; caller owns surrounding live checks."""
    rate, channels, frames, view = _entry(entry, doc)
    audio = entry["audio"]
    wav = _read(root / audio["path"], MAX_WAV)
    _require(_sha(wav) == audio["wav_sha256"])
    with wave.open(io.BytesIO(wav), "rb") as stream:
        _require((stream.getframerate(), stream.getnchannels(), stream.getnframes(),
                  stream.getsampwidth(), stream.getcomptype()) ==
                 (rate, channels, frames, 2, "NONE"))
        pcm = stream.readframes(frames)
    _require(len(pcm) == frames * channels * 2 and _sha(pcm) == audio["pcm_sha256"])
    return ResearchClip(entry["id"], manifest_sha256, rate, channels, frames, pcm,
                        _json(entry), None if view is None else _json(view))


def load_research_clip(
    directory: str | Path, *, manifest_sha256: str, clip_id: str,
    revalidate: Callable[..., dict], progress: Callable[[str], None] | None = None,
) -> ResearchClip:
    """Load one exact native clip, calling the trusted live Gobshite registry.

    Bind revalidate to Corpus.revalidate on the original research registry with
    the qualification report/pin (and reuse audit, when required) supplied.
    A callback is a trusted application dependency, never manifest-provided.
    The result is a snapshot, not continuing consent or permission to train.
    """
    _require(pin(manifest_sha256) and pin(clip_id) and callable(revalidate))
    root = _root(directory)
    report = progress if progress is not None else lambda _: None
    report("Reading pinned research manifest")
    raw, doc, entries = _manifest(root, manifest_sha256)
    entry = next((e for e in entries if e["id"] == clip_id), None)
    _require(entry is not None)
    _entry(entry, doc)
    report("Revalidating live corpus rights, qualification and manifest")
    _live_check(root, manifest_sha256, len(entries), revalidate)
    report("Reading selected native WAV and verifying PCM")
    clip = _read_clip(root, manifest_sha256, entry, doc)
    _require(_read(root / "manifest.json", MAX_MANIFEST) == raw)
    report("Research clip verified; training not authorized")
    return clip
