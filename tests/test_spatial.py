"""Original PCM fixtures for offline spatial mixes and ADM container structure."""
import json
import math
import struct
from xml.etree import ElementTree as ET

import pytest
from jsonschema import Draft202012Validator
from pathlib import Path

from tunemoves.cli import main
from tunemoves.core import load_project, save_project
from tunemoves.core.spatial import SpatialSettings
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import render_project
from tunemoves.render.spatial import LAYOUTS, speaker_gains
from test_arrangement import session_with_clip, wav


def chunks(path):
    data = path.read_bytes()
    assert data[8:12] == b'WAVE'
    if data[:4] == b'RIFF':
        assert struct.unpack_from('<I', data, 4)[0] == len(data) - 8
    else:
        assert data[:4] == b'BW64'
    result = {}
    offset = 12
    while offset < len(data):
        kind, size = struct.unpack_from('<4sI', data, offset)
        offset += 8
        if size == 0xffffffff:
            size = struct.unpack_from('<Q', result[b'ds64'], 8)[0]
        result[kind] = data[offset:offset + size]
        offset += size + size % 2
    assert offset == len(data)
    return result


def pcm24(data):
    return [int.from_bytes(data[i:i+3], 'little', signed=True) for i in range(0, len(data), 3)]


def configure(session, track, **settings):
    return session.apply({'type': 'set_spatial', 'track_id': track, 'spatial': settings}, session.revision)


def render(session, tmp_path, layout, **kwargs):
    return render_project(session.project, tmp_path / f'{layout}.wav', cache_dir=tmp_path / 'cache',
                          spatial_format=layout, sample_rate=48000, tail_seconds=0, **kwargs)


@pytest.mark.parametrize('layout', list(LAYOUTS))
def test_speaker_energy_and_lfe(layout):
    for az in range(-180, 181, 15):
        for el in (-90, 0, 23, 45, 90):
            gains = speaker_gains(layout, az, el)
            assert sum(g*g for g in gains) == pytest.approx(1)
            assert all(g >= 0 for g in gains)
            if 'LFE' in [s[0] for s in LAYOUTS[layout]]:
                assert gains[3] == 0


def test_native_height_channel_pcm_and_receipt(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [1000, 0] * 8, rate=48000, channels=2))
    configure(session, track, keyframes=[{'azimuth': -45, 'elevation': 45, 'spread': 0}])
    r = render(session, tmp_path, '7.1.4')
    c = chunks(r.path)
    assert struct.unpack_from('<H', c[b'fmt '])[0] == 0xfffe
    assert struct.unpack_from('<I', c[b'fmt '], 20)[0] == 0x2d63f
    assert r.channels == 12 and r.frames == 8 and r.clipped_samples == 0
    samples = pcm24(c[b'data'])
    expected = [0] * 12
    expected[8] = round(1000 * 256 / math.sqrt(2))
    assert samples == expected * 8
    receipt = json.loads(r.receipt_path.read_text())
    assert receipt['spatial']['channel_order'][8] == 'TFL'
    assert receipt['spatial']['dolby_profile_validated'] is False


def test_ambix_acn_sn3d(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [2000, 0], rate=48000, channels=2))
    configure(session, track, keyframes=[{'azimuth': -90, 'spread': 0}])
    r = render(session, tmp_path, 'ambix')
    c = chunks(r.path)
    a = round(2000 * 256 / math.sqrt(2))
    assert pcm24(c[b'data']) == [a, a, 0, 0]
    assert r.spatial['channel_order'] == ['W', 'Y', 'Z', 'X']


def test_adm_object_pcm_and_metadata(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [1000, -2000] * 481, rate=48000, channels=2))
    configure(session, track, keyframes=[{'azimuth': 0, 'spread': 60}])
    r = render(session, tmp_path, 'adm')
    c = chunks(r.path)
    size, data_size, frames, table_length = struct.unpack('<QQQI', c[b'ds64'])
    assert size == r.path.stat().st_size - 8
    assert data_size == 481 * 2 * 3 and frames == 481 and table_length == 0
    assert struct.unpack_from('<HH', c[b'chna']) == (2, 2)
    assert len(c[b'chna']) == 4 + 2 * 40
    root = ET.fromstring(c[b'axml'])
    objects = root.findall('.//{*}audioObject')
    assert len(objects) == 2
    for i, obj in enumerate(objects):
        idx, uid, tf, pf = struct.unpack_from('<H12s14s11sx', c[b'chna'], 4 + 40 * i)
        assert idx == i + 1
        assert obj.find('{*}audioTrackUIDRef').text == uid.decode()
        assert obj.find('{*}audioPackFormatIDRef').text == pf.rstrip(b'\0').decode()
        assert root.find(f'.//{{*}}audioTrackFormat[@audioTrackFormatID="{tf.decode()}"]') is not None
    positions = root.findall('.//{*}position[@coordinate="azimuth"]')
    assert [float(x.text) for x in positions] == [30, -30]
    assert pcm24(c[b'data'])[:2] == [round(1000 * 256 / math.sqrt(2)), round(-2000 * 256 / math.sqrt(2))]
    assert c[b'bext'][:9] == b'TuneMoves'


