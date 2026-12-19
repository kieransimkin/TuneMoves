"""VST worker boundary tests; a real plugin is an explicit optional qualification."""
import base64
from pathlib import Path
import json
import os
import sys
import wave

import pytest

from tunemoves.core import Track, TempoChange, new_project, save_project, load_project
from tunemoves.core.commands import ProjectSession
from tunemoves.instruments import InstrumentAssetError, InstrumentError
from tunemoves.instruments.vst3 import VST3Instrument, discover_plugins, plugin_digest, inspect_plugin, capture_instrument
from tunemoves.render import render_project
from tunemoves.render.vst3 import performance_events
import tunemoves.render.vst3 as adapter
from tunemoves.integrations.timeline import project_snapshot


def fixture_project(tmp_path):
    plugin = tmp_path / 'Synthetic fixture.vst3'
    plugin.mkdir()
    (plugin / 'binary').write_bytes(b'fixture only; not executable')
    project = new_project('VST test')
    project.tempo_changes.append(TempoChange(480, 1_000_000))
    track = Track('Synth')
    track.add_note(60, 0, 960, channel=2)
    project.tracks.append(track)
    assignment = VST3Instrument(plugin, plugin_digest(plugin), 'Fixture', b'opaque state').to_dict()
    session = ProjectSession(project)
    session.apply({'type': 'assign_instrument', 'track_id': track.id, 'instrument': assignment},
                  expected_revision=session.revision)
    return session.project, plugin


def test_discovery_state_roundtrip_and_asset_change(tmp_path):
    project, plugin = fixture_project(tmp_path)
    assert discover_plugins([tmp_path]) == [plugin]
    path = tmp_path / 'project.tunemoves.json'
    save_project(project, path)
    track = load_project(path).tracks[0]
    assert VST3Instrument.from_dict(track.instrument).state == b'opaque state'
    assert 'state_b64' not in project_snapshot(project)['lanes'][0]['instrument']
    (plugin / 'binary').write_bytes(b'changed')
    with pytest.raises(InstrumentAssetError):
        VST3Instrument.from_dict(track.instrument)
    with pytest.raises(InstrumentError):
        VST3Instrument.from_dict({**track.instrument, 'state_b64': '!!!'}, verify_asset=False)


def test_tempo_mapped_performance_and_release(tmp_path):
    project, _ = fixture_project(tmp_path)
    events = performance_events(project, project.tracks[0], 8000, 16000)
    assert events[0] == (0, [0x92, 60, 96])
    assert events[1][0] == 12000
    assert [item[1][1] for item in events[-3:]] == [64, 66, 123]


def test_vst_only_mix_receipt_and_failed_worker_preserves_master(tmp_path, monkeypatch):
    project, plugin = fixture_project(tmp_path)
    calls = []
    def worker(job, folder, scratch, **kwargs):
        calls.append(job)
        assert base64.b64decode(job['state_b64']) == b'opaque state'
        assert Path(scratch.environment()['TMPDIR']) == Path(folder)
        with wave.open(str(Path(folder) / 'track.wav'), 'wb') as out:
            out.setparams((2, 2, job['sample_rate'], job['frames'], 'NONE', 'not compressed'))
            out.writeframes(b'\x01\x00\x02\x00' * job['frames'])
        return {'frames': job['frames'], 'host_version': 'fixture', 'clipped_samples': 0}
    monkeypatch.setattr(adapter, 'worker_request', worker)
    destination = tmp_path / 'master.wav'
    options = dict(cache_dir=tmp_path / 'cache', sample_rate=8000, tail_seconds=0.25)
    result = render_project(project, destination, **options)
    assert result.backend == 'vst3' and result.frames == 14000 and not result.cache_hit
    record = json.loads(result.track_receipts[0].receipt_path.read_text())
    assert record['identity']['host_version'] == 'fixture'
    assert 'state_b64' not in record['identity']['instrument']
    second = render_project(project, destination, overwrite=True, **options)
    assert not second.cache_hit and len(calls) == 2
    previous = destination.read_bytes()
    def fail(*args, **kwargs):
        raise InstrumentError('fixture failure')
    monkeypatch.setattr(adapter, 'worker_request', fail)
    with pytest.raises(InstrumentError):
        render_project(project, destination, overwrite=True, **options)
    assert destination.read_bytes() == previous
    (plugin / 'binary').unlink()
    with pytest.raises(InstrumentAssetError):
        render_project(project, destination, overwrite=True, **options)
    assert destination.read_bytes() == previous


