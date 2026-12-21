"""Short read-only comparison over the current stereo render, never a live monitor."""
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
from fractions import Fraction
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

    @property
    def seconds(self):
        return Fraction(self.start_frame, self.rate)


def prepare_backing_cue(project, result, tick, seconds, *, check=lambda: None):
    """Snapshot a verified PCM16 stereo range before opening either audio device."""
    if not usable_backing(project, result) or result.wav_encoding != "pcm16":
        raise ValueError("Render a current full stereo PCM16 preview before recording with playback.")
    require_int(tick, "backing start tick", 0, 2**53 - 1)
    require_int(seconds, "backed recording time limit", 1, MAX_CUE_SECONDS)
    rate = result.sample_rate
    if rate > 96_000:
        raise ValueError("Backed recording requires a stereo preview at 96 kHz or below.")
    first = project.tempo_map.to_samples(tick, rate)
    frames = min(result.frames - first, seconds * rate)
    if frames <= 0:
        raise ValueError("Choose a starting section or tick inside the backing mix.")
    backing = AudioAsset(str(uuid4()), str(result.path.resolve()), result.sha256, rate, 2, result.frames)
    path = backing.verify(check=check)
    values = array("h")
    with open_source(path) as source:
        backing.match_source(source)
        for offset in range(0, frames, 4096):
            check()
            values.extend(source.mixer_samples(first + offset, min(4096, frames - offset)))
    if file_sha256(path, check=check) != backing.sha256:
        raise ValueError("Backing mix changed while preparing playback. Render it again.")
    # QAudioSink consumes native-endian Int16, unlike a WAV file.
    return BackingCue(first, rate, frames, values.tobytes())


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
