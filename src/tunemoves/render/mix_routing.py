"""One-level, bounded stereo submixes. No intermediate PCM quantization."""
from array import array
from bisect import bisect_right
from collections import defaultdict
from contextlib import ExitStack
import sys
import wave

from tunemoves.core.mix_routing import master_gain_points

from .arrangement import AudioMixer
from .fluidsynth import RenderError
from .inserts import InsertChain
from .stereo_wav import StereoWriter


class SampleCurve:
    def __init__(self, points, clock, rate, initial, value):
        samples = {0: initial}
        for point in points:
            # A later tick wins when two ticks round to one output sample.
            samples[clock.to_samples(point.tick, rate)] = value(point)
        self.times = tuple(samples)
        self.values = tuple(samples.values())

    def block(self, start, count):
        i = bisect_right(self.times, start) - 1
        stop = start + count
        while start < stop:
            level = self.values[i]
            if i + 1 == len(self.times):
                yield from (level for _ in range(stop - start))
                break
            left, right = self.times[i:i + 2]
            slope = (self.values[i + 1] - level) / (right - left)
            end = min(stop, right)
            for sample in range(start, end):
                yield level + (sample - left) * slope
            start = end
            i += 1


class GainCurve(SampleCurve):
    def __init__(self, points, clock, rate, gain_db=0):
        super().__init__(points, clock, rate, 10 ** (gain_db / 20),
                         lambda point: 10 ** ((gain_db + point.gain_db) / 20))


def _balance(value):
    return 1 - max(0, value), 1 + min(0, value)


def _balance_curve(strip, clock, rate):
    if strip.balance_keyframes:
        return SampleCurve(strip.balance_keyframes, clock, rate, strip.balance, lambda p: p.balance)
    return None


def _add(total, data, envelope, balance=0, *, automated=None, stem=None):
    left, right = _balance(balance)
    for i, gain in enumerate(envelope):
        if automated is not None:
            left, right = _balance(next(automated))
        j = i * 2
        a, b = data[j] * (gain * left), data[j + 1] * (gain * right)
        total[j] += a
        total[j + 1] += b
        if stem is not None:
            stem[j], stem[j + 1] = a, b


