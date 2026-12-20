"""Fit an explicitly selected quarter-note grid against a stationary audio clip."""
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


def plan_grid(project, track_id, clip_id, source_sha256, source_samples, project_beat):
    clip, asset = locked_clip(project, track_id, clip_id)
    if source_sha256 != asset.sha256:
        raise ValueError("Beat grid source does not match the selected WAV.")
    require_int(project_beat, "project quarter index", 0, 1_000_000)
    if not isinstance(source_samples, list) or not 3 <= len(source_samples) <= MAX_EVENTS:
        raise ValueError(f"Select between 3 and {MAX_EVENTS} beat events within the trimmed clip.")
    for sample in source_samples:
        require_int(sample, "beat source sample", clip.source_start, clip.source_end - 1)
    if any(a >= b for a, b in zip(source_samples, source_samples[1:])):
        raise ValueError("Candidate events must be strictly increasing on the WAV sample clock.")

    times = [(clip.sample_anchor.seconds + Fraction(sample - clip.source_start, asset.sample_rate))
             * 1_000_000 for sample in source_samples]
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


def apply_grid(project, command):
    report = command["report_sha256"]
    detector = command["detector"]
    if not isinstance(report, str) or not re.fullmatch(r"[a-f0-9]{64}", report):
        raise ValueError("Invalid StemLab report digest.")
    if not isinstance(detector, str) or not detector.strip() or len(detector) > 256:
        raise ValueError("Invalid beat detector label.")
    changes, summary = plan_grid(project, command["track_id"], command["clip_id"],
                                 command["source_sha256"], command["source_samples"],
                                 command["project_beat"])
    if ("anchor_bar" in command) != ("downbeat_source_samples" in command):
        raise ValueError("A reviewed downbeat requires both a score bar and source estimates.")
    if "anchor_bar" in command:
        from .downbeats import review_downbeats
        clip, asset = locked_clip(project, command["track_id"], command["clip_id"])
        summary["downbeat_review"] = review_downbeats(
            project, clip, asset, command["source_samples"], command["project_beat"],
            command["anchor_bar"], command["downbeat_source_samples"])
    project.tempo_changes = changes
    project.metadata["reviewed_beat_grid"] = {
        "origin": "StemLab estimated grid reviewed by user",
        "detector": detector,
        "report_sha256": report,
        "source_sha256": command["source_sha256"],
        "track_id": command["track_id"],
        "clip_id": command["clip_id"],
        "first_source_sample": command["source_samples"][0],
        "project_quarter_index": command["project_beat"],
        **summary,
    }
