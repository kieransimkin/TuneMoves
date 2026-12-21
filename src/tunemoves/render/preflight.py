"""Read-only evidence for an assigned-track stereo render; no engines are started."""
from collections.abc import Callable
from dataclasses import asdict, dataclass
import importlib.util
from pathlib import Path
import shutil
import sys
from typing import Any
import wave

from tunemoves.core import Project
from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.freeze import FrozenTrack
from tunemoves.core.inserts import master_inserts, validate_insert_rate
from tunemoves.core.mix_routing import StereoStrip, mix_buses
from tunemoves.core.timing import require_int
from tunemoves.instruments.vst3 import VST3Instrument, worker_interpreter
from tunemoves.platform.paths import cache_directory
from .fluidsynth import FluidSynthRenderer
from .project import (
    _cancel, _guard_soundfont_channels, _guard_sysex, _instrument, _number, _output_identity,
    _protect_instrument, _render_frames, _section_window, _track_scope,
)
from .resample import describe_resampler
from .stereo_wav import ENCODINGS, file_size
from .vst3 import MAX_VST_FRAMES


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str
    code: str
    message: str
    track_id: str | None = None
    asset_id: str | None = None


@dataclass(frozen=True, slots=True)
class Preflight:
    project_id: str
    project_revision: int
    sample_rate: int
    expected_frames: int | None
    tracks: tuple[dict[str, Any], ...]
    findings: tuple[Finding, ...]
    section: dict | None
    wav_encoding: str
    resampling: dict
    output: dict | None

    @property
    def ready(self):
        return not any(item.severity == "blocker" for item in self.findings)

    def to_dict(self):
        return {"schema_version": 1, "kind": "tunemoves-render-preflight", "ready_for_attempt": self.ready,
                "scope": "read-only assigned-track stereo WAV", **asdict(self)}

    def display(self):
        lines = ["No blocking issues found. Engines were not started." if self.ready
                 else "Fix these issues before rendering.", f"Project revision: {self.project_revision}"]
        if self.expected_frames is not None:
            lines.append(f"Expected output: {self.expected_frames / self.sample_rate:,.3f} s at {self.sample_rate:,} Hz")
        if self.findings:
            lines.extend(["", "Findings:"])
            lines.extend(f"{item.severity.capitalize()}: {item.message}" for item in self.findings)
        lines.extend(["", "Tracks:"])
        lines.extend(f"{track['name']}: {track.get('reason', track['status'])}" for track in self.tracks)
        return "\n".join(lines)


def _nearest_directory(path):
    for parent in (path, *path.parents):
        if parent.exists():
            if not parent.is_dir():
                raise ValueError(f"A parent of the output/cache is not a directory: {parent}")
            return parent
    raise ValueError("Cannot locate the output or cache volume.")


