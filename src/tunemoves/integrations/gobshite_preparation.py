"""Bounded, reference-only preparation of one planned research example.

No persistent audio copies, model training, or authorization are produced.
"""
from array import array
from dataclasses import dataclass, field
import json
import sys
from time import monotonic

from .gobshite_annotations import digest, integer, pin
from .gobshite_corpus import (
    MAX_MANIFEST, _json, _live_check, _read, _require, _root, _sha, load_research_clip,
)
from .gobshite_dataset import plan_research_dataset
from ..render.resample import BANDLIMITED_PROFILE, filtered_sample, kernel_bank

SCHEMA = "tunemoves.research-prepared-example.v1"
MAX_OUTPUT_FRAMES = 60 * 48000
MAX_FILTER_PRODUCTS = 100_000_000


@dataclass(frozen=True)
class PreparedExample:
    """Private in-memory derivative of a pinned research clip."""

    sample_rate: int
    channels: int
    frames: int
    pcm: bytes = field(repr=False)
    receipt_json: bytes = field(repr=False)
    final_transcript: str = field(repr=False)
    native_annotations_json: bytes | None = field(repr=False)
    derived_annotations_json: bytes | None = field(repr=False)
    training_authorized: bool = False


def frame_at(frame, source_rate, output_rate):
    """Round a nonnegative exact native boundary to nearest output frame, ties up."""
    _require(integer(frame, 0) and integer(source_rate, 8000, 192000)
             and integer(output_rate, 8000, 48000))
    return (2 * frame * output_rate + source_rate) // (2 * source_rate)


def _pcm16(data):
    out = array("h")
    out.frombytes(data)
    if sys.byteorder != "little":
        out.byteswap()
    return out


def _encode(samples):
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def _convert(clip, rate, channels, report):
    frames = frame_at(clip.frames, clip.sample_rate, rate)
    _require(1 <= frames <= MAX_OUTPUT_FRAMES and channels <= clip.channels)
    if rate == clip.sample_rate and channels == clip.channels:
        return clip.pcm, frames, "identity"
    bank = None if rate == clip.sample_rate else kernel_bank(clip.sample_rate, rate)
    if bank is not None:
        _require(frames * bank.taps * channels <= MAX_FILTER_PRODUCTS)
    samples = _pcm16(clip.pcm)
    if channels == 1 and clip.channels == 2:
        signals = [array("d", ((samples[i] + samples[i + 1]) / 2
                              for i in range(0, len(samples), 2)))]
    else:
        signals = [array("d", samples[c::channels]) for c in range(channels)]
    if bank is not None:
        signals = [array("d", [s[0]]) * (bank.radius - 1) + s
                   + array("d", [s[-1]]) * bank.radius for s in signals]
    out = array("h")
    last = monotonic()
    for i in range(frames):
        if bank is None:
            values = (s[i] for s in signals)
        else:
            index, remainder = divmod(i * clip.sample_rate, rate)
            weights = bank.weights(remainder)
            values = (filtered_sample(s, weights, index, bank.taps) for s in signals)
        out.extend(max(-32768, min(32767, round(v))) for v in values)
        if i % 4096 == 0 and monotonic() - last >= 10:
            report(f"Converted {i}/{frames} output frames")
            last = monotonic()
    report(f"Converted {frames}/{frames} output frames")
    return _encode(out), frames, "identity" if bank is None else BANDLIMITED_PROFILE


def _derived_annotations(native, source_rate, rate, frames):
    if native is None:
        return None, "absent"
    view = json.loads(native)
    _require(view["sample_rate"] == source_rate)
    collapsed = False

    def interval(row):
        nonlocal collapsed
        a, b = (frame_at(row[k], source_rate, rate) for k in ("start", "end"))
        _require(0 <= a <= b <= frames)
        collapsed |= a == b
        return {**row, "start": a, "end": b}

    words = []
    for word in view["staged_words"]:
        row = interval(word)
        row["phones"] = [interval(p) for p in word["phones"]]
        words.append(row)
    acoustic = [interval(r) for r in view["acoustic_intervals"]]
    # Never inflate a collapsed phone/interval by inventing a boundary.
    if collapsed:
        return None, "collapsed-boundary"
    return _json(dict(schema="tunemoves.derived-staged-annotations.v1",
                      native_view_sha256=_sha(native), native_sample_rate=source_rate,
                      sample_rate=rate, frames=frames,
                      coordinate_system="clip-relative-output-frames",
                      boundary_mapping="nearest-ties-up-v1",
                      applies_to="staged-transcript",
                      final_transcript_matches=view["final_transcript_matches"],
                      staged_words=words, acoustic_intervals=acoustic,
                      phone_boundaries_independently_verified=False,
                      acoustic_scores_calibrated=False, training_authorized=False)), "mapped-staged"


