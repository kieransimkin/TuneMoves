"""Read source-bound StemLab rhythm evidence without opening report-supplied paths."""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from tunemoves.core.beat_grid import MAX_EVENTS, locked_clip, plan_review
from tunemoves.core.downbeats import MAX_BAR, anchor_choices, estimates_for_span
from tunemoves.core.meter import MeterMap
from tunemoves.core.timing import require_int

MAX_REPORT_BYTES = 16 * 1024 * 1024


class NoBeatGridError(ValueError):
    "A report contained no usable source-bound candidate."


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
    downbeats: tuple[int, ...] = ()


@dataclass(frozen=True)
class Evidence:
    digest: str
    source_sha256: str
    candidates: tuple[Candidate, ...]


def _samples(values, asset, minimum):
    if (not isinstance(values, list) or not minimum <= len(values) <= MAX_EVENTS
            or any(type(t) not in (int, float) for t in values)):
        return ()
    try:
        positions = tuple(Fraction(str(t)) * asset.sample_rate for t in values)
        if positions[0] < 0 or positions[-1] >= asset.frames:
            return ()
        samples = tuple(round(position) for position in positions)
    except (ValueError, OverflowError):
        return ()
    if samples[-1] >= asset.frames or any(a >= b for a, b in zip(samples, samples[1:])):
        return ()
    return samples


def read_evidence(project, track_id, clip_id, report, *, check=None, expected_report=None):
    _, asset = locked_clip(project, track_id, clip_id)
    with Path(report).open("rb") as handle:
        data = handle.read(MAX_REPORT_BYTES + 1)
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError("StemLab report exceeds the 16 MiB import limit.")
    digest = hashlib.sha256(data).hexdigest()
    if expected_report is not None and digest != expected_report:
        raise ValueError("The StemLab report changed during verification.")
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
            if not isinstance(detector, str) or not detector.strip() or len(detector) > 256:
                continue
            samples = _samples(grid, asset, 3)
            if not samples:
                continue
            downbeats = _samples(hypothesis.get("downbeats"), asset, 1)
            feature = str(hypothesis.get("feature", ""))[:120]
            label = f"{str(source.get('name', 'Source'))[:100]} / {detector} / {feature}"
            candidates.append(Candidate(detector, label, samples, downbeats))
            if len(candidates) > 256:
                raise ValueError("Too many matching beat grid candidates (limit 256).")
    if not candidates:
        raise NoBeatGridError("No valid beat grids bound to this WAV. Select a report for the exact source audio.")
    asset.verify(check=check)
    return Evidence(digest, asset.sha256, tuple(candidates))


def candidate_anchors(clip, asset, candidate):
    return anchor_choices(candidate.samples, candidate.downbeats, clip.source_start,
                          clip.source_end, asset.sample_rate)


def preview_grid(project, track_id, clip_id, evidence, index, start_index, project_beat, *,
                 fingerprint=True, project_bar=None, notated_beats=False, suggest_meter_unit=None,
                 allow_meter_changes=False, grouped_beats=False):
    clip, asset = locked_clip(project, track_id, clip_id)
    if evidence.source_sha256 != asset.sha256:
        raise ValueError("The verified report is bound to a different WAV.")
    require_int(index, "candidate index", 0, len(evidence.candidates) - 1)
    candidate = evidence.candidates[index]
    require_int(start_index, "source event index", 0, len(candidate.samples) - 1)
    if not clip.source_start <= candidate.samples[start_index] < clip.source_end:
        raise ValueError("The first reviewed event must lie inside the selected clip trim.")
    samples = [sample for sample in candidate.samples[start_index:] if sample < clip.source_end]
    if grouped_beats and (notated_beats or suggest_meter_unit is not None):
        raise ValueError("Choose grouped beats separately from written beats or meter suggestions.")
    notated_beats = notated_beats or grouped_beats or suggest_meter_unit is not None
    if notated_beats and project_bar is None:
        raise ValueError("Notated beat fitting requires a reported downbeat and a score bar.")
    if project_bar is not None:
        if project_beat is not None:
            raise ValueError("Choose a score bar or a manual quarter, not both.")
        require_int(project_bar, "score bar", 1, MAX_BAR)
        if start_index not in candidate_anchors(clip, asset, candidate):
            raise ValueError("Choose a source event that uniquely matches a reported downbeat within 60 ms.")
        if not notated_beats:
            meter = MeterMap(project.meter_changes, project.ticks_per_beat)
            project_beat = meter.quarter_at_bar(project_bar, project.ticks_per_beat)
    command = {"type": "apply_reviewed_beat_grid", "track_id": track_id, "clip_id": clip_id,
               "source_sha256": asset.sha256, "source_samples": samples,
               "report_sha256": evidence.digest, "detector": candidate.detector}
    if notated_beats:
        command["beat_unit"] = "grouped" if grouped_beats else "notated"
    else:
        command["project_beat"] = project_beat
    if project_bar is not None:
        estimates = estimates_for_span(candidate.downbeats, samples, clip, asset.sample_rate)
        command.update(anchor_bar=project_bar, downbeat_source_samples=estimates)
    if suggest_meter_unit is not None:
        command["suggest_meter_unit"] = suggest_meter_unit
    if allow_meter_changes:
        command["allow_meter_changes"] = True
    changes, summary, _ = plan_review(project, command)
    result = {**summary, "candidate": index, "detector": candidate.label, "first_event_index": start_index,
              "first_source_sample": samples[0], "tempo_changes": len(changes), "report_sha256": evidence.digest}
    if not notated_beats:
        result["project_quarter_index"] = project_beat
    if fingerprint:
        body = json.dumps([project.to_dict(), command, result], sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        result["preview_sha256"] = hashlib.sha256(body).hexdigest()
    return result, command
