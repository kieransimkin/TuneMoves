"""Short read-only comparison over the current stereo render, never a live monitor."""
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from io import BytesIO
from uuid import uuid4
import sys
import wave

from tunemoves.core.arrangement import AudioAsset, AudioClip
from tunemoves.core.timing import require_int
from tunemoves.core.wave_source import open_source
from tunemoves.instruments.soundfont import file_sha256
from .arrangement import AudioMixer, PlacedClip
from .project import ProjectRenderResult

PREVIEW_SECONDS = 6
MAX_CUE_SECONDS = 30
MAX_PUNCH_LEAD_SECONDS = 4
PUNCH_TAIL_SECONDS = Fraction(1, 2)


def usable_backing(project, result):
    return (isinstance(result, ProjectRenderResult)
            and (result.project_id, result.project_revision) == (project.id, project.revision)
            and result.spatial is None and result.section_range is None and result.channels == 2
            and result.wav_encoding in ("pcm16", "pcm24", "float32"))


@dataclass(frozen=True)
class BackingCue:
    start_frame: int
    rate: int
    frames: int
    pcm: bytes
    punch: tuple[Fraction, Fraction] | None = None

    @property
    def seconds(self):
        return Fraction(self.start_frame, self.rate)


def prepare_backing_cue(project, result, tick, seconds, *, check=lambda: None):
    """Snapshot a verified PCM16 stereo range before opening either audio device."""
    rate = backing_rate(project, result)
    require_int(tick, "backing start tick", 0, 2**53 - 1)
    require_int(seconds, "backed recording time limit", 1, MAX_CUE_SECONDS)
    first = project.tempo_map.to_samples(tick, rate)
    frames = min(result.frames - first, seconds * rate)
    if frames <= 0:
        raise ValueError("Choose a starting section or tick inside the backing mix.")
    return read_cue(result, first, frames, check=check)


def prepare_punch_cue(project, result, section, lead_seconds, *, check=lambda: None):
    """Snapshot the lead-in, full section, and a short tail for input delay."""
    rate = backing_rate(project, result)
    require_int(lead_seconds, "punch pre-roll", 0, MAX_PUNCH_LEAD_SECONDS)
    clock = project.tempo_map
    window = tuple(clock.seconds_fraction(tick) for tick in (section.start_tick, section.end_tick))
    first = max(0, round((window[0] - lead_seconds) * rate))
    if ceil(window[1] * rate) > result.frames:
        raise ValueError("The backing must cover the complete punch section.")
    frames = ceil((window[1] + PUNCH_TAIL_SECONDS) * rate) - first
    if frames > MAX_CUE_SECONDS * rate:
        raise ValueError("Punch playback is limited to 30 seconds including pre-roll and tail.")
    return read_cue(result, first, frames, check=check, punch=window)


def backing_rate(project, result):
    if not usable_backing(project, result) or result.wav_encoding != "pcm16":
        raise ValueError("Render a current full stereo PCM16 preview before recording with playback.")
    if result.sample_rate > 96_000:
        raise ValueError("Backed recording requires a stereo preview at 96 kHz or below.")
    return result.sample_rate


def read_cue(result, first, frames, *, check, punch=None):
    rate = result.sample_rate
    backing = AudioAsset(str(uuid4()), str(result.path.resolve()), result.sha256, rate, 2, result.frames)
    path = backing.verify(check=check)
    values = array("h")
    with open_source(path) as source:
        backing.match_source(source)
        available = min(frames, backing.frames - first)
        for offset in range(0, available, 4096):
            check()
            values.extend(source.mixer_samples(first + offset, min(4096, available - offset)))
        if available < frames:
            values.extend(array("h", [0]) * ((frames - available) * 2))
    if file_sha256(path, check=check) != backing.sha256:
        raise ValueError("Backing mix changed while preparing playback. Render it again.")
    # QAudioSink consumes native-endian Int16, unlike a WAV file.
    return BackingCue(first, rate, frames, values.tobytes(), punch)


def audition_overdub(project, result, take, clip, *, with_take=True, check=lambda: None):
    """Start one second before the proposed placement, capped to a six-second WAV."""
    if not usable_backing(project, result):
        raise ValueError("Render a current full stereo mix before reviewing against it.")
    clock = project.tempo_map
    rate = result.sample_rate
    clip.validate(take)
    placement = clip.start_sample_at(clock, rate)
    if placement >= result.frames:
        raise ValueError("The proposed take begins after the end of this backing mix.")
    backing = AudioAsset(str(uuid4()), str(result.path.resolve()), result.sha256, rate,
                         result.channels, result.frames, encoding=result.wav_encoding)
    backing_clip = AudioClip(str(uuid4()), backing.id, 0, 0, backing.frames)
    backing_item = PlacedClip("backing", backing, backing_clip, 0, backing.frames, 0)
    take_item = PlacedClip("take", take, clip, placement, clip.end_sample(clock, take, rate), 0)
    placements = [backing_item, take_item] if with_take else [backing_item]
    first = max(0, placement - rate)
    frames = min(rate * PREVIEW_SECONDS, max(backing.frames, take_item.end) - first)
    pcm = array("h")
    with ExitStack() as stack:
        mixer = AudioMixer(placements, rate, stack, 0, check)
        for position in range(0, frames, 4096):
            check()
            count = min(4096, frames - position)
            block = [0.0] * (count * 2)
            mixer.add_block(block, first + position, count)
            # Keep the backing at the same level on both A/B buttons.
            pcm.extend(max(-32768, min(32767, round(value * .5))) for value in block)
        mixer.verify()
    if sys.byteorder != "little":
        pcm.byteswap()
    output = BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((2, 2, rate, frames, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    return output.getvalue()