def _prepare_clip(clip, row, plan_sha256, sample_rate, channels, report, *, cached_pcm=None):
    """Shared conversion of a verified clip; callers own live rights checks."""
    entry = json.loads(clip.entry_json)
    _require((clip.sample_rate, clip.channels, clip.frames) ==
             (row["sample_rate"], row["channels"], row["frames"])
             and entry["review_sha256"] == row["review_sha256"]
             and _sha(clip.pcm) == row["pcm_sha256"]
             and entry["audio"]["wav_sha256"] == row["wav_sha256"])
    report("Preparing bounded native-clock audio")
    if cached_pcm is None:
        pcm, frames, resampler = _convert(clip, sample_rate, channels, report)
    else:
        frames = frame_at(clip.frames, clip.sample_rate, sample_rate)
        _require(1 <= frames <= MAX_OUTPUT_FRAMES and channels <= clip.channels
                 and isinstance(cached_pcm, bytes) and len(cached_pcm) == frames*channels*2)
        pcm = cached_pcm
        resampler = "identity" if sample_rate == clip.sample_rate else BANDLIMITED_PROFILE
        if sample_rate == clip.sample_rate and channels == clip.channels:
            _require(pcm == clip.pcm)
        report("Reusing verified private PCM derivative")
    derived, annotation_state = _derived_annotations(clip.staged_annotations_json,
                                                      clip.sample_rate, sample_rate, frames)
    receipt = dict(schema=SCHEMA, plan_sha256=plan_sha256,
                   manifest_sha256=clip.manifest_sha256, clip_id=clip.clip_id,
                   review_sha256=row["review_sha256"], split=row["split"],
                   component_sha256=row["component_sha256"],
                   native=dict(sample_rate=clip.sample_rate, channels=clip.channels,
                               frames=clip.frames, pcm_sha256=row["pcm_sha256"],
                               wav_sha256=row["wav_sha256"]),
                   output=dict(sample_rate=sample_rate, channels=channels, frames=frames,
                               sample_width=2, pcm_sha256=_sha(pcm)),
                   preprocessing=dict(resampler=resampler, downmix="mean" if channels < clip.channels else "none",
                                      quantization="nearest-even-saturate-pcm16-v1",
                                      boundary_mapping="nearest-ties-up-v1"),
                   annotation_state=annotation_state, source_annotation_state=row["annotation_state"],
                   native_annotations_sha256=None if clip.staged_annotations_json is None else _sha(clip.staged_annotations_json),
                   derived_annotations_sha256=None if derived is None else _sha(derived),
                   live_revalidation_required=True, training_authorized=False,
                   commercial_use=False, public_redistribution=False)
    return PreparedExample(sample_rate, channels, frames, pcm, _json(receipt),
                           entry["review"]["transcript"], clip.staged_annotations_json, derived)


def prepare_research_example(directory, *, plan, plan_sha256, clip_id, revalidate,
                             sample_rate, channels=1, progress=None):
    """Recompute a pinned plan, reload one clip live, and prepare PCM in memory.

    The rate is explicit; this does not select a model or grant training rights.
    A stereo downmix is an arithmetic mean. Upsampling adds no new information.
    """
    _require(isinstance(plan, dict) and pin(plan_sha256) and digest(plan) == plan_sha256
             and pin(clip_id) and integer(sample_rate, 8000, 48000)
             and integer(channels, 1, 2) and callable(revalidate))
    report = progress if progress is not None else lambda _: None
    report("Checking exact dataset plan")
    expected = plan_research_dataset(directory, manifest_sha256=plan["manifest_sha256"],
                                     seed=plan["seed"], revalidate=revalidate, progress=report)
    _require(digest(expected) == plan_sha256 and expected["split_state"] == "planned")
    row = next((r for r in expected["entries"] if r["clip_id"] == clip_id), None)
    _require(row is not None)
    # Revalidate live again at access, rather than treating the plan as a lease.
    clip = load_research_clip(directory, manifest_sha256=expected["manifest_sha256"],
                              clip_id=clip_id, revalidate=revalidate, progress=report)
    example = _prepare_clip(clip, row, plan_sha256, sample_rate, channels, report)
    # Preparation may take time. Fail closed if rights or source changed meanwhile.
    report("Rechecking live corpus after preparation")
    root = _root(directory)
    _live_check(root, clip.manifest_sha256, len(expected["entries"]), revalidate)
    _require(_sha(_read(root / "manifest.json", MAX_MANIFEST)) == clip.manifest_sha256)
    report("Research example prepared; training not authorized")
    return example
