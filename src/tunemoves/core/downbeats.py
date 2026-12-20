"""Review source-bound downbeat estimates against the authored meter."""
from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import groupby

from .meter import MeterMap
from .timing import require_int

MATCH_SECONDS = Fraction(6, 100)
MAX_BAR = 1_000_000


def matched_beat(beats, sample, rate):
    index = bisect_left(beats, sample)
    nearest = sorted((abs(beats[i] - sample), i) for i in (index - 1, index) if 0 <= i < len(beats))
    if (not nearest or nearest[0][0] > rate * MATCH_SECONDS
            or len(nearest) == 2 and nearest[0][0] == nearest[1][0]):
        return None
    return nearest[0][1]


def anchor_choices(beats, downbeats, source_start, source_end, rate):
    """Return unambiguous (beat index, detector sample) anchors within the trim."""
    hits = {}
    right = bisect_left(beats, source_end)
    for sample in downbeats:
        if source_start <= sample < source_end:
            index = matched_beat(beats, sample, rate)
            if index is not None and right - index >= 3 and beats[index] >= source_start:
                hits.setdefault(index, []).append(sample)
    return {index: values[0] for index, values in hits.items() if len(values) == 1}



def _reported_bar_groups(clip, asset, samples, estimates, denominator):
    """Extract only complete bar groups between unambiguous report events."""
    from .beat_grid import MAX_EVENTS

    if type(denominator) is not int or denominator not in (2, 4, 8, 16):
        raise ValueError("Choose the detector beat unit explicitly: half, quarter, eighth or sixteenth.")
    if not isinstance(estimates, list) or not 4 <= len(estimates) <= MAX_EVENTS:
        raise ValueError("A meter suggestion needs at least four reported downbeats after the chosen anchor.")
    for sample in estimates:
        require_int(sample, "reported downbeat sample", clip.source_start, clip.source_end - 1)
    if any(a >= b for a, b in zip(estimates, estimates[1:])):
        raise ValueError("Reported downbeats must increase strictly.")
    positions = [matched_beat(samples, sample, asset.sample_rate) for sample in estimates]
    if positions[0] != 0 or any(pos is None for pos in positions):
        raise ValueError("Cannot suggest a meter: one or more downbeats do not match the candidate grid.")
    return [b - a for a, b in zip(positions, positions[1:])], len(samples) - 1 - positions[-1]


def suggest_constant_meter(clip, asset, samples, estimates, denominator):
    """Require recurring, unambiguous model downbeat groups; never guess the beat unit."""
    from .timing import MeterChange

    spans, _ = _reported_bar_groups(clip, asset, samples, estimates, denominator)
    if len(set(spans)) != 1 or not 2 <= spans[0] <= 16:
        raise ValueError("Cannot suggest a constant meter: reported downbeats do not form equal groups "
                         "of 2 to 16 beats. Keep or author a meter map instead.")
    return MeterChange(0, spans[0], denominator), len(spans)