def test_motion_tempo_and_round_trip(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [1000, 0] * 1000, rate=48000, channels=2))
    command = {'type': 'set_spatial', 'track_id': track, 'spatial': {'keyframes': [
        {'tick': 0, 'azimuth': 170, 'spread': 0}, {'tick': 10, 'azimuth': -170, 'spread': 0}]}}
    schema = json.loads((Path(__file__).resolve().parents[1] / 'schemas/command.schema.json').read_text())
    Draft202012Validator(schema).validate(command)
    session.apply(command, session.revision)
    p = session.project
    settings = SpatialSettings.from_track(p.tracks[0])
    curve = settings.sample_curve(p.tempo_map, 48000)
    assert abs(curve.at(250).azimuth) == pytest.approx(180)
    path = save_project(p, tmp_path / 'project.json')
    assert SpatialSettings.from_track(load_project(path).tracks[0]) == settings
    r = render(session, tmp_path, 'adm')
    root = ET.fromstring(chunks(r.path)[b'axml'])
    assert len(root.findall('.//{*}audioBlockFormat')) > 2
    session.undo(session.revision)
    assert 'spatial' not in session.project.tracks[0].metadata


def test_invalid_state_and_output_preservation(tmp_path):
    source = wav(tmp_path / 'source.wav', [1000] * 3, rate=48000)
    session, track = session_with_clip(source)
    rev = session.revision
    with pytest.raises(ValueError):
        configure(session, track, keyframes=[{'tick': 1}])
    assert session.revision == rev
    old = source.read_bytes()
    with pytest.raises(ValueError):
        render_project(session.project, source, cache_dir=tmp_path / 'cache', overwrite=True, spatial_format='7.1.4')
    assert source.read_bytes() == old
    with pytest.raises(ValueError, match='48 kHz'):
        render_project(session.project, tmp_path / 'invalid.wav', spatial_format='adm', sample_rate=44100)
    existing = tmp_path / '7.1.4.wav'
    existing.write_bytes(b'keep')
    with pytest.raises(ProcessCancelled):
        render(session, tmp_path, '7.1.4', overwrite=True, cancelled=lambda: True)
    assert existing.read_bytes() == b'keep'


def test_cli_spatial_render(tmp_path, capsys):
    session, _ = session_with_clip(wav(tmp_path / 'source.wav', [100] * 3, rate=48000))
    project = save_project(session.project, tmp_path / 'project.json')
    target = tmp_path / 'spatial.wav'
    assert main(['render', str(project), str(target), '--spatial', '5.1', '--tail', '0',
                 '--cache-dir', str(tmp_path / 'cache')]) == 0
    assert json.loads(capsys.readouterr().out)['channels'] == 6


def test_moving_object_pan_crosses_front(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [1000, 0] * 1001, rate=48000, channels=2))
    configure(session, track, keyframes=[{'tick': 0, 'azimuth': -30, 'spread': 0},
                                         {'tick': 20, 'azimuth': 30, 'spread': 0}])
    r = render(session, tmp_path, '7.1')
    values = pcm24(chunks(r.path)[b'data'])
    assert values[0] > 0 and values[1] == 0
    assert values[500*8+2] > 0 and values[500*8] == values[500*8+1] == 0
    assert values[1000*8+1] > 0 and values[1000*8] == 0


def test_cartesian_interchange_candidate(tmp_path):
    session, track = session_with_clip(wav(tmp_path / 'source.wav', [1000, 0] * 8, rate=48000, channels=2))
    configure(session, track, keyframes=[{'azimuth': 45, 'elevation': 0, 'spread': 0}])
    result = render(session, tmp_path, 'adm-cartesian')
    assert result.path.read_bytes()[:4] == b'RIFF'
    c = chunks(result.path)
    root = ET.fromstring(c[b'axml'])
    assert root.tag == '{urn:ebu:metadata-schema:ebuCore_2016}ebuCoreMain'
    assert root.find('.//{*}audioObject').attrib['audioObjectID'] == 'AO_100B'
    blocks = root.findall('.//{*}audioBlockFormat')
    assert blocks[0].find('{*}cartesian').text == '1'
    assert [float(x.text) for x in blocks[0].findall('{*}position')] == [1, 1, 0]
    assert b'dbmd' not in c  # do not fabricate Dolby metadata or certification
    assert result.spatial['dolby_profile_validated'] is False