def inspect_render(
    project: Project, *, sample_rate: int | None = None, tail_seconds: float = 2.0,
    section_id: str | None = None, destination: str | Path | None = None,
    cache_dir: str | Path | None = None, executable: str | Path | None = None,
    vst_python: str | Path | None = None, overwrite: bool = False, encoding: str = "pcm16",
    cancelled: Callable[[], bool] | None = None, resampler: str = "linear",
):
    """Report actionable blockers against the same scope as a subsequent stereo render."""
    rate = require_int(project.sample_rate if sample_rate is None else sample_rate, "sample_rate", 8000, 96000)
    tail = _number(tail_seconds, "tail_seconds", 0, 120)
    resampling = describe_resampler(resampler)
    if encoding not in ENCODINGS:
        raise ValueError("Choose pcm16, pcm24 or float32 for stereo WAV.")
    _cancel(cancelled)
    project = Project.from_dict(project.to_dict())
    findings = []
    tracks = []
    cache = Path(cache_dir).expanduser().absolute() if cache_dir is not None else cache_directory() / "renders"

    def add(code, message, *, track=None, asset=None, severity="blocker"):
        findings.append(Finding(severity, code, str(message), track.id if track else None, asset.id if asset else None))

    def attempt(code, fn, **subject):
        _cancel(cancelled)
        try:
            return fn()
        except (ValueError, OSError, EOFError, wave.Error) as exc:
            add(code, exc, **subject)
            return None

    def verify_media(code, track, asset):
        if asset.id not in checked_media:
            try:
                asset.verify(check=lambda: _cancel(cancelled))
            except (ValueError, OSError, EOFError, wave.Error) as exc:
                checked_media[asset.id] = str(exc)
            else:
                checked_media[asset.id] = None
        if (issue := checked_media[asset.id]) is not None:
            add(code, f"{track.name}: {issue}", track=track, asset=asset)

    attempt("unsupported-midi", lambda: _guard_sysex(project))
    attempt("master-insert-rate", lambda: validate_insert_rate(master_inserts(project), rate))
    window_check = attempt("invalid-section", lambda: _section_window(project, section_id, rate))
    window, section_range = window_check or (None, None)
    target = None if destination is None else attempt(
        "output-conflict", lambda: _output_identity(project, destination, cache, overwrite))
    if cache.is_symlink() or cache.is_junction():
        add("unsafe-cache", "The render cache cannot be a symbolic link or directory junction.")
    attempt("cache-parent", lambda: _nearest_directory(cache))
    if target is not None:
        attempt("output-parent", lambda: _nearest_directory(target.parent))

    buses = mix_buses(project)
    strips = {track.id: StereoStrip.from_track(track) for track in project.tracks}
    assets = audio_assets(project)
    checked_media = {}
    instrument_checks = {}
    frozen_frames = []
    vst_tracks = []
    soundfont_tracks = []
    active_count = 0
    clock = project.tempo_map
    for track, _, kind, skip in _track_scope(project, strips, buses):
        _cancel(cancelled)
        row = {"id": track.id, "name": track.name, "kind": kind}
        if skip:
            tracks.append({**row, "status": "skipped", "reason": skip["reason"]})
            continue
        active_count += 1
        initial = len(findings)
        if kind == "audio":
            observed = set()
            for clip in track_clips(track):
                _cancel(cancelled)
                asset = assets[clip.asset_id]
                first = clip.start_sample_at(clock, rate)
                if clip.end_sample(clock, asset, rate) <= first:
                    add("clip-too-short", f"{track.name}: {clip.label} is shorter than one output sample.", track=track)
                if asset.id not in observed:
                    verify_media("audio-source", track, asset)
                    observed.add(asset.id)
        elif kind == "frozen":
            freeze = FrozenTrack.from_track(track)
            frozen_frames.append(freeze.asset.frames)
            attempt("freeze-settings", lambda: freeze.check_for_render(project, track, rate), track=track)
            verify_media("frozen-source", track, freeze.asset)
        else:
            instrument = attempt("instrument-assignment", lambda: _instrument(track, verify_asset=False), track=track)
            if instrument is not None:
                if isinstance(instrument, VST3Instrument):
                    vst_tracks.append(track)
                    row["kind"] = "vst3"
                    if any(not event.is_meta and not hasattr(event.to_message(), "channel") for event in track.events):
                        add("vst3-midi", f"{track.name}: VST3 requires channel MIDI events.", track=track)
                    key = ("vst3", instrument.path, instrument.sha256)
                else:
                    soundfont_tracks.append(track)
                    row["kind"] = "soundfont"
                    attempt("soundfont-channels", lambda: _guard_soundfont_channels(track), track=track)
                    key = ("soundfont", instrument.path, instrument.sha256, instrument.bank, instrument.program)
                if key not in instrument_checks:
                    try:
                        instrument.validate_asset()
                    except (ValueError, OSError) as exc:
                        instrument_checks[key] = str(exc)
                    else:
                        instrument_checks[key] = None
                if (issue := instrument_checks[key]) is not None:
                    add("instrument-asset", f"{track.name}: {issue}", track=track)
                attempt("instrument-output-conflict", lambda: _protect_instrument(instrument, target, cache), track=track)
        tracks.append({**row, "status": "blocked" if len(findings) > initial else "source checked"})

    if not active_count:
        add("no-audible-tracks", "No audible tracks. Check mute, solo, routing and whether tracks contain notes or clips.")
    frames = attempt("render-length", lambda: _render_frames(project, rate, tail, frozen_frames))
    output_frames = None if frames is None or window_check is None else window[1] - window[0] if window else frames
    if soundfont_tracks:
        sf = attempt("fluidsynth-missing", FluidSynthRenderer(executable)._resolve_executable)
        if sf is not None:
            add("fluidsynth-not-started", "FluidSynth was found; its version and runtime are checked during render.",
                severity="info")
    if vst_tracks:
        host = worker_interpreter(vst_python)
        if not host.is_file():
            add("vst3-python-missing", "The VST3 Python interpreter is missing. Set TUNEMOVES_VST_PYTHON to its full path.")
        elif host.resolve() == Path(sys.executable).resolve() and importlib.util.find_spec("pedalboard") is None:
            add("pedalboard-missing", "Pedalboard is not available in the current Python. Select a VST3 worker environment.")
        else:
            add("vst3-not-started", "The VST3 interpreter was found. Plug-ins and worker imports were not started.",
                severity="info")
        if frames is not None and frames > MAX_VST_FRAMES:
            add("vst3-length", "The full backing clock exceeds the VST3 render buffer limit (also for sections).")
    size = None if output_frames is None else attempt("encoding-length", lambda: file_size(encoding, output_frames))
    output = None
    if target is not None:
        output = {"path": str(target), "estimated_wav_bytes": size, "free_bytes": None}
        if size is not None:
            disk = attempt("output-space-unverified", lambda: shutil.disk_usage(_nearest_directory(target.parent)),
                           severity="warning")
            if disk is not None:
                output["free_bytes"] = disk.free
                if disk.free < size:
                    add("output-space", f"The destination has {disk.free:,} bytes free; the staged WAV needs {size:,}.")
    _cancel(cancelled)
    return Preflight(project.id, project.revision, rate, output_frames, tuple(tracks),
                     tuple(findings), section_range, encoding, resampling, output)