def suggest_changing_meter(project, clip, asset, samples, estimates, denominator, anchor_bar):
    """Propose runs of complete bars without smoothing, filling or guessing outliers."""
    from .timing import MeterChange

    require_int(anchor_bar, "score bar", 1, MAX_BAR)
    spans, trailing_beats = _reported_bar_groups(clip, asset, samples, estimates, denominator)
    runs = [(count, sum(1 for _ in group)) for count, group in groupby(spans)]
    if len(runs) > 64 or any(not 2 <= count <= 16 for count, _ in runs):
        raise ValueError("A mixed-meter suggestion supports at most 64 runs of 2 to 16 beats per bar.")
    if any(bars < 3 for _, bars in runs):
        raise ValueError("Every suggested meter run needs at least three complete bars. "
                         "A short or isolated change needs manual review.")
    if trailing_beats >= runs[-1][0]:
        raise ValueError("The grid continues for a full bar after its last reported downbeat. "
                         "Trim or review the unmatched ending before suggesting mixed meter.")
    unit = Fraction(4 * project.ticks_per_beat, denominator)
    cursor = unit * (anchor_bar - 1) * runs[0][0]
    if cursor.denominator != 1:
        raise ValueError("The suggested anchor bar falls between MIDI ticks.")
    meter, segments = [], []
    bar = anchor_bar
    for index, (count, length) in enumerate(runs):
        if cursor.denominator != 1:
            raise ValueError("A proposed time-signature boundary falls between MIDI ticks.")
        tick = int(cursor) if index else 0
        meter.append(MeterChange(tick, count, denominator))
        segments.append({"start_bar": bar if index else 1, "start_tick": tick,
                         "first_evidence_bar": bar, "complete_groups": length,
                         "numerator": count, "denominator": denominator})
        cursor += count * length * unit
        bar += length
    summary = {"segments": segments, "complete_groups": len(spans), "replaces_entire_meter_map": True}
    return meter, summary


def review_downbeats(project, clip, asset, samples, quarter, bar, estimates, *, ticks=None, meter=None):
    from .beat_grid import MAX_EVENTS

    require_int(bar, "score bar", 1, MAX_BAR)
    meter = meter or MeterMap(project.meter_changes, project.ticks_per_beat)
    ppq = project.ticks_per_beat
    if ticks is None:
        if meter.quarter_at_bar(bar, ppq) != quarter:
            raise ValueError("The selected quarter no longer starts the reviewed score bar.")
        ticks = [(quarter + index) * ppq for index in range(len(samples))]
    elif ticks[0] != meter.bar_start(bar):
        raise ValueError("The first notated beat does not start the reviewed score bar.")
    if not isinstance(estimates, list) or not 1 <= len(estimates) <= MAX_EVENTS:
        raise ValueError("A downbeat review requires bounded source event evidence.")
    for sample in estimates:
        require_int(sample, "reported downbeat sample", clip.source_start, clip.source_end - 1)
    if any(a >= b for a, b in zip(estimates, estimates[1:])):
        raise ValueError("Reported downbeats must increase strictly.")
    margin = asset.sample_rate * MATCH_SECONDS
    if estimates[0] < samples[0] - margin or estimates[-1] > samples[-1] + margin:
        raise ValueError("Reported downbeats must be within the reviewed beat span.")
    hits = [matched_beat(samples, sample, asset.sample_rate) for sample in estimates]
    if hits[0] != 0 or hits.count(0) != 1:
        raise ValueError("The first selected beat must match one unambiguous reported downbeat.")
    unique = {index for index in hits if index is not None}
    downbeats_per_event = {}
    for index in hits:
        downbeats_per_event[index] = downbeats_per_event.get(index, 0) + 1
    aligned = 0
    off_bar = 0
    for index in unique:
        if downbeats_per_event[index] != 1:
            continue
        position = meter.position(ticks[index])
        if position.beat == 1 and position.beat_fraction == 0:
            aligned += 1
        else:
            off_bar += 1
    last_bar = meter.position(ticks[-1]).bar
    return {
        "anchor_bar": bar,
        "anchor_downbeat_source_sample": estimates[0],
        "anchor_delta_samples": estimates[0] - samples[0],
        "reported_downbeats": len(estimates),
        "aligned_bar_starts": aligned,
        "off_bar_estimates": off_bar,
        "unmatched_estimates": len(estimates) - aligned - off_bar,
        "authored_bar_starts_without_match": last_bar - bar + 1 - aligned,
    }


def estimates_for_span(estimates, samples, clip, rate):
    margin = rate * MATCH_SECONDS
    first = bisect_left(estimates, max(clip.source_start, samples[0] - margin))
    end = min(bisect_left(estimates, clip.source_end), bisect_right(estimates, samples[-1] + margin))
    return list(estimates[first:end])
