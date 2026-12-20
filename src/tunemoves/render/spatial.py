"""Native offline spatial PCM and experimental open ADM/BW64 object interchange.

The speaker renderer is a deterministic equal-power preview, not Dolby's
renderer. The ADM writer deliberately makes no Dolby profile/certification claim.
"""
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
import math
from pathlib import Path
import struct
import sys
import wave
from xml.etree import ElementTree as ET

from tunemoves.core.spatial import SpatialSettings, object_position
from .arrangement import AudioMixer
from .fluidsynth import RenderError

# WAVEFORMATEXTENSIBLE channel order follows ascending speaker mask bits.
# (label, WAVE bit, azimuth right-positive, elevation); LFE is never auto-fed.
FL = ('FL', 0x1, -30, 0)
FR = ('FR', 0x2, 30, 0)
FC = ('FC', 0x4, 0, 0)
LFE = ('LFE', 0x8, None, None)
BL = ('BL', 0x10, -150, 0)
BR = ('BR', 0x20, 150, 0)
SL = ('SL', 0x200, -90, 0)
SR = ('SR', 0x400, 90, 0)
TOP = (('TFL', 0x1000, -45, 45), ('TFR', 0x4000, 45, 45),
       ('TBL', 0x8000, -135, 45), ('TBR', 0x20000, 135, 45))
LAYOUTS = {'spatial-stereo': (FL, FR), '5.1': (FL, FR, FC, LFE, ('SL', 0x200, -110, 0), ('SR', 0x400, 110, 0)),
           '7.1': (FL, FR, FC, LFE, BL, BR, SL, SR),
           '7.1.4': (FL, FR, FC, LFE, BL, BR, SL, SR, *TOP)}
ADM_FORMATS = ('adm', 'adm-cartesian')
FORMATS = (*LAYOUTS, 'ambix', *ADM_FORMATS)
PCM_GUID = bytes.fromhex('0100000000001000800000aa00389b71')
MAX_CHANNELS = 128
MAX_ADM_BLOCKS = 100_000


def _ring(gains, ring, azimuth, scale):
    ring = sorted(ring)
    azimuth = (azimuth - ring[0][0]) % 360 + ring[0][0]
    for (a, ai), (b, bi) in zip(ring, ring[1:] + [(ring[0][0] + 360, ring[0][1])]):
        if a <= azimuth <= b:
            theta = (azimuth - a) / (b - a) * math.pi / 2
            gains[ai] += scale * math.cos(theta)
            gains[bi] += scale * math.sin(theta)
            return


def speaker_gains(layout, azimuth, elevation):
    if layout == 'ambix':  # ACN / SN3D, positive Y left
        az, el = math.radians(azimuth), math.radians(elevation)
        return (1.0, -math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el))
    speakers = LAYOUTS[layout]
    if layout == 'spatial-stereo':
        # Stereo projection, not HRTF/binaural monitoring.
        pan = math.sin(math.radians(azimuth)) * math.cos(math.radians(elevation))
        return (math.sqrt((1 - pan) / 2), math.sqrt((1 + pan) / 2))
    base = [(az, i) for i, (_, _, az, el) in enumerate(speakers) if el == 0]
    top = [(az, i) for i, (_, _, az, el) in enumerate(speakers) if el == 45]
    gains = [0.0] * len(speakers)
    theta = min(1, max(0, elevation / 45)) * math.pi / 2 if top else 0
    _ring(gains, base, azimuth, math.cos(theta))
    if top:
        _ring(gains, top, azimuth, math.sin(theta))
    return tuple(gains)


def _chunk(tag, data):
    return tag + struct.pack('<I', len(data)) + data + (b'\0' if len(data) % 2 else b'')


