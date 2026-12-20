"""Explicit VST3 assignments and supervised, opt-in native discovery."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from dataclasses import dataclass, replace

from tunemoves.platform.process import run_process
from tunemoves.platform.temporary import TemporaryDirectory
from .soundfont import InstrumentAssetError, InstrumentError, MissingInstrumentError, file_sha256

MAX_STATE = 4 * 1024 * 1024
WORKER = Path(__file__).with_name('vst3_worker.py')


def plugin_digest(path: Path) -> str:
    if path.suffix.lower() != '.vst3' or not path.exists():
        raise MissingInstrumentError(f'VST3 missing or invalid: {path}. Relink explicitly.')
    if path.is_symlink() or path.is_junction():
        raise InstrumentAssetError('Symbolic-link plugin paths are not supported.')
    if path.is_file():
        return file_sha256(path)
    digest = hashlib.sha256(b'TuneMoves VST3 bundle v1\0')
    count = 0
    for item in sorted(path.rglob('*')):
        if item.is_symlink() or item.is_junction():
            raise InstrumentAssetError(f'Bundle contains an unsupported symbolic link: {item}')
        if item.is_file():
            count += 1
            name = item.relative_to(path).as_posix().encode('utf-8')
            digest.update(len(name).to_bytes(8, 'big') + name + bytes.fromhex(file_sha256(item)))
        elif not item.is_dir():
            raise InstrumentAssetError(f'Unsupported bundle entry: {item}')
    if not count:
        raise InstrumentAssetError('Empty VST3 bundle.')
    return digest.hexdigest()


@dataclass(frozen=True)
class VST3Instrument:
    path: Path
    sha256: str
    plugin_name: str
    state: bytes

    def validate_asset(self):
        if plugin_digest(self.path) != self.sha256:
            raise InstrumentAssetError(f'VST3 changed: {self.path}. Reassign explicitly.')

    def to_dict(self):
        return {'kind': 'vst3', 'schema_version': 1, 'path': str(self.path),
                'sha256': self.sha256, 'plugin_name': self.plugin_name,
                'state_b64': base64.b64encode(self.state).decode('ascii')}

    @classmethod
    def from_dict(cls, data, *, verify_asset=True):
        keys = {'kind', 'schema_version', 'path', 'sha256', 'plugin_name', 'state_b64'}
        if (not isinstance(data, dict) or set(data) != keys or data['kind'] != 'vst3'
                or type(data['schema_version']) is not int or data['schema_version'] != 1):
            raise InstrumentError('Invalid VST3 assignment schema.')
        if (not isinstance(data['path'], str) or not Path(data['path']).is_absolute()
                or Path(data['path']).suffix.lower() != '.vst3'):
            raise InstrumentError('VST3 assignment needs an absolute .vst3 path.')
        if not isinstance(data['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', data['sha256']):
            raise InstrumentError('Invalid plugin digest.')
        if (not isinstance(data['plugin_name'], str) or not data['plugin_name'].strip()
                or len(data['plugin_name']) > 1024):
            raise InstrumentError('A specific plugin class name is required.')
        encoded = data['state_b64']
        if not isinstance(encoded, str) or len(encoded) > (MAX_STATE + 2) // 3 * 4:
            raise InstrumentError('Plugin state exceeds 4 MiB.')
        try:
            state = base64.b64decode(encoded, validate=True)
        except (ValueError, UnicodeError) as exc:
            raise InstrumentError('Invalid plugin state encoding.') from exc
        if len(state) > MAX_STATE:
            raise InstrumentError('Plugin state exceeds 4 MiB.')
        result = cls(Path(data['path']), data['sha256'], data['plugin_name'], state)
        if verify_asset:
            result.validate_asset()
        return result


def default_roots():
    if sys.platform == 'win32':
        return [Path(os.environ.get('COMMONPROGRAMFILES', r'C:\Program Files\Common Files')) / 'VST3',
                Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'Programs' / 'Common' / 'VST3']
    if sys.platform == 'darwin':
        return [Path('/Library/Audio/Plug-Ins/VST3'), Path.home() / 'Library/Audio/Plug-Ins/VST3']
    return [Path.home() / '.vst3', Path('/usr/lib/vst3'), Path('/usr/local/lib/vst3')]


def discover_plugins(roots=None):
    """Enumerate paths without loading binaries or following directory links."""
    found = set()
    for root in default_roots() if roots is None else roots:
        root = Path(root).expanduser().absolute()
        if root.is_symlink() or root.is_junction():
            continue
        if root.suffix.lower() == '.vst3' and root.exists():
            found.add(root)
            continue
        for parent, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(parent) / name).is_symlink()
                       and not (Path(parent) / name).is_junction()]
            for name in list(dirs) + files:
                candidate = Path(parent) / name
                if name.lower().endswith('.vst3'):
                    if not candidate.is_symlink() and not candidate.is_junction():
                        found.add(candidate)
                    if name in dirs:
                        dirs.remove(name)
    return sorted(found)


def worker_interpreter(python=None):
    return Path(python or os.environ.get('TUNEMOVES_VST_PYTHON') or sys.executable).expanduser().absolute()


def worker_request(request, folder, scratch, *, python=None, timeout=60, cancelled=None):
    folder = Path(folder)
    job = folder / 'job.json'
    result = folder / 'result.json'
    job.write_text(json.dumps(request, allow_nan=False), encoding='utf-8')
    interpreter = worker_interpreter(python)
    environment = scratch.environment()
    # The desktop and native host can use different CPython ABIs. Never let
    # the application's import paths or user site shadow the VST host's wheels.
    for key in tuple(environment):
        if key.upper() in {"PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE"}:
            environment.pop(key)
    environment["PYTHONNOUSERSITE"] = "1"
    # Win32 CreateProcess can reject a deep working directory even when
    # Python can open the same path. Keep absolute IPC and PCM paths in the
    # existing destination-local staging area; only shorten the child cwd.
    args = [interpreter, WORKER, job, result]
    options = {"env": environment, "timeout_seconds": timeout, "cancelled": cancelled}
    if os.name == "nt" and len(str(folder)) >= 248:
        with TemporaryDirectory(prefix="tm-vst-cwd-") as launch_dir:
            if len(str(launch_dir)) >= 248:
                raise InstrumentError("The Windows VST host needs a shorter TUNEMOVES_TEMP_ROOT.")
            # A native plugin can also use legacy Win32 APIs for TEMP/TMP.
            # Keep its private temp files on the short path, not beside the
            # long absolute protocol paths supplied to the Python worker.
            short_env = dict(environment)
            for key in ("TEMP", "TMP", "TMPDIR", "TUNEMOVES_TEMP_ROOT"):
                short_env[key] = str(launch_dir)
            response = run_process(args, cwd=launch_dir, **{**options, "env": short_env})
    else:
        response = run_process(args, cwd=folder, **options)
    if response.returncode or not result.is_file():
        raise InstrumentError(f'VST3 worker failed ({response.returncode}).\n{response.output_tail}')
    if result.stat().st_size > MAX_STATE * 2 + 65536:
        raise InstrumentError('VST3 worker response too large.')
    data = json.loads(result.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise InstrumentError('Invalid VST3 worker response.')
    return data


def inspect_plugin(path, *, python=None, timeout=60, cancelled=None):
    path = Path(path).expanduser().absolute()
    plugin_digest(path)
    scratch = TemporaryDirectory(prefix='tm-vst-scan-')
    with scratch as folder:
        return worker_request({'operation': 'scan', 'path': str(path)}, folder, scratch,
                              python=python, timeout=timeout, cancelled=cancelled)


def capture_instrument(path, plugin_name, *, preset=None, python=None, timeout=60, cancelled=None):
    path = Path(path).expanduser().absolute()
    digest = plugin_digest(path)
    if preset is not None:
        preset = Path(preset).expanduser().absolute()
        if preset.suffix.lower() != '.vstpreset' or not preset.is_file():
            raise InstrumentError('Choose an existing .vstpreset file.')
    scratch = TemporaryDirectory(prefix='tm-vst-state-')
    with scratch as folder:
        response = worker_request({'operation': 'capture', 'path': str(path),
                                   'plugin_name': plugin_name,
                                   'preset': str(Path(preset).expanduser().absolute()) if preset else None},
                                  folder, scratch, python=python, timeout=timeout, cancelled=cancelled)
    assignment = {'kind': 'vst3', 'schema_version': 1, 'path': str(path), 'sha256': digest,
                  'plugin_name': plugin_name, 'state_b64': response.get('state_b64')}
    return VST3Instrument.from_dict(assignment).to_dict()



def relink_instrument(assignment, candidate):
    """Verify identical bytes without running code; retain all saved VST state."""
    saved = VST3Instrument.from_dict(assignment, verify_asset=False)
    path = Path(candidate).expanduser().absolute()
    if plugin_digest(path) != saved.sha256:
        raise InstrumentAssetError("The plug-in differs from the saved one. Use the identical bundle "
                                   "to retain its state, or explicitly assign a new instrument.")
    return replace(saved, path=path).to_dict()


def instrument_status(project):
    """Report missing/changed assets without invoking any installed plugin."""
    records = []
    checked = {}
    for track in project.tracks:
        if not isinstance(track.instrument, dict) or track.instrument.get("kind") != "vst3":
            continue
        saved = VST3Instrument.from_dict(track.instrument, verify_asset=False)
        key = (saved.path, saved.sha256)
        if key not in checked:
            try:
                saved.validate_asset()
            except MissingInstrumentError:
                checked[key] = "missing"
            except InstrumentAssetError:
                checked[key] = "changed-or-unsupported"
            except OSError:
                checked[key] = "unreadable"
            else:
                checked[key] = "verified"
        records.append({"track_id": track.id, "track": track.name, "path": str(saved.path),
                        "plugin_name": saved.plugin_name, "status": checked[key]})
    return records
