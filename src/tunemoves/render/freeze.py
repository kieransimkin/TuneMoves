"""Print one assigned instrument at unity before its track mix and publish a verified WAV."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil

from tunemoves.core import Project
from tunemoves.core.arrangement import inspect_audio, protect_audio_source
from tunemoves.core.freeze import FrozenTrack, eligible, performance_signature
from tunemoves.platform.files import publish_staged_file
from tunemoves.platform.temporary import TemporaryDirectory
from .project import _cancel, _number, render_project


def print_instrument(project, track_id, destination, *, tail_seconds=2.0, executable=None,
                     vst_python=None, cancelled=None):
    project = Project.from_dict(project.to_dict())
    track = next((row for row in project.tracks if row.id == track_id), None)
    if track is None:
        raise ValueError("Choose an existing MIDI track to freeze.")
    eligible(track)
    signature = performance_signature(project, track)
    tail_seconds = _number(tail_seconds, "freeze tail seconds", 0, 120)
    destination = Path(destination).expanduser().absolute()
    protect_audio_source(project, destination)
    if destination.suffix.lower() != ".wav" or not destination.parent.is_dir():
        raise ValueError("Choose a new .wav file in an existing folder.")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Choose a new WAV. Freezing never overwrites a file.")
    # This transient render uses only the track's original MIDI and instrument.
    # Routing, gains and spatial placement remain on the project track.
    project.tracks = [replace(track, metadata={})]
    project.assets = []
    project.metadata = {}
    frames = project.duration_samples(project.sample_rate) + round(tail_seconds * project.sample_rate)
    if not 1 <= frames <= (0xFFFFFFFF - 44) // 4:
        raise ValueError("The instrument print cannot fit a standard stereo WAV.")
    if shutil.disk_usage(destination.parent).free < frames * 4 * 5 + 32 * 1024**2:
        raise ValueError("Not enough free space beside the requested instrument print.")
    _cancel(cancelled)
    with TemporaryDirectory(dir=destination.parent, prefix="tm-freeze-") as folder:
        scratch = Path(folder)
        staged = scratch / "print.wav"
        result = render_project(project, staged, cache_dir=scratch / "renders", executable=executable,
                                sample_rate=project.sample_rate, tail_seconds=tail_seconds,
                                vst_python=vst_python, cancelled=cancelled)
        asset = inspect_audio(staged, expected_encoding="pcm16")
        if (asset.sha256 != result.sha256 or asset.frames != frames
                or asset.sample_rate != project.sample_rate or asset.channels != 2):
            raise ValueError("Instrument print did not match its verified render receipt.")
        record = FrozenTrack(replace(asset, path=str(destination.resolve())),
                             signature, tail_seconds, result.backend)
        payload = FrozenTrack.from_dict(record.to_dict()).to_dict()
        _cancel(cancelled)
        publish_staged_file(staged, destination, False)
    return {"type": "freeze_track", "track_id": track_id, "record": payload}