def _time(sample, rate):
    # ADM time format: hours:minutes:seconds.fraction, rounded to ns.
    ns = (sample * 1_000_000_000 + rate // 2) // rate
    seconds, fraction = divmod(ns, 1_000_000_000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:09d}'


def _sub(parent, name, value=None, **attrs):
    result = ET.SubElement(parent, name, attrs)
    if value is not None:
        result.text = str(value)
    return result


def _position_blocks(curve, frames, rate):
    # Static parts use one block; motion is sampled at most every 20 ms.
    points = [p for p, _ in curve.points if p < frames]
    points = sorted(set([0, *points, frames]))
    for start, end in zip(points, points[1:]):
        a, b = curve.at(start), curve.at(end)
        if (a.azimuth, a.elevation, a.spread) == (b.azimuth, b.elevation, b.spread):
            yield start, end
        else:
            for offset in range(start, end, max(1, rate // 50)):
                yield offset, min(end, offset + max(1, rate // 50))


def adm_chunks(title, sources, frames, rate, cartesian=False):
    """General ITU ADM object graph, not a Dolby-specific ADM profile."""
    root = ET.Element('ebuCoreMain', {'xmlns': 'urn:ebu:metadata-schema:ebuCore_2016' if cartesian else 'urn:ebu:metadata-schema:ebuCore_2014'})
    afe = _sub(_sub(_sub(root, 'coreMetadata'), 'format'), 'audioFormatExtended')
    programme = _sub(afe, 'audioProgramme', audioProgrammeID='APR_1001', audioProgrammeName=title,
                     start=_time(0, rate), end=_time(frames, rate))
    _sub(programme, 'audioContentIDRef', 'ACO_1001')
    content = _sub(afe, 'audioContent', audioContentID='ACO_1001', audioContentName='Music')
    if cartesian:
        _sub(content, 'dialogue', '2', mixedContentKind='0')
    ids = []
    block_count = 0
    for index, (source, side) in enumerate(((s, side) for s in sources for side in (-1, 1)), 1):
        suffix = f'{0x1000 + index:04X}'
        obj, pack, chan, stream, track = (f'AO_{suffix}', f'AP_0003{suffix}', f'AC_0003{suffix}',
                                         f'AS_0003{suffix}', f'AT_0003{suffix}_01')
        if cartesian:
            obj = f'AO_{0x100A + index:04X}'
        uid = f'ATU_{index:08X}'
        name = f'{source.name} {"L" if side == -1 else "R"}'
        _sub(content, 'audioObjectIDRef', obj)
        o = _sub(afe, 'audioObject', audioObjectID=obj, audioObjectName=name,
                 start=_time(0, rate), duration=_time(frames, rate))
        _sub(o, 'audioPackFormatIDRef', pack)
        _sub(o, 'audioTrackUIDRef', uid)
        p = _sub(afe, 'audioPackFormat', audioPackFormatID=pack, audioPackFormatName=name,
                 typeLabel='0003', typeDefinition='Objects')
        _sub(p, 'audioChannelFormatIDRef', chan)
        c = _sub(afe, 'audioChannelFormat', audioChannelFormatID=chan, audioChannelFormatName=name,
                 typeLabel='0003', typeDefinition='Objects')
        for block, (start, end) in enumerate(_position_blocks(source.curve, frames, rate), 1):
            block_count += 1
            if block_count > MAX_ADM_BLOCKS:
                raise ValueError('ADM motion exceeds the bounded metadata budget; simplify automation or split the project.')
            b = _sub(c, 'audioBlockFormat', audioBlockFormatID=f'AB_0003{suffix}_{block:08X}',
                     rtime=_time(start, rate), duration=_time(end - start, rate))
            az, el = object_position(source.curve.at(start), side)
            if cartesian:
                _sub(b, 'cartesian', '1')
                azr, elr = math.radians(az), math.radians(el)
                xyz = (math.sin(azr)*math.cos(elr), math.cos(azr)*math.cos(elr), math.sin(elr))
                # Intersect the ray with a unit cube: X right, Y front, Z up.
                scale = max(abs(v) for v in xyz)
                for axis, value in zip('XYZ', xyz, strict=True):
                    _sub(b, 'position', f'{value/scale:.8f}', coordinate=axis)
                _sub(b, 'jumpPosition', '1', interpolationLength='0.000000' if block == 1 else '0.005208')
            else:
                _sub(b, 'position', f'{-az:.8f}', coordinate='azimuth')  # ADM positive left
                _sub(b, 'position', f'{el:.8f}', coordinate='elevation')
                _sub(b, 'position', '1.0', coordinate='distance')
                _sub(b, 'jumpPosition', '1')
        s = _sub(afe, 'audioStreamFormat', audioStreamFormatID=stream, audioStreamFormatName=name,
                 formatLabel='0001', formatDefinition='PCM')
        _sub(s, 'audioChannelFormatIDRef', chan)
        _sub(s, 'audioTrackFormatIDRef', track)
        t = _sub(afe, 'audioTrackFormat', audioTrackFormatID=track, audioTrackFormatName=name,
                 formatLabel='0001', formatDefinition='PCM')
        _sub(t, 'audioStreamFormatIDRef', stream)
        u = _sub(afe, 'audioTrackUID', UID=uid, sampleRate=str(rate), bitDepth='24')
        _sub(u, 'audioTrackFormatIDRef', track)
        _sub(u, 'audioPackFormatIDRef', pack)
        ids.append(struct.pack('<H12s14s11sx', index, uid.encode('ascii'), track.encode('ascii'), pack.encode('ascii')))
    axml = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    try:
        ET.fromstring(axml)
    except ET.ParseError as exc:
        raise ValueError('Track or programme name contains an invalid XML character.') from exc
    return axml, struct.pack('<HH', len(ids), len(ids)) + b''.join(ids)


def _header(layout, channels, frames, rate, title, sources):
    data_size = frames * channels * 3
    fmt = struct.pack('<HHIIHH', 1, channels, rate, rate * channels * 3, channels * 3, 24)
    if layout in LAYOUTS:
        mask = sum(item[1] for item in LAYOUTS[layout])
        fmt = struct.pack('<HHIIHHHHI16s', 0xfffe, channels, rate, rate * channels * 3,
                          channels * 3, 24, 22, 24, mask, PCM_GUID)
    if layout == 'ambix':
        # ACN/SN3D four-channel PCM, mask zero to avoid labelling as speakers.
        fmt = struct.pack('<HHIIHHHHI16s', 0xfffe, channels, rate, rate * channels * 3,
                          channels * 3, 24, 22, 24, 0, PCM_GUID)
    chunks = _chunk(b'fmt ', fmt)
    if layout in ADM_FORMATS:
        axml, chna = adm_chunks(title, sources, frames, rate, cartesian=layout == 'adm-cartesian')
        # BWF version 1, zero time reference; no fabricated loudness metadata.
        bext = bytearray(602)
        bext[:9] = b'TuneMoves'
        struct.pack_into('<H', bext, 346, 1)
        chunks += _chunk(b'bext', bytes(bext)) + _chunk(b'axml', axml) + _chunk(b'chna', chna)
        riff_size = 4 + len(chunks) + 8 + data_size + data_size % 2
        if layout == 'adm-cartesian' and riff_size < 0xffffffff:
            return b'RIFF' + struct.pack('<I', riff_size) + b'WAVE' + chunks + b'data' + struct.pack('<I', data_size)
        size = riff_size + 36
        magic = b'RF64' if layout == 'adm-cartesian' else b'BW64'
        return magic + b'\xff\xff\xff\xffWAVE' + _chunk(b'ds64', struct.pack('<QQQI', size, data_size, frames, 0)) + chunks + b'data\xff\xff\xff\xff'
    size = 4 + len(chunks) + 8 + data_size + data_size % 2
    if size > 0xffffffff:
        raise ValueError('Speaker/ambisonic WAV exceeds 4 GiB; split the project.')
    return b'RIFF' + struct.pack('<I', size) + b'WAVE' + chunks + b'data' + struct.pack('<I', data_size)


@dataclass
class Source:
    name: str
    track_id: str
    curve: object
    reader: object = None
    mixer: object = None
    gain: float = 1.0


def render_spatial(project, receipts, clips, destination: Path, rate, frames, layout, master_gain_db, cancel,
                   *, resampler="linear"):
    """Stream sources before the stereo summing stage into spatial output."""
    if layout not in FORMATS:
        raise ValueError('Unknown spatial output format.')
    if layout in ADM_FORMATS and rate != 48000:
        raise ValueError('ADM interchange requires 48 kHz in this implementation.')
    track_map = {t.id: t for t in project.tracks}
    clipped = 0
    with ExitStack() as stack:
        sources = []
        master = 10 ** (master_gain_db / 20)
        for receipt in receipts:
            t = track_map[receipt.track_id]
            reader = stack.enter_context(wave.open(str(receipt.path), 'rb'))
            sources.append(Source(t.name, t.id, SpatialSettings.from_track(t).sample_curve(project.tempo_map, rate),
                                  reader=reader, gain=master * 10 ** (receipt.gain_db / 20)))
        for track_id in dict.fromkeys(p.track_id for p in clips):
            t = track_map[track_id]
            mixer = AudioMixer([p for p in clips if p.track_id == track_id], rate, stack, master_gain_db, cancel,
                               resampler=resampler)
            sources.append(Source(t.name, t.id, SpatialSettings.from_track(t).sample_curve(project.tempo_map, rate), mixer=mixer))
        from tunemoves.core.freeze import FROZEN

        if any(FROZEN in track_map[source.track_id].metadata for source in sources):
            # A printed instrument keeps its original order (including ADM object IDs).
            instrument_ids = {item.track_id for item in receipts}
            order = {track.id: i for i, track in enumerate(project.tracks)}
            sources.sort(key=lambda source: (
                source.track_id not in instrument_ids and FROZEN not in track_map[source.track_id].metadata,
                order[source.track_id],
            ))
        channels = len(sources) * 2 if layout in ADM_FORMATS else 4 if layout == 'ambix' else len(LAYOUTS[layout])
        if not 1 <= channels <= MAX_CHANNELS:
            raise ValueError('ADM output is limited to 128 mono object channels (64 stereo tracks).')
        if layout == 'adm-cartesian' and channels > 118:
            raise ValueError('Cartesian ADM candidate reserves the ten conventional bed object IDs (118 object channels max).')
        header = _header(layout, channels, frames, rate, project.title, sources)
        writer = stack.enter_context(destination.open('xb'))
        writer.write(header)
        for start in range(0, frames, 1024):
            cancel()
            count = min(1024, frames - start)
            total = [0.0] * (count * channels)
            for si, source in enumerate(sources):
                cancel()
                if source.reader:
                    values = array('h', source.reader.readframes(count))
                    if sys.byteorder != 'little':
                        values.byteswap()
                    if len(values) != count * 2:
                        raise RenderError('Instrument PCM was truncated during spatial render.')
                else:
                    values = [0.0] * (count * 2)
                    source.mixer.add_block(values, start, count)
                # Reuse coefficients for static tracks. Moving tracks update at
                # every sample; no discontinuity at the render block boundary.
                static = len(source.curve.points) == 1
                def coefficients(sample):
                    p = source.curve.at(sample)
                    gain = source.gain * 10 ** (p.gain_db / 20) / math.sqrt(2)
                    if layout in ADM_FORMATS:
                        return gain, None, None
                    return gain, *(speaker_gains(layout, *object_position(p, side)) for side in (-1, 1))
                cached = coefficients(start) if static else None
                for f in range(count):
                    g, left, right = cached or coefficients(start + f)
                    sample_l, sample_r = values[f * 2] * g, values[f * 2 + 1] * g
                    offset = f * channels
                    if layout in ADM_FORMATS:
                        total[offset + si * 2] = sample_l
                        total[offset + si * 2 + 1] = sample_r
                    else:
                        for ch in range(channels):
                            total[offset + ch] += sample_l * left[ch] + sample_r * right[ch]
            data = bytearray()
            for value in total:
                value = round(value * 256)
                if not -8388608 <= value <= 8388607:
                    clipped += 1
                data.extend(max(-8388608, min(8388607, value)).to_bytes(3, 'little', signed=True))
            writer.write(data)
        if frames * channels * 3 % 2:
            writer.write(b'\0')
        for source in sources:
            if source.mixer:
                source.mixer.verify()
    if destination.stat().st_size != len(header) + frames * channels * 3 + (frames * channels * 3 % 2):
        raise RenderError('Spatial output size verification failed.')
    return clipped, channels, {'format': layout, 'bit_depth': 24,
                               'channel_order': ([item[0] for item in LAYOUTS[layout]] if layout in LAYOUTS else
                                                 ['W', 'Y', 'Z', 'X'] if layout == 'ambix' else
                                                 [f'{s.track_id}:{side}' for s in sources for side in ('L', 'R')]),
                               'objects': [{'track_id': s.track_id, 'name': s.name,
                                            'settings': SpatialSettings.from_track(track_map[s.track_id]).to_dict()}
                                           for s in sources],
                               'dolby_profile_validated': False, 'renderer': 'tunemoves-equal-power-v1' if layout not in ADM_FORMATS else 'adm-interchange-experimental'}
