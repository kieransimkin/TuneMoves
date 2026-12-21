"""Standalone process: only this process imports the optional native plugin host.

Pedalboard API: https://spotify.github.io/pedalboard/reference/pedalboard.html
No TuneMoves installation is required in the separate interpreter.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import platform
import sys
import wave


def native_plugin_path(path):
    """Pedalboard/JUCE on Windows can require the module file, not its folder."""
    bundle = Path(path)
    architecture = {"amd64": "x86_64-win", "x86_64": "x86_64-win",
                    "arm64": "arm64-win", "aarch64": "arm64-win",
                    "x86": "x86-win", "i386": "x86-win"}.get(platform.machine().lower())
    if sys.platform == "win32" and architecture and bundle.is_dir():
        module = bundle / "Contents" / architecture / bundle.name
        if module.is_file() and not module.is_symlink():
            return str(module)
    return path


def execute(job, result):
    import pedalboard

    operation = job['operation']
    path = native_plugin_path(job['path'])
    if operation == 'scan':
        return {'names': pedalboard.VST3Plugin.get_plugin_names_for_file(path),
                'host_version': pedalboard.__version__}
    plugin = pedalboard.load_plugin(path, plugin_name=job['plugin_name'])
    if not plugin.is_instrument:
        raise ValueError('Selected VST3 is not an instrument.')
    if operation == 'capture':
        if job.get('preset'):
            plugin.load_preset(job['preset'])
        state = plugin.raw_state
        if len(state) > 4 * 1024 * 1024:
            raise ValueError('Plugin state exceeds 4 MiB.')
        return {'state_b64': base64.b64encode(state).decode('ascii'),
                'host_version': pedalboard.__version__}
    if operation != 'render':
        raise ValueError('Unknown worker operation.')
    import numpy as np

    rate, frames = job['sample_rate'], job['frames']
    # Bound the exported stereo float buffer to 256 MiB, excluding guard blocks.
    if type(frames) is not int or not 1 <= frames <= 32 * 1024 * 1024:
        raise ValueError('VST3 render exceeds the current bounded-buffer limit.')
    plugin.raw_state = base64.b64decode(job['state_b64'], validate=True)
    block = 512
    # Some plug-ins drop MIDI in the first block after opening. Run that
    # block with no score events, then remove it from the final track PCM.
    # The shift is integral and applies to every event, including release
    # controllers; the written audio and receipts stay on the original clock.
    warmup = block
    process_frames = frames + warmup
    messages = [(bytes(raw), (sample + warmup) / rate) for sample, raw in job['events']]
    # Pedalboard accepts seconds and can truncate at a floating-point
    # boundary. A trailing guard block makes that rounding harmless.
    audio = plugin.process(messages, duration=(process_frames + block) / rate, sample_rate=rate,
                           num_channels=2, buffer_size=block, reset=False)
    if audio.ndim != 2 or audio.shape[0] != 2 or audio.shape[1] < process_frames:
        raise ValueError(f'Unexpected plugin output shape: {audio.shape}')
    audio = audio[:, warmup:process_frames]
    if not np.isfinite(audio).all():
        raise ValueError('Nonfinite plugin output.')
    clipped = int(np.count_nonzero((audio > 1) | (audio < -1)))
    with wave.open(str(result.parent / 'track.wav'), 'wb') as output:
        output.setparams((2, 2, rate, frames, 'NONE', 'not compressed'))
        for start in range(0, frames, 65536):
            chunk = audio[:, start:start + 65536].T
            pcm = np.clip(np.rint(chunk * 32768), -32768, 32767).astype('<i2')
            output.writeframesraw(pcm.tobytes())
    return {'frames': frames, 'host_version': pedalboard.__version__,
            'clipped_samples': clipped, 'warmup_frames': warmup}


if __name__ == '__main__':
    job_path, result_path = map(Path, sys.argv[1:])
    result_path.write_text(json.dumps(execute(json.loads(job_path.read_text(encoding='utf-8')),
                                             result_path), allow_nan=False), encoding='utf-8')