def test_real_worker_rejects_nonplugin(tmp_path):
    pytest.importorskip('pedalboard')
    invalid = tmp_path / 'invalid.vst3'
    invalid.write_bytes(b'not a plugin')
    # Actual native host invocation, not an actual instrument qualification.
    try:
        response = inspect_plugin(invalid, python=sys.executable, timeout=15)
    except InstrumentError:
        return
    assert not response['names']


@pytest.mark.skipif(not os.environ.get('TUNEMOVES_TEST_VST3'), reason='Set real VST3 instrument path')
def test_real_vst_instrument(tmp_path):
    path = Path(os.environ['TUNEMOVES_TEST_VST3'])
    python = os.environ.get('TUNEMOVES_VST_PYTHON')
    names = inspect_plugin(path, python=python)['names']
    name = os.environ.get('TUNEMOVES_TEST_VST3_NAME') or names[0]
    assignment = capture_instrument(path, name, python=python)
    project = new_project('Native VST proof')
    track = Track('Instrument', instrument=assignment)
    track.add_note(60, 0, 480)
    project.tracks.append(track)
    saved = tmp_path / 'project.tunemoves.json'
    save_project(project, saved)
    result = render_project(load_project(saved), tmp_path / 'master.wav',
                            cache_dir=tmp_path / 'cache', vst_python=python)
    with wave.open(str(result.path), 'rb') as audio:
        assert audio.getnframes() == result.frames
        assert any(audio.readframes(audio.getnframes()))  # Requires an audible default preset.


def test_worker_protocol_state_preset_and_pcm_conversion(tmp_path, monkeypatch):
    pytest.importorskip('numpy')
    # Substitute only the plugin API. The real standalone process, JSON protocol,
    # captured state, MIDI timestamps, float-to-PCM conversion and mixer all execute.
    host = tmp_path / 'fixture host'
    host.mkdir()
    (host / 'pedalboard.py').write_text('''
import numpy as np
from pathlib import Path
__version__ = 'fixture'
class VST3Plugin:
    @staticmethod
    def get_plugin_names_for_file(path):
        return ['Fixture']
class Plugin:
    is_instrument = True
    raw_state = b'initial'
    def load_preset(self, path):
        self.raw_state = Path(path).read_bytes()
    def process(self, messages, duration, sample_rate, num_channels, buffer_size, reset):
        assert self.raw_state == b'preset state'
        assert not reset and num_channels == 2
        assert messages[0] == (bytes([0x92,60,96]),0.0)
        assert messages[1][1] == 1.5
        audio = np.zeros((2, round(duration * sample_rate)), dtype=np.float32)
        audio[0,:] = 0.25
        audio[1,:] = -0.25
        return audio
def load_plugin(path, plugin_name):
    assert plugin_name == 'Fixture'
    return Plugin()
''', encoding='utf-8')
    monkeypatch.setenv('PYTHONPATH', str(host) + os.pathsep + os.environ.get('PYTHONPATH', ''))
    project, plugin = fixture_project(tmp_path)
    preset = tmp_path / 'fixture.vstpreset'
    preset.write_bytes(b'preset state')
    assert inspect_plugin(plugin, python=sys.executable)['names'] == ['Fixture']
    project.tracks[0].instrument = capture_instrument(plugin, 'Fixture', preset=preset, python=sys.executable)
    assert VST3Instrument.from_dict(project.tracks[0].instrument).state == b'preset state'
    result = render_project(project, tmp_path / 'fixture.wav', cache_dir=tmp_path / 'cache',
                            sample_rate=8000, tail_seconds=0.25, vst_python=sys.executable)
    with wave.open(str(result.path), 'rb') as audio:
        assert audio.getnframes() == 14000
        assert audio.readframes(1) == b'\x00\x20\x00\xe0'
