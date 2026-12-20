"""Fit an explicitly selected beat grid against a stationary audio clip."""
from fractions import Fraction
import re

from .arrangement import audio_assets, track_clips
from .timing import TempoChange, require_int

MAX_EVENTS = 8192
MIN_INTERVAL = 166_667  # About 360 BPM.
MAX_INTERVAL = 3_000_000  # 20 BPM.


def locked_clip(project, track_id, clip_id):
    track = next((track for track in project.tracks if track.id == track_id), None)
    clip = next((clip for clip in track_clips(track) if clip.id == clip_id), None) if track else None
    if clip is None or clip.sample_anchor is None:
        raise ValueError("Select a sample-locked audio clip before reviewing a beat grid.")
    return clip, audio_assets(project)[clip.asset_id]


def _source_times(project, track_id, clip_id, source_sha256, source_samples):
    clip, asset = locked_clip(project, track_id, clip_id)
    if source_sha256 != asset.sha256:
        raise ValueError("Beat grid source does not match the selected WAV.")
    if not isinstance(source_samples, list) or not 3 <= len(source_samples) <= MAX_EVENTS:
        raise ValueError(f"Select between 3 and {MAX_EVENTS} beat events within the trimmed clip.")
    for sample in source_samples:
        require_int(sample, "beat source sample", clip.source_start, clip.source_end - 1)
    if any(a >= b for a, b in zip(source_samples, source_samples[1:])):
        raise ValueError("Candidate events must be strictly increasing on the WAV sample clock.")

    return [(clip.sample_anchor.seconds + Fraction(sample - clip.source_start, asset.sample_rate))
            * 1_000_000 for sample in source_samples]


def plan_grid(project, track_id, clip_id, source_sha256, source_samples, project_beat):
    require_int(project_beat, "project quarter index", 0, 1_000_000)
    times = _source_times(project, track_id, clip_id, source_sha256, source_samples)
    ppq = project.ticks_per_beat
    changes = []
    if project_beat:
        actual = round(times[0])
        prefix, remainder = divmod(actual, project_beat)
        if not MIN_INTERVAL <= prefix <= prefix + bool(remainder) <= MAX_INTERVAL:
            raise ValueError("This phase would give the lead-in a tempo outside 20–360 BPM. "
                             "Choose a different event or project quarter index.")
        changes.append(TempoChange(0, prefix))
        if remainder:
            changes.append(TempoChange((project_beat - remainder) * ppq, prefix + 1))
    else:
        if times[0] != 0:
            raise ValueError("Project quarter 0 is fixed at time zero. Choose a later quarter index.")
        actual = 0
    residual = abs(actual - times[0])
    intervals = []
    for index, time in enumerate(times[1:]):
        interval = round(time) - actual
        if not MIN_INTERVAL <= interval <= MAX_INTERVAL:
            raise ValueError("Beat interval outside 20–360 BPM. Check timing gaps or metrical level.")
        if not changes or changes[-1].microseconds_per_beat != interval:
            changes.append(TempoChange((project_beat + index) * ppq, interval))
        intervals.append(interval)
        actual += interval
        residual = max(residual, abs(actual - time))
    return changes, {
        "beats": len(times),
        "first_project_seconds": float(times[0] / 1_000_000),
        "last_project_seconds": float(times[-1] / 1_000_000),
        "minimum_bpm": round(60_000_000 / max(intervals), 3),
        "maximum_bpm": round(60_000_000 / min(intervals), 3),
        "lead_in_bpm": round(60_000_000 * project_beat / round(times[0]), 3) if project_beat else None,
        "max_timing_error_us": round(float(residual), 3),
    }


