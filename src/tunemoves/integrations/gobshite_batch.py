"""Prepare a bounded private batch from one exact, live-checked split plan."""
from contextlib import nullcontext
from dataclasses import dataclass, field
import json

from .gobshite_annotations import digest, integer, pin
from .gobshite_corpus import MAX_MANIFEST, _json, _live_check, _manifest, _read, _read_clip, _require, _root, _sha
from .gobshite_dataset import SPLITS, plan_research_dataset
from .gobshite_cache import _grant_expiry, _open_cache, _pcm_key, _private_directory
from .gobshite_preparation import MAX_FILTER_PRODUCTS, MAX_OUTPUT_FRAMES, _prepare_clip, frame_at
from ..render.resample import kernel_bank

SCHEMA = "tunemoves.research-prepared-batch.v1"
MAX_CLIPS = 16
MAX_BATCH_BYTES = 64 * 1024**2
MAX_BATCH_FILTER_PRODUCTS = 200_000_000


@dataclass(frozen=True)
class PreparedBatch:
    """All examples belong to one split; private bytes are never in repr."""

    split: str
    manifest_sha256: str
    manifest_json: bytes = field(repr=False)
    examples: tuple = field(repr=False)
    training_authorized: bool = False


def _preflight(rows, rate, channels):
    pcm_bytes = products = 0
    for row in rows:
        frames = frame_at(row["frames"], row["sample_rate"], rate)
        _require(1 <= frames <= MAX_OUTPUT_FRAMES and channels <= row["channels"])
        pcm_bytes += frames * channels * 2
        if rate != row["sample_rate"]:
            bank = kernel_bank(row["sample_rate"], rate)
            cost = frames * channels * bank.taps
            _require(cost <= MAX_FILTER_PRODUCTS)
            products += cost
    _require(pcm_bytes <= MAX_BATCH_BYTES and products <= MAX_BATCH_FILTER_PRODUCTS)
    return pcm_bytes


def prepare_research_batch(directory, *, plan, plan_sha256, split, clip_ids,
                           revalidate, sample_rate, channels=1, progress=None,
                           cache_directory=None, retention_seconds=None):
    """Recompute the pinned plan once, verify native clips, and return atomically.

    A batch is bounded and contains only one split. The trusted original
    registry is checked at the beginning and again after all work. The result
    is not a rights lease or permission to train. An explicitly configured
    private cache can retain PCM and canonical manifests after final validation.
    """
    _require(isinstance(plan, dict) and pin(plan_sha256) and digest(plan) == plan_sha256
             and split in SPLITS and isinstance(clip_ids, (list, tuple))
             and 1 <= len(clip_ids) <= MAX_CLIPS and all(pin(k) for k in clip_ids)
             and len(set(clip_ids)) == len(clip_ids)
             and integer(sample_rate, 8000, 48000) and integer(channels, 1, 2)
             and callable(revalidate))
    _require((cache_directory is None) == (retention_seconds is None))
    keys = sorted(clip_ids)
    report = progress if progress is not None else lambda _: None
    root = _root(directory)
    report("Checking exact dataset plan for batch")
    expected = plan_research_dataset(root, manifest_sha256=plan["manifest_sha256"],
                                     seed=plan["seed"], revalidate=revalidate, progress=report)
    _require(digest(expected) == plan_sha256 and expected["split_state"] == "planned")
    by_key = {r["clip_id"]: r for r in expected["entries"]}
    _require(all(k in by_key and by_key[k]["split"] == split for k in keys))
    rows = [by_key[k] for k in keys]
    reserved_pcm = _preflight(rows, sample_rate, channels)
    raw, doc, entries = _manifest(root, expected["manifest_sha256"])
    source = {e["id"]: e for e in entries}
    if cache_directory is not None:
        cache_directory = _private_directory(cache_directory)
        _require(not cache_directory.is_relative_to(root.resolve())
                 and not root.resolve().is_relative_to(cache_directory))
        report("Opening private preprocessing cache")
    context = nullcontext() if cache_directory is None else _open_cache(cache_directory, retention_seconds)
    with context as cache:
        expiries = {} if cache is None else {r["clip_id"]: _grant_expiry(source[r["clip_id"]]) for r in rows}
        examples, references, pending = [], [], []
        retained = 0
        output_frames = 0
        for number, row in enumerate(rows, 1):
            report(f"Preparing example {number}/{len(rows)}")
            clip = _read_clip(root, expected["manifest_sha256"], source[row["clip_id"]], doc)
            key = None if cache is None else _pcm_key(clip, sample_rate, channels)
            cached = None if cache is None else cache.get(key, clip.manifest_sha256,
                frame_at(clip.frames, clip.sample_rate, sample_rate)*channels*2)
            example = _prepare_clip(clip, row, plan_sha256, sample_rate, channels, report,
                                    cached_pcm=cached)
            if cache is not None and cached is None:
                pending.append((key, example.pcm, expiries[row["clip_id"]]))
            retained += (len(example.pcm) + len(example.receipt_json)
                         + len(example.final_transcript.encode("utf-8"))
                         + len(example.native_annotations_json or b"")
                         + len(example.derived_annotations_json or b""))
            _require(retained <= MAX_BATCH_BYTES)
            output_frames += example.frames
            receipt = json.loads(example.receipt_json)
            references.append(dict(clip_id=row["clip_id"], component_sha256=row["component_sha256"],
                                   receipt_sha256=_sha(example.receipt_json),
                                   pcm_sha256=receipt["output"]["pcm_sha256"], frames=example.frames,
                                   annotation_state=receipt["annotation_state"]))
            examples.append(example)
            del clip
            report(f"Prepared {number}/{len(rows)} examples; {output_frames} output frames")
        _require(sum(len(e.pcm) for e in examples) == reserved_pcm)
        manifest = _json(dict(schema=SCHEMA, source_manifest_sha256=expected["manifest_sha256"],
                              qualification_sha256=expected["qualification_sha256"], plan_sha256=plan_sha256,
                              split=split, sample_rate=sample_rate, channels=channels, sample_width=2,
                              clips=len(examples), frames=output_frames, entries=references,
                              live_revalidation_required=True, training_authorized=False,
                              commercial_use=False, public_redistribution=False))
        _require(retained + len(manifest) <= MAX_BATCH_BYTES)
        # Do not expose examples or manifest until the final full live check succeeds.
        report("Revalidating complete corpus after batch preparation")
        _live_check(root, expected["manifest_sha256"], len(entries), revalidate)
        _require(_read(root / "manifest.json", MAX_MANIFEST) == raw)
        if cache is not None:
            report("Committing private derivative cache")
            for key, pcm, expiry in pending:
                cache.put("pcm", key, expected["manifest_sha256"], pcm, grant_expiry=expiry)
            cache.put("manifest", _sha(manifest), expected["manifest_sha256"], manifest,
                      grant_expiry=min(expiries.values()))
    report("Research batch prepared; training not authorized")
    return PreparedBatch(split, _sha(manifest), manifest, tuple(examples))
