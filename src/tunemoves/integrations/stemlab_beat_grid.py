"""Read source-bound StemLab rhythm evidence without opening report-supplied paths."""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from tunemoves.core.beat_grid import MAX_EVENTS, locked_clip, plan_grid
from tunemoves.core.timing import require_int

MAX_REPORT_BYTES = 16 * 1024 * 1024


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field in StemLab report.")
        result[key] = value
    return result


def _nonfinite(_):
    raise ValueError("Non-finite value in StemLab report.")


@dataclass(frozen=True)
class Candidate:
    detector: str
    label: str
    samples: tuple[int, ...]


@dataclass(frozen=True)
class Evidence:
    digest: str
    source_sha256: str
    candidates: tuple[Candidate, ...]


def read_evidence(project, track_id, clip_id, report, *, check=None):
    _, asset = locked_clip(project, track_id, clip_id)
    with Path(report).open("rb") as handle:
        data = handle.read(MAX_REPORT_BYTES + 1)
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError("StemLab report exceeds the 16 MiB import limit.")
    try:
        result = json.loads(data, object_pairs_hook=_object, parse_constant=_nonfinite)
    except (RecursionError, UnicodeError) as exc:
        raise ValueError("Invalid StemLab report JSON.") from exc
    if not isinstance(result, dict) or type(result.get("schema_version")) is not int or result["schema_version"] != 1:
        raise ValueError("Expected a StemLab rhythm comparison or evidence report (schema 1).")
    if result.get("format") == "stemlab.rhythm-comparison.v1":
        entries = result.get("source_reports")
    elif result.get("format") == "stemlab.rhythm-evidence.v1":
        entries = [result]
    else:
        entries = None
    if not isinstance(entries, list) or not 1 <= len(entries) <= 64:
        raise ValueError("Expected 1 to 64 StemLab rhythm evidence sources.")
    candidates = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("format") != "stemlab.rhythm-evidence.v1":
            continue
        source = entry.get("input")
        if not isinstance(source, dict) or not isinstance(source.get("metadata"), dict):
            continue
        meta = source["metadata"]
        if source.get("kind") == "audio" and source.get("clock_basis") == "audio_source_seconds":
            if (source.get("sha256") != asset.sha256 or
                    (meta.get("sample_rate"), meta.get("frames"), meta.get("channels"))
                    != (asset.sample_rate, asset.frames, asset.channels)):
                continue
        elif (source.get("kind") == "saved_model_result"
              and source.get("clock_basis") == "original_audio_source_seconds_claimed_by_model"):
            if meta.get("source_sha256") != asset.sha256 or meta.get("source_binding_status") != "provided_by_detector":
                continue
        else:
            continue
        hypotheses = entry.get("hypotheses")
        if not isinstance(hypotheses, list):
            continue
        for hypothesis in hypotheses:
            if not isinstance(hypothesis, dict):
                continue
            detector = hypothesis.get("detector")
            grid = hypothesis.get("grid_seconds")
            if (not isinstance(detector, str) or not detector.strip() or len(detector) > 256
                    or not isinstance(grid, list) or not 3 <= len(grid) <= MAX_EVENTS):
                continue
            try:
                if any(type(t) not in (int, float) for t in grid):
                    continue
                positions = tuple(Fraction(str(t)) * asset.sample_rate for t in grid)
                if positions[0] < 0 or positions[-1] >= asset.frames:
                    continue
                samples = tuple(round(position) for position in positions)
            except (ValueError, OverflowError):
                continue
            if samples[0] < 0 or samples[-1] >= asset.frames or any(a >= b for a, b in zip(samples, samples[1:])):
                continue
            feature = str(hypothesis.get("feature", ""))[:120]
            label = f"{str(source.get('name', 'Source'))[:100]} / {detector} / {feature}"
            candidates.append(Candidate(detector, label, samples))
            if len(candidates) > 256:
                raise ValueError("Too many matching beat grid candidates (limit 256).")
    if not candidates:
        raise ValueError("No valid beat grids bound to this WAV. Select a comparison report for the exact source audio.")
    asset.verify(check=check)
    return Evidence(hashlib.sha256(data).hexdigest(), asset.sha256, tuple(candidates))


def preview_grid(project, track_id, clip_id, evidence, index, start_index, project_beat, *, fingerprint=True):
    clip, asset = locked_clip(project, track_id, clip_id)
    if evidence.source_sha256 != asset.sha256:
        raise ValueError("The verified report is bound to a different WAV.")
    require_int(index, "candidate index", 0, len(evidence.candidates) - 1)
    candidate = evidence.candidates[index]
    require_int(start_index, "source event index", 0, len(candidate.samples) - 1)
    if not clip.source_start <= candidate.samples[start_index] < clip.source_end:
        raise ValueError("The first reviewed event must lie inside the selected clip trim.")
    samples = [sample for sample in candidate.samples[start_index:] if sample < clip.source_end]
    command = {"type": "apply_reviewed_beat_grid", "track_id": track_id, "clip_id": clip_id,
               "source_sha256": asset.sha256, "source_samples": samples, "project_beat": project_beat,
               "report_sha256": evidence.digest, "detector": candidate.detector}
    changes, summary = plan_grid(project, track_id, clip_id, asset.sha256, samples, project_beat)
    result = {**summary, "candidate": index, "detector": candidate.label, "first_event_index": start_index,
              "first_source_sample": samples[0], "project_quarter_index": project_beat,
              "tempo_changes": len(changes), "report_sha256": evidence.digest}
    if fingerprint:
        body = json.dumps([project.to_dict(), command, result], sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        result["preview_sha256"] = hashlib.sha256(body).hexdigest()
    return result, command
