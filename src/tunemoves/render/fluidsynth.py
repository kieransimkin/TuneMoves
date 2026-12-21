"""Optional real SoundFont rendering through an installed FluidSynth executable.

CLI source: https://www.fluidsynth.org/wiki/UserManual/
File formats: https://www.fluidsynth.org/api/settings_audio.html
No executable, SoundFont, sample bank or model is downloaded by this adapter.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import wave

from tunemoves.core import Project
from tunemoves.core.timing import require_int
from tunemoves.midi import export_midi
from tunemoves.platform.files import publish_staged_file as _publish
from tunemoves.platform.process import run_process
from tunemoves.platform.temporary import TemporaryDirectory

from .contracts import RenderRequest, RenderResult


class RenderError(RuntimeError):
    """An instrument job failed without publishing an incomplete render."""


def _validate_wave(path: Path, sample_rate: int) -> tuple[int, int]:
    """Check container completeness and the requested PCM format, not musical content."""
    try:
        with wave.open(str(path), "rb") as source:
            if (source.getframerate() != sample_rate or source.getnchannels() != 2
                    or source.getsampwidth() != 2 or source.getcomptype() != "NONE"):
                raise RenderError("FluidSynth did not produce the requested stereo 16-bit PCM WAV.")
            frames = source.getnframes()
            if frames <= 0:
                raise RenderError("FluidSynth produced an empty WAV file.")
            remaining = frames
            while remaining:
                count = min(remaining, 65_536)
                if len(source.readframes(count)) != count * 4:
                    raise RenderError("FluidSynth output is truncated.")
                remaining -= count
            return frames, source.getnchannels()
    except (OSError, EOFError, wave.Error) as exc:
        raise RenderError(f"FluidSynth did not produce a valid WAV file: {exc}") from exc


class FluidSynthRenderer:
    """Render the project's full MIDI performance to stereo PCM WAV offline."""

    def __init__(self, executable: str | Path | None = None):
        self.executable = executable

    def _resolve_executable(self) -> Path:
        requested = (str(self.executable) if self.executable is not None
                     else os.environ.get("FLUIDSYNTH_EXE") or "fluidsynth")
        resolved = shutil.which(requested)
        if resolved is None:
            raise FileNotFoundError(
                "FluidSynth is not installed or executable. Install it separately, "
                "then add it to PATH or pass its executable path."
            )
        return Path(resolved).resolve()

    def render(self, request: RenderRequest) -> RenderResult:
        from tunemoves.core.freeze import FROZEN

        from tunemoves.core.mix_routing import StereoStrip, master_gain_points, mix_buses

        if (master_gain_points(request.project)
                or any(StereoStrip.from_track(track).balance_keyframes for track in request.project.tracks)
                or any(bus.balance or bus.balance_keyframes for bus in mix_buses(request.project).values())):
            raise ValueError("Mix automation requires assigned-track stereo rendering.")

        if any(item.enabled for track in request.project.tracks for item in StereoStrip.from_track(track).inserts):
            raise ValueError("Enabled inserts require assigned-track stereo rendering.")
        if any(send.enabled for track in request.project.tracks for send in StereoStrip.from_track(track).sends):
            raise ValueError("Enabled auxiliary sends require assigned-track stereo rendering.")
        if any(FROZEN in track.metadata for track in request.project.tracks):
            raise ValueError("Use the assigned-track renderer for projects with frozen instruments.")
        require_int(request.sample_rate, "sample_rate", 8_000, 96_000)
        if (isinstance(request.timeout_seconds, bool)
                or not isinstance(request.timeout_seconds, (int, float))
                or not math.isfinite(request.timeout_seconds) or request.timeout_seconds <= 0):
            raise ValueError("Render timeout must be finite and positive.")
        if type(request.overwrite) is not bool:
            raise ValueError("overwrite must be a boolean.")
        destination = Path(request.destination).absolute()
        soundfont = Path(request.soundfont).resolve()
        if destination.suffix.lower() != ".wav":
            raise ValueError("The initial FluidSynth renderer exports .wav files only.")
        if destination.is_symlink():
            raise ValueError("Refusing a symbolic-link render destination.")
        if destination.resolve() == soundfont:
            raise ValueError("Render output must not replace the input SoundFont.")
        if destination.exists() and not request.overwrite:
            raise FileExistsError(f"Render already exists: {destination}. Use overwrite=True to replace it.")
        if not soundfont.is_file() or soundfont.stat().st_size == 0:
            raise FileNotFoundError(f"Select an existing non-empty SoundFont file: {soundfont}")
        executable = self._resolve_executable()
        # Freeze a detached validated revision before exporting or starting a worker.
        project = Project.from_dict(request.project.to_dict())
        if not any(event.message["type"] == "note_on" and event.message.get("velocity", 64) > 0
                   for track in project.tracks for event in track.events if not event.is_meta):
            raise ValueError("The project has no note-on events to render through a SoundFont.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        scratch = TemporaryDirectory(dir=destination.parent, prefix="tm-render-")
        with scratch as folder:
            directory = Path(folder)
            midi_path = directory / "performance.mid"
            output = directory / "render.wav"
            config = directory / "fluidsynth.conf"
            config.write_text("# TuneMoves supplies this job's settings explicitly.\n", encoding="utf-8")
            export_midi(project, midi_path, text_encoding="utf-8")
            command = [
                str(executable), "-ni", "-f", str(config),
                "-F", str(output), "-T", "wav", "-O", "s16", "-E", "little",
                "-r", str(request.sample_rate), "-L", "1",
                "-o", "player.timing-source=sample", str(soundfont), str(midi_path),
            ]
            result = run_process(
                command, cwd=directory, env=scratch.environment(),
                timeout_seconds=request.timeout_seconds,
            )
            if result.returncode:
                raise RenderError(f"FluidSynth exited with code {result.returncode}.\n{result.output_tail}")
            frames, channels = _validate_wave(output, request.sample_rate)
            _publish(output, destination, request.overwrite)
        return RenderResult(destination, request.sample_rate, frames, channels, "fluidsynth")