def plan_notated_grid(project, track_id, clip_id, source_sha256, source_samples, bar, *, meters=None, grouped=False):
    """Fit consecutive report events to authored beat starts, in MIDI clock units."""
    from itertools import islice

    from .downbeats import MAX_BAR
    from .meter import MeterMap

    require_int(bar, "score bar", 1, MAX_BAR)
    times = _source_times(project, track_id, clip_id, source_sha256, source_samples)
    ppq = project.ticks_per_beat
    meter = MeterMap(project.meter_changes if meters is None else meters, ppq)
    start = meter.bar_start(bar)
    if grouped and not meter.uses_groups(start):
        raise ValueError("Author beat groups for the anchor bar before fitting to grouped beats.")
    # Numerators are bounded at 255 and a written unit is at most four
    # quarters. The generator seeks directly to start and stops at the event count.
    beat_starts = meter.group_beats if grouped else meter.beats
    span_quarters = 1020 if grouped else 4
    entries = islice(beat_starts(start, start + (span_quarters * len(times) + 1) * ppq), len(times))
    ticks = []
    for tick, _ in entries:
        if tick.denominator != 1:
            raise ValueError("An authored beat falls between MIDI ticks at this project resolution.")
        ticks.append(int(tick))
    if len(ticks) != len(times):
        raise ValueError("Could not resolve the complete authored beat sequence.")

    units = [time * ppq for time in times]
    actual = round(units[0])
    prefix_bpm = None
    changes = []
    if ticks[0]:
        prefix, remainder = divmod(actual, ticks[0])
        if not MIN_INTERVAL <= prefix <= prefix + bool(remainder) <= MAX_INTERVAL:
            raise ValueError("This phase would give the lead-in a quarter-note tempo outside 20-360 BPM.")
        changes.append(TempoChange(0, prefix))
        if remainder:
            changes.append(TempoChange(ticks[0] - remainder, prefix + 1))
        prefix_bpm = round(60_000_000 * ticks[0] / actual, 3)
    elif units[0] != 0:
        raise ValueError("The first score bar at tick zero must match project time zero.")

    residual = abs(actual - units[0])
    intervals = []
    for first, last, target in zip(ticks, ticks[1:], units[1:]):
        span = last - first
        tempo = round((target - actual) / span)
        if not MIN_INTERVAL <= tempo <= MAX_INTERVAL:
            raise ValueError("A fitted quarter-note tempo is outside 20-360 BPM. "
                             "Check the authored beat unit and candidate spacing.")
        if not changes or changes[-1].microseconds_per_beat != tempo:
            changes.append(TempoChange(first, tempo))
        intervals.append(tempo)
        actual += span * tempo
        residual = max(residual, abs(actual - target))
    return changes, {
        "beat_unit": "grouped" if grouped else "notated",
        "first_project_tick": ticks[0],
        "last_project_tick": ticks[-1],
        "beats": len(times),
        "first_project_seconds": float(times[0] / 1_000_000),
        "last_project_seconds": float(times[-1] / 1_000_000),
        "minimum_bpm": round(60_000_000 / max(intervals), 3),
        "maximum_bpm": round(60_000_000 / min(intervals), 3),
        "lead_in_bpm": prefix_bpm,
        "max_timing_error_us": round(float(residual / ppq), 3),
    }, ticks


def plan_review(project, command):
    from .downbeats import review_downbeats, suggest_changing_meter, suggest_constant_meter
    from .meter import MeterMap

    if ("anchor_bar" in command) != ("downbeat_source_samples" in command):
        raise ValueError("A reviewed downbeat requires both a score bar and source estimates.")
    args = (project, command["track_id"], command["clip_id"],
            command["source_sha256"], command["source_samples"])
    notated = "beat_unit" in command
    meters = suggestion = None
    allow_meter_changes = command.get("allow_meter_changes", False)
    if type(allow_meter_changes) is not bool or ("allow_meter_changes" in command and "suggest_meter_unit" not in command):
        raise ValueError("Allowing meter changes requires an explicit meter suggestion.")
    if "suggest_meter_unit" in command:
        if command.get("beat_unit") != "notated" or "anchor_bar" not in command:
            raise ValueError("A meter suggestion requires a reported downbeat, a score bar and notated fitting.")
        _source_times(*args)
        clip, asset = locked_clip(project, command["track_id"], command["clip_id"])
        evidence = (clip, asset, command["source_samples"], command["downbeat_source_samples"],
                    command["suggest_meter_unit"])
        if allow_meter_changes:
            meters, suggestion = suggest_changing_meter(project, *evidence, command["anchor_bar"])
        else:
            proposed, groups = suggest_constant_meter(*evidence)
            meters = [proposed]
            suggestion = {"numerator": proposed.numerator, "denominator": proposed.denominator,
                          "complete_groups": groups, "replaces_entire_meter_map": True}
    if notated:
        if command["beat_unit"] not in ("notated", "grouped") or "anchor_bar" not in command or "project_beat" in command:
            raise ValueError("Meter beat fitting requires a score bar instead of a quarter index.")
        changes, summary, ticks = plan_notated_grid(
            *args, command["anchor_bar"], meters=meters, grouped=command["beat_unit"] == "grouped"
        )
    else:
        changes, summary = plan_grid(*args, command["project_beat"])
        ticks = None
    if "anchor_bar" in command:
        clip, asset = locked_clip(project, command["track_id"], command["clip_id"])
        summary["downbeat_review"] = review_downbeats(
            project, clip, asset, command["source_samples"], command.get("project_beat"),
            command["anchor_bar"], command["downbeat_source_samples"], ticks=ticks,
            meter=MeterMap(meters, project.ticks_per_beat) if meters is not None else None)
    if suggestion is not None:
        summary["meter_suggestion"] = suggestion
    return changes, summary, meters


def apply_grid(project, command):
    report = command["report_sha256"]
    detector = command["detector"]
    if not isinstance(report, str) or not re.fullmatch(r"[a-f0-9]{64}", report):
        raise ValueError("Invalid StemLab report digest.")
    if not isinstance(detector, str) or not detector.strip() or len(detector) > 256:
        raise ValueError("Invalid beat detector label.")
    changes, summary, meters = plan_review(project, command)
    project.tempo_changes = changes
    if meters is not None:
        project.meter_changes = meters
    project.metadata["reviewed_beat_grid"] = {
        "origin": "StemLab estimated grid reviewed by user",
        "detector": detector,
        "report_sha256": report,
        "source_sha256": command["source_sha256"],
        "track_id": command["track_id"],
        "clip_id": command["clip_id"],
        "first_source_sample": command["source_samples"][0],
        **({"project_quarter_index": command["project_beat"]} if "project_beat" in command else {}),
        **summary,
    }
