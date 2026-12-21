"""Bounded PCM16 capture drafts and exclusive publication of reviewed WAV takes."""
from __future__ import annotations

from array import array
from dataclasses import replace
from fractions import Fraction
from math import ceil
from pathlib import Path
import shutil
import sys
from uuid import uuid4
import wave

from tunemoves.core.arrangement import AudioAsset, AudioClip, SampleAnchor, inspect_audio
from tunemoves.core.timing import require_int
from tunemoves.platform.temporary import TemporaryDirectory
from tunemoves.platform.files import publish_staged_file

MAX_SECONDS = 600
MIN_HEADROOM = 32 * 1024 * 1024
MAX_ADJUST_US = 2_000_000


class PcmDraft:
    """Stage capture next to the chosen output, not in the system audio cache."""

    def __init__(self, destination, *, rate, channels, seconds=MAX_SECONDS):
        self.rate = require_int(rate, "capture sample rate", 8000, 96000)
        self.channels = require_int(channels, "capture channels", 1, 2)
        self.max_frames = self.rate * require_int(seconds, "capture duration", 1, MAX_SECONDS)
        self.frame_bytes = self.channels * 2
        path = Path(destination).expanduser().absolute()
        if not path.parent.is_dir() or path.suffix.lower() != ".wav":
            raise ValueError("Choose a new .wav file in an existing folder.")
        self.destination = path.parent.resolve() / path.name
        if self.destination.exists() or self.destination.is_symlink():
            raise FileExistsError("Choose a new WAV name; recording does not overwrite files.")
        if shutil.disk_usage(self.destination.parent).free < self.max_frames * self.frame_bytes + MIN_HEADROOM:
            raise OSError("Not enough space for this take. Choose a larger volume or a shorter recording.")
        self.owner = TemporaryDirectory(dir=self.destination.parent, prefix="tm-record-")
        self.path = self.owner.path / "review.wav"
        self.frames = 0
        self.peak = 0
        self.trailing = b""
        self.writer = None
        self.finished = False
        self.asset: AudioAsset | None = None
        try:
            self.writer = wave.open(str(self.path), "wb")
            self.writer.setparams((self.channels, 2, self.rate, 0, "NONE", "not compressed"))
        except BaseException:
            self.discard()
            raise

    def append(self, data: bytes):
        """Write whole sample frames and return whether the duration cap was reached."""
        if self.finished or self.writer is None:
            raise RuntimeError("The audio draft is already closed.")
        data = self.trailing + data
        headroom = (self.max_frames - self.frames) * self.frame_bytes
        size = min(len(data) - len(data) % self.frame_bytes, headroom)
        self.trailing = data[size:] if size < headroom else b""
        if size:
            block = data[:size]
            values = array("h", block)
            # Qt delivers native-endian PCM; WAV data is always little-endian.
            if sys.byteorder != "little":
                values.byteswap()
                little_endian = values.tobytes()
                values.byteswap()
            else:
                little_endian = block
            self.peak = max(self.peak, abs(min(values)), abs(max(values)))
            self.writer.writeframesraw(little_endian)
            self.frames += size // self.frame_bytes
        return self.frames >= self.max_frames

    def set_destination(self, destination):
        if self.asset is not None:
            raise ValueError("This WAV has already been saved.")
        path = Path(destination).expanduser().absolute()
        if path.parent.resolve() != self.destination.parent or path.suffix.lower() != ".wav":
            raise ValueError("Choose a new WAV name in the same folder as the draft.")
        target = self.destination.parent / path.name
        if target.exists() or target.is_symlink():
            raise FileExistsError("Choose a new WAV name; recording does not overwrite files.")
        self.destination = target

    def finish(self):
        if self.writer is not None:
            writer, self.writer = self.writer, None
            writer.close()
        self.trailing = b""
        self.finished = True
        if self.frames == 0:
            raise ValueError("No complete audio frames were captured.")
        return self.path

    def publish(self) -> AudioAsset:
        if self.asset is not None:
            return self.asset
        if not self.finished or self.frames == 0:
            raise ValueError("Stop and review a nonempty take before saving.")
        take = inspect_audio(self.path, expected_encoding="pcm16")
        if (take.sample_rate, take.channels, take.frames) != (self.rate, self.channels, self.frames):
            raise ValueError("The recorded WAV does not match the captured audio.")
        publish_staged_file(self.path, self.destination, overwrite=False)
        self.asset = replace(take, path=str(self.destination))
        return self.asset

    def discard(self):
        try:
            if self.writer is not None:
                writer, self.writer = self.writer, None
                writer.close()
        finally:
            self.finished = True
            self.owner.cleanup()


def aligned_clip(project, asset, tick, label, offset_us, *, anchor_seconds=None, window=None):
    """Round placement once on the source sample clock; trim only what precedes project zero."""
    tick = require_int(tick, "recording start tick", 0, 2**53 - 1)
    offset_us = require_int(offset_us, "recording offset in microseconds", -MAX_ADJUST_US, MAX_ADJUST_US)
    clock = project.tempo_map
    origin = clock.seconds_fraction(tick) if anchor_seconds is None else anchor_seconds
    if not isinstance(origin, Fraction):
        raise ValueError("A capture-clock anchor must use exact fractional seconds.")
    seconds = origin + Fraction(offset_us, 1_000_000)
    frame = round(seconds * asset.sample_rate)
    source_start = max(0, -frame)
    source_end = asset.frames
    if window is not None:
        first, last = window
        if not isinstance(first, Fraction) or not isinstance(last, Fraction) or not 0 <= first < last:
            raise ValueError("Punch placement needs an increasing time window.")
        # Keep exactly the source frames whose onsets fall inside [first, last).
        source_start = max(source_start, ceil(first * asset.sample_rate) - frame)
        source_end = min(source_end, ceil(last * asset.sample_rate) - frame)
    if source_start >= source_end:
        raise ValueError("No recorded samples fall inside the punch window." if window is not None else
                         "The offset would put the entire take before project zero.")
    anchor = SampleAnchor(frame + source_start, asset.sample_rate)
    clip = AudioClip(str(uuid4()), asset.id, clock.to_tick(anchor.seconds), source_start, source_end,
                     label=label, sample_anchor=anchor)
    if clip.end_seconds(clock, asset) > 604800:
        raise ValueError("The audio clip must end within seven days of project time.")
    return clip


def recording_command(asset: AudioAsset, start_tick: int, name: str, *, project=None, offset_us=0,
                      anchor_seconds=None, window=None):
    tick = require_int(start_tick, "recording start tick", 0, 2**53 - 1)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 128:
        raise ValueError("Choose a recording name of 1–128 characters.")
    if project is None:
        if offset_us or anchor_seconds is not None or window is not None:
            raise ValueError("An offset requires sample-locked placement against a project.")
        clip = AudioClip(str(uuid4()), asset.id, tick, 0, asset.frames, label=name.strip())
    else:
        clip = aligned_clip(project, asset, tick, name.strip(), offset_us, anchor_seconds=anchor_seconds, window=window)
    return {"type": "import_recorded_audio", "track_id": str(uuid4()), "name": name.strip(),
            "asset": asset.to_dict(), "clip": clip.to_dict()}
