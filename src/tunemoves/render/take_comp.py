"""Audition a short dry selection with the same source trims and edge fades."""
from array import array
from contextlib import ExitStack
from io import BytesIO
import sys
import wave

from .arrangement import AudioMixer, PlacedClip


def audition_take(project, candidate, edge_ms, *, check=lambda: None):
    rate = candidate.asset.sample_rate
    clip = candidate.clip(project.tempo_map, edge_ms)
    frames = min(6 * rate, clip.frames)
    placement = PlacedClip(candidate.track_id, candidate.asset, clip, 0, clip.frames, 0)
    pcm = array("h")
    with ExitStack() as stack:
        mixer = AudioMixer([placement], rate, stack, 0, check)
        for first in range(0, frames, 4096):
            check()
            count = min(4096, frames - first)
            block = [0.0] * (count * 2)
            mixer.add_block(block, first, count)
            pcm.extend(max(-32768, min(32767, round(value))) for value in block)
        mixer.verify()
    if sys.byteorder != "little":
        pcm.byteswap()
    payload = BytesIO()
    with wave.open(payload, "wb") as output:
        output.setparams((2, 2, rate, frames, "NONE", "not compressed"))
        output.writeframes(pcm.tobytes())
    return payload.getvalue()
