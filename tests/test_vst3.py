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
    python = os.environ.get('TUNEMOVES_VST_PYTHON')
    if not python:
        pytest.importorskip('pedalboard')
    invalid = tmp_path / 'invalid.vst3'
    invalid.write_bytes(b'not a plugin')
    # Actual native host invocation, not an actual instrument qualification.
    try:
        response = inspect_plugin(invalid, python=python, timeout=15)
    except InstrumentError:
        return
    assert not response['names']


@pytest.mark.skipif(not os.environ.get('TUNEMOVES_TEST_VST3'), reason='Set real VST3 instrument path')
@pytest.mark.parametrize('rate', [44100, 48000])
def test_real_vst_instrument(tmp_path, rate):
    from array import array
    import hashlib
    from shutil import copy2, copytree

    from tunemoves.core import TempoChange
    from tunemoves.instruments.soundfont import MissingInstrumentError
    from tunemoves.instruments.vst3 import relink_instrument

    path = Path(os.environ['TUNEMOVES_TEST_VST3'])
    python = os.environ.get('TUNEMOVES_VST_PYTHON')
    discovered = inspect_plugin(path, python=python)
    names = discovered['names']
    assert names, f"No VST3 classes reported by Pedalboard {discovered.get('host_version')}"
    name = os.environ.get('TUNEMOVES_TEST_VST3_NAME') or names[0]
    assert name in names, names
    assignment = capture_instrument(path, name, python=python, preset=os.environ.get('TUNEMOVES_TEST_VST3_PRESET'))
    project = new_project('Native VST proof')
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(480, 1000000)]
    track = Track('Instrument', instrument=assignment)
    track.add_note(60, 0, 240)
    track.add_note(67, 960, 240)
    project.tracks.append(track)
    saved = tmp_path / 'project.tunemoves.json'
    save_project(project, saved)
    original_bytes = saved.read_bytes()
    original = load_project(saved)
    assert original.tracks[0].instrument == assignment
    target = tmp_path / 'master.wav'
    options = dict(cache_dir=tmp_path / 'cache', vst_python=python, tail_seconds=0.3, sample_rate=rate)
    result = render_project(original, target, **options)

    def measured_peaks(file):
        with wave.open(str(file), 'rb') as audio:
            assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (rate, 2, 2)
            # Two seconds of score plus 300 ms of tail.
            assert audio.getnframes() == result.frames == 23 * rate // 10
            peaks = []
            for start in (0, 3 * rate // 2):
                audio.setpos(start)
                samples = array('h', audio.readframes(rate // 4))
                if sys.byteorder != 'little':
                    samples.byteswap()
                peaks.append(max(map(abs, samples)))
            assert min(peaks) > 32, "Both note windows must contain signal above PCM noise"
            return peaks

    peaks = measured_peaks(result.path)
    record = json.loads(result.track_receipts[0].receipt_path.read_text(encoding='utf-8'))
    assert [event[0] for event in record['identity']['events'][:4]] == [0, rate // 4, 3 * rate // 2, 2 * rate]
    assert record['identity']['worker_warmup_frames'] == 512
    assert record['identity']['instrument']['state_sha256']
    assert result.sha256 == hashlib.sha256(target.read_bytes()).hexdigest()
    assert not result.cache_hit
    assert 'state_b64' not in json.dumps(record)
    previous = target.read_bytes()
    missing = {**assignment, 'path': str(tmp_path / 'missing.vst3')}
    original.tracks[0].instrument = missing
    with pytest.raises(MissingInstrumentError):
        render_project(original, target, overwrite=True, **options)
    assert target.read_bytes() == previous
    relocation = tmp_path / 'relocated'
    relocation.mkdir()
    relocated = relocation / path.name
    if companion := os.environ.get('TUNEMOVES_TEST_VST3_COMPANION'):
        # An explicitly selected portable factory-data directory can be needed
        # beside a moved plug-in. Never infer or copy user plugin state.
        companion_path = Path(companion).resolve(strict=True)
        assert companion_path.is_dir() and companion_path.parent == path.resolve().parent
        copytree(companion_path, relocation / companion_path.name)
    if path.is_dir():
        copytree(path, relocated)
    else:
        copy2(path, relocated)
    original.tracks[0].instrument = relink_instrument(missing, relocated)
    assert original.tracks[0].instrument == {**assignment, 'path': str(relocated)}
    recovered = render_project(original, tmp_path / 'recovered.wav', **options)
    assert not recovered.cache_hit and measured_peaks(recovered.path)
    assert saved.read_bytes() == original_bytes
    print(f"{name} / Pedalboard {discovered.get('host_version')} / {rate} Hz: "
          f"{result.frames} frames, note peaks {peaks}, relocation verified")



@pytest.mark.skipif(not os.environ.get('TUNEMOVES_TEST_VST3'), reason='Set real VST3 instrument path')
def test_real_vst_desktop_scan_capture_and_reopen(tmp_path, monkeypatch):
    import time

    pytest.importorskip('PySide6.QtWebEngineWidgets')
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.vst3_editor import VST3Dialog

    project = new_project('Native desktop instrument')
    project.tracks.append(Track('Unassigned MIDI'))
    source = save_project(project, tmp_path / 'before.tunemoves.json')
    before = source.read_bytes()
    output = tmp_path / 'assigned.tunemoves.json'
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('TUNEMOVES_RECOVERY_DIR', str(tmp_path / 'recovery'))
    app = QApplication.instance() or QApplication(['vst3-native-qa'])
    seen = []

    def wait_for_job(dialog):
        deadline = time.monotonic() + 35
        while dialog.future is not None:
            assert time.monotonic() < deadline, dialog.note.text()
            QTest.qWait(20)

    def dialog_exec(dialog):
        try:
            wait_for_job(dialog)
            dialog.plugin.setEditText(os.environ['TUNEMOVES_TEST_VST3'])
            assert dialog.probe.isEnabled() and not dialog.capture.isEnabled()
            dialog.probe.click()
            wait_for_job(dialog)
            assert dialog.capture.isEnabled(), dialog.note.text()
            name = os.environ.get('TUNEMOVES_TEST_VST3_NAME') or dialog.names.itemText(0)
            assert dialog.names.findText(name) >= 0
            dialog.names.setCurrentText(name)
            dialog.preset.setText(os.environ.get('TUNEMOVES_TEST_VST3_PRESET', ''))
            dialog.capture.click()
            wait_for_job(dialog)
            assert dialog.assignment and dialog.assignment['instrument']['plugin_name'] == name, dialog.note.text()
            return dialog.result()
        finally:
            if dialog.assignment is None:
                dialog.reject()

    def app_exec(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if 'VST3 instruments' in a.text()]
            action.trigger()
            assignment = window.controller.project.tracks[0].instrument
            assert assignment and assignment['kind'] == 'vst3'
            assert window.controller.project.revision == project.revision + 1
            assert window.write_project(output)
            window.read_project(str(output))
            assert window.controller.project.tracks[0].instrument == assignment
            assert source.read_bytes() == before
            seen.append(assignment['plugin_name'])
        finally:
            window.controller.open(source)
            window.close()
        return 0

    monkeypatch.setattr(VST3Dialog, 'exec', dialog_exec)
    monkeypatch.setattr(QApplication, 'exec', app_exec)
    assert main([str(source)]) == 0 and len(seen) == 1


def test_worker_protocol_state_preset_and_pcm_conversion(tmp_path, monkeypatch):
    numpy = pytest.importorskip('numpy')
    from tunemoves.instruments import vst3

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
        assert messages[0] == (bytes([0x92,60,96]),512/sample_rate)
        assert messages[1][1] == (12000 + 512)/sample_rate
        audio = np.zeros((2, round(duration * sample_rate)), dtype=np.float32)
        audio[0,512:] = 0.25
        audio[1,512:] = -0.25
        return audio
def load_plugin(path, plugin_name):
    assert plugin_name == 'Fixture'
    return Plugin()
''', encoding='utf-8')
    original_run = vst3.run_process

    def fixture_process(argv, *, env, **kwargs):
        assert "PYTHONPATH" not in env and env["PYTHONNOUSERSITE"] == "1"
        injected = {**env, "PYTHONPATH": os.pathsep.join([str(host), str(Path(numpy.__file__).parent.parent)])}
        return original_run(argv, env=injected, **kwargs)

    monkeypatch.setenv("PYTHONPATH", "app-python-only")
    monkeypatch.setattr(vst3, "run_process", fixture_process)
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

def test_windows_worker_resolves_only_standard_matching_module(tmp_path, monkeypatch):
    from tunemoves.instruments import vst3_worker

    bundle = tmp_path / "Synth.vst3"
    leaf = bundle / "Contents" / "x86_64-win" / bundle.name
    leaf.parent.mkdir(parents=True)
    leaf.write_bytes(b"fixture")
    monkeypatch.setattr(vst3_worker.sys, "platform", "win32")
    monkeypatch.setattr(vst3_worker.platform, "machine", lambda: "AMD64")
    assert vst3_worker.native_plugin_path(str(bundle)) == str(leaf)
    monkeypatch.setattr(vst3_worker.platform, "machine", lambda: "ARM64")
    assert vst3_worker.native_plugin_path(str(bundle)) == str(bundle)


def test_cli_relink_preserves_state_without_executing_the_plugin(tmp_path, capsys, monkeypatch):
    from shutil import copytree

    from tunemoves.cli import main
    from tunemoves.instruments import vst3

    project, plugin = fixture_project(tmp_path)
    assignment = project.tracks[0].instrument.copy()
    candidate = copytree(plugin, tmp_path / "replacement.vst3")
    moved = plugin.rename(tmp_path / "moved.vst3")
    assert moved.is_dir()
    project_path = save_project(project, tmp_path / "original.tunemoves.json")
    before = project_path.read_bytes()
    monkeypatch.setattr(vst3, "worker_request", lambda *args, **kwargs: pytest.fail("Plug-in loaded"))
    assert main(["vst-status", str(project_path)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["status"] == "missing"
    output = tmp_path / "relinked.tunemoves.json"
    cmd = ["relink-vst3", str(project_path), "--track", project.tracks[0].id,
           "--plugin", str(candidate), "--output"]
    (candidate / "binary").write_bytes(b"changed")
    assert main([*cmd, str(output)]) == 2 and not output.exists()
    (candidate / "binary").write_bytes((moved / "binary").read_bytes())
    assert main([*cmd, str(project_path), "--force"]) == 2
    assert main([*cmd, str(output)]) == 0
    assert load_project(output).tracks[0].instrument == {**assignment, "path": str(candidate)}
    assert project_path.read_bytes() == before


def test_native_relink_menu_keeps_the_saved_state(tmp_path, monkeypatch):
    import time
    from shutil import copytree

    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.vst3_editor import VST3Dialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    project, plugin = fixture_project(tmp_path)
    assignment = project.tracks[0].instrument.copy()
    candidate = copytree(plugin, tmp_path / "new place.vst3")
    plugin.rename(tmp_path / "unused copy.vst3")
    path = save_project(project, tmp_path / "unchanged.tunemoves.json")
    before = path.read_bytes()
    app = QApplication.instance() or QApplication(["vst3-relink-qa"])

    def wait_until(predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            assert time.monotonic() < deadline, "Timed out waiting for VST3 dialog"
            QTest.qWait(20)

    def dialog_exec(dialog):
        wait_until(lambda: dialog.future is None)
        dialog.plugin.setEditText(str(candidate))
        assert dialog.relink.isEnabled()
        dialog.relink.click()
        wait_until(lambda: dialog.assignment is not None)
        return 1

    def app_exec(_):
        window, = [item for item in app.topLevelWidgets()
                   if isinstance(item, QMainWindow) and item.isVisible()]
        try:
            action, = [item for item in window.findChildren(QAction) if "VST3 instruments" in item.text()]
            action.trigger()
            assert window.controller.project.revision == project.revision + 1
            assert window.controller.project.tracks[0].instrument == {**assignment, "path": str(candidate)}
            assert path.read_bytes() == before
            assert window.edit({"type": "undo"})
            assert window.controller.project.tracks[0].instrument == assignment
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(VST3Dialog, "exec", dialog_exec)
    monkeypatch.setattr(QApplication, "exec", app_exec)
    assert main([str(path)]) == 0


@pytest.mark.skipif(os.name != "nt", reason="Win32 subprocess cwd length")
def test_deep_windows_worker_uses_short_owned_cwd(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tunemoves.instruments import vst3

    parent = tmp_path / "short-worker-root"
    monkeypatch.setenv("TUNEMOVES_TEMP_ROOT", str(parent))
    deep = tmp_path
    while len(str(deep)) < 255:
        deep = deep / "deep-destination"
    deep.mkdir(parents=True)
    seen = []

    def execute(argv, *, cwd, **options):
        seen.append(Path(cwd))
        assert Path(cwd).is_relative_to(parent)
        assert len(str(cwd)) < 248 and cwd != deep
        assert all(options["env"][key] == str(cwd)
                   for key in ("TEMP", "TMP", "TMPDIR", "TUNEMOVES_TEMP_ROOT"))
        assert Path(argv[2]).parent == Path(argv[3]).parent == deep
        Path(argv[3]).write_text('{"verified": true}', encoding="utf-8")
        return SimpleNamespace(returncode=0, output_tail="")

    monkeypatch.setattr(vst3, "run_process", execute)
    result = vst3.worker_request({"operation": "fixture"}, deep, SimpleNamespace(environment=dict))
    assert result == {"verified": True}
    assert len(seen) == 1 and not seen[0].exists()