def mix_stereo(project, receipts, placements, strips, buses, destination, rate, frames,
               master_gain_db, cancel, *, window=None, stems=None, encoding="pcm16", resampler="linear",
               dynamics=None, master_chain=()):
    """Sum track strips into group buses or directly into the master."""
    clock = project.tempo_map
    by_track = defaultdict(list)
    for clip in placements:
        by_track[clip.track_id].append(clip)
    clip_items = dict(by_track)
    instrument_items = {r.track_id: r for r in receipts}
    active = set(clip_items) | set(instrument_items)
    source_tracks = [track.id for track in project.tracks if track.id in active]
    active_sends = {
        tid: [(send, GainCurve(send.keyframes, clock, rate, send.gain_db)) for send in strips[tid].sends
              if send.enabled and not buses[send.bus_id].mute]
        for tid in source_tracks
    }
    bus_ids = dict.fromkeys(strips[tid].bus_id for tid in source_tracks
                            if strips[tid].bus_id is not None and not buses[strips[tid].bus_id].mute)
    bus_ids.update(dict.fromkeys(send.bus_id for rows in active_sends.values() for send, _ in rows))
    bus_curves = {bid: GainCurve(buses[bid].keyframes, clock, rate, buses[bid].gain_db) for bid in bus_ids}
    strip_curves = {
        track_id: GainCurve(strips[track_id].keyframes, clock, rate,
                           instrument_items[track_id].gain_db if track_id in instrument_items
                           else clip_items[track_id][0].gain_db)
        for track_id in source_tracks
    }
    track_balance = {tid: _balance_curve(strips[tid], clock, rate) for tid in source_tracks}
    bus_balance = {bid: _balance_curve(buses[bid], clock, rate) for bid in bus_ids}
    track_fx = {tid: InsertChain(strips[tid].inserts, rate) for tid in source_tracks}
    bus_fx = {bid: InsertChain(buses[bid].inserts, rate) for bid in bus_curves}
    master_fx = InsertChain(master_chain, rate)
    master_enabled = any(item.enabled for item in master_chain)
    needs_preroll = any(chain.stateful for chain in (*track_fx.values(), *bus_fx.values(), master_fx))
    scale = 10 ** (master_gain_db / 20)
    master_points = master_gain_points(project)
    master_curve = GainCurve(master_points, clock, rate, master_gain_db) if master_points else None
    with ExitStack() as stack:
        audio = AudioMixer(placements, rate, stack, 0, cancel, resampler=resampler)
        readers = {tid: stack.enter_context(wave.open(str(r.path), "rb"))
                   for tid, r in instrument_items.items()}
        stream = stack.enter_context(destination.open("xb"))
        first, end = window or (0, frames)
        writer = StereoWriter(stream, encoding, rate, end - first)
        processing_start = 0 if needs_preroll else first
        for reader in readers.values():
            if processing_start:
                reader.setpos(processing_start)
        for start in range(processing_start, end, 8192):
            cancel()
            count = min(8192, end - start)
            offset = 2 * max(0, first - start)
            capture = stems is not None and offset < 2 * count
            master_levels = tuple(master_curve.block(start, count)) if master_curve else None

            def write_stem(kind, key, signal):
                if master_levels is None:
                    stems.write(kind, key, signal[offset:], gain=scale)
                else:
                    stems.write(kind, key, (signal[i] * master_levels[i // 2]
                                            for i in range(offset, len(signal))))

            master = array("d", [0]) * (2 * count)
            group = {bid: array("d", [0]) * (2 * count) for bid in bus_curves}
            for tid in source_tracks:
                cancel()
                if tid in readers:
                    data = array("h", readers[tid].readframes(count))
                    if sys.byteorder != "little":
                        data.byteswap()
                    if len(data) != count * 2:
                        raise RenderError("Cached PCM changed or truncated during stereo routing.")
                else:
                    data = array("d", [0]) * (2 * count)
                    audio.add_block(data, start, count, placements=clip_items[tid], track_gain=False)
                chain = track_fx[tid]
                if chain.stages:
                    if data.typecode != "d":
                        data = array("d", data)
                    chain.apply(data)
                strip = strips[tid]
                balance = track_balance[tid]
                target = master if strip.bus_id is None else group.get(strip.bus_id)
                if target is not None:
                    stem = array("d", [0]) * (2 * count) if capture and strip.bus_id is None else None
                    _add(target, data, strip_curves[tid].block(start, count), strip.balance,
                         automated=balance.block(start, count) if balance else None, stem=stem)
                    if stem is not None:
                        write_stem("track", tid, stem)
                post = None
                for send, curve in active_sends[tid]:
                    if send.tap == "post" and post is None:
                        post = array("d", [0.0]) * (2 * count)
                        _add(post, data, strip_curves[tid].block(start, count), strip.balance,
                             automated=balance.block(start, count) if balance else None)
                    signal = post if send.tap == "post" else data
                    _add(group[send.bus_id], signal, curve.block(start, count))
            for bid, data in group.items():
                bus_fx[bid].apply(data)
                stem = array("d", [0]) * (2 * count) if capture else None
                balance = bus_balance[bid]
                _add(master, data, bus_curves[bid].block(start, count), buses[bid].balance,
                     automated=balance.block(start, count) if balance else None, stem=stem)
                if stem is not None:
                    write_stem("bus", bid, stem)
            # The export trim feeds the rack so a final limiter is not undone
            # by a later gain stage. The stems remain pre-rack contributions.
            output_gain = scale
            if master_levels is not None:
                for index, level in enumerate(master_levels):
                    master[2 * index] *= level
                    master[2 * index + 1] *= level
                output_gain = 1.0
            if master_enabled:
                if master_levels is None:
                    for index in range(len(master)):
                        master[index] *= scale
                before = master[offset:] if capture else None
                master_fx.apply(master)
                if before is not None:
                    delta = (value - dry for value, dry in zip(master[offset:], before, strict=True))
                    stems.write("master_delta", "master", delta)
                output_gain = 1.0
            # Process earlier samples to build effect state, but do not publish
            # them or count any clipping outside the requested section.
            if offset < len(master):
                writer.write(master[offset:] if offset else master, gain=output_gain)
        audio.verify()
        if dynamics is not None:
            for label, chains in (("tracks", track_fx), ("buses", bus_fx)):
                stats = {key: row for key, chain in chains.items() if (row := chain.dynamics())}
                if stats:
                    dynamics[label] = stats
            master_stats = master_fx.dynamics()
            if master_stats:
                dynamics["master"] = master_stats
            if dynamics:
                dynamics["scope"] = "rendered signal and any preceding effect history"
        return writer.finish()
