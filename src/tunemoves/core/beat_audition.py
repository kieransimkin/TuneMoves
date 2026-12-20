"""Build a short reference WAV with optional sample-synchronous quarter clicks."""
from array import array
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
import math
import sys
import wave

from .beat_grid import locked_clip, plan_review
from .meter import MeterMap
from .timing import TempoMap, require_int
from .wave_source import open_source

BEFORE_SECONDS = 2
AFTER_SECONDS = 6
MAX_CLICKS = 256
MODES = {"source", "current", "proposed"}


@dataclass(frozen=True, slots=True)
class BeatAudition:
    wav: bytes
    sample_rate: int
    first_source_sample: int
    frames: int
    click_samples: tuple[int, ...]
    accented_samples: tuple[int, ...] = ()


def _click_positions(tempo, ppq, start, rate, frames, check):
    # to_tick rounds to the nearest PPQ tick. Back up one quarter before
    # filtering to avoid losing a click at the exact window boundary.
    quarter = max(0, tempo.to_tick(start) // ppq - 1)
    positions = []
    while True:
        check()
        sample = round((tempo.seconds_fraction(quarter * ppq) - start) * rate)
        if sample >= frames:
            break
        if sample >= 0:
            positions.append(sample)
            if len(positions) > MAX_CLICKS:
                raise ValueError("The project grid is too dense to audition in this window.")
        quarter += 1
    return tuple(positions)


def _meter_click_positions(tempo, meter, start, rate, frames, check, *, grouped=False):
    half_sample = Fraction(1, 2 * rate)
    left = tempo.tick_fraction(max(0, start - half_sample))
    right = tempo.tick_fraction(start + Fraction(frames, rate))
    positions = {}
    beats = meter.group_beats if grouped else meter.beats
    for index, (tick, accent) in enumerate(beats(left, right)):
        check()
        if index >= MAX_CLICKS:
            raise ValueError("The meter grid is too dense to audition in this window.")
        sample = round((tempo.seconds_fraction(tick) - start) * rate)
        if 0 <= sample < frames:
            positions[sample] = positions.get(sample, False) or accent
    return tuple(positions), tuple(sample for sample, accent in positions.items() if accent)


def render_audition(project, track_id, clip_id, event_sample, mode, command=None, *,
                    meter_clicks=False, grouped_clicks=False, check=lambda: None):
    """Render one bounded window; no playback, edits or files are created."""
    if mode not in MODES:
        raise ValueError("Choose source, current or proposed beat-grid audition.")
    clip, asset = locked_clip(project, track_id, clip_id)
    require_int(event_sample, "audition event sample", clip.source_start, clip.source_end - 1)
    rate, channels = asset.sample_rate, asset.channels
    first = max(clip.source_start, event_sample - BEFORE_SECONDS * rate)
    end = min(clip.source_end, event_sample + AFTER_SECONDS * rate)
    frames = end - first
    start = clip.sample_anchor.seconds + Fraction(first - clip.source_start, rate)
    positions = accents = ()
    if mode != "source":
        tempo = project.tempo_map
        meters = project.meter_changes
        if mode == "proposed":
            if (not command or command.get("track_id") != track_id or command.get("clip_id") != clip_id
                    or not command.get("source_samples") or command["source_samples"][0] != event_sample):
                raise ValueError("Review a valid proposal for this clip and event first.")
            changes, _, proposed_meters = plan_review(project, command)
            tempo = TempoMap(changes, project.ticks_per_beat)
            if proposed_meters is not None:
                meters = proposed_meters
        if meter_clicks or grouped_clicks:
            meter = MeterMap(meters, project.ticks_per_beat)
            positions, accents = _meter_click_positions(
                tempo, meter, start, rate, frames, check, grouped=grouped_clicks
            )
        else:
            positions = _click_positions(tempo, project.ticks_per_beat, start, rate, frames, check)

    check()
    path = asset.verify(check=check)
    # Use the same per-sample headroom, window and fades in all three modes.
    # The click is synthesized offline and mixed into the source clock;
    # playback does not rely on a GUI timer to schedule individual beats.
    click_width = max(1, round(.028 * rate))
    attack = max(1, round(.0015 * rate))
    fade = max(1, min(round(.004 * rate), frames // 2))
    pulse = [8500 * math.sin(2 * math.pi * 1450 * i / rate) *
             min(1, i / attack) * (1 - i / click_width) ** 2 for i in range(click_width)]
    accent_pulse = [10000 * math.sin(2 * math.pi * 1920 * i / rate) *
                    min(1, i / attack) * (1 - i / click_width) ** 2 for i in range(click_width)] if accents else pulse
    accent_set = frozenset(accents)
    click_index = 0
    pcm = array("h")
    with open_source(path) as reader:
        asset.match_source(reader)
        for offset in range(0, frames, 4096):
            check()
            count = min(4096, frames - offset)
            dry = reader.mixer_samples(first + offset, count)
            for index in range(count):
                frame = offset + index
                while click_index + 1 < len(positions) and positions[click_index + 1] <= frame:
                    click_index += 1
                age = frame - positions[click_index] if positions else -1
                click = 0
                if 0 <= age < click_width:
                    voice = accent_pulse if positions[click_index] in accent_set else pulse
                    click = voice[age]
                envelope = min(1, frame / fade, (frames - 1 - frame) / fade)
                for channel in range(channels):
                    sample = max(-32768, min(32767, dry[index * channels + channel]))
                    pcm.append(round((sample * .63 + click) * envelope))
    if sys.byteorder != "little":
        pcm.byteswap()
    check()
    output = BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((channels, 2, rate, frames, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    return BeatAudition(output.getvalue(), rate, first, frames, positions, accents)
