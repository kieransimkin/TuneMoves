"""Short read-only comparison over the current stereo render, never a live monitor."""
from array import array
from contextlib import ExitStack
from io import BytesIO
from uuid import uuid4
import sys
import wave

from tunemoves.core.arrangement import AudioAsset, AudioClip
from .arrangement import AudioMixer, PlacedClip
from .project import ProjectRenderResult

PREVIEW_SECONDS = 6


def usable_backing(project, result):
    return (isinstance(result, ProjectRenderResult)
            and (result.project_id, result.project_revision) == (project.id, project.revision)
            and result.spatial is None and result.section_range is None and result.channels == 2
            and result.wav_encoding in ("pcm16", "pcm24", "float32"))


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
