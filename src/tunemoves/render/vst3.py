"""Connect the native VST3 worker to the existing offline PCM mixer."""
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

from tunemoves.core import MidiEvent
from tunemoves.instruments.vst3 import worker_request
from tunemoves.instruments.soundfont import InstrumentError, file_sha256
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.temporary import TemporaryDirectory
from .fluidsynth import RenderError, _publish, _validate_wave


MAX_VST_FRAMES = 32 * 1024 * 1024


def performance_events(project, track, sample_rate, frames):
    """Use the canonical PPQ tempo map; retain MIDI expression and release controllers."""
    events = []
    channels = set()
    clock = project.tempo_map
    for event in track.events:
        if event.is_meta:
            continue
        message = event.to_message()
        if not hasattr(message, 'channel'):
            raise InstrumentError(f'Unsupported VST3 MIDI event: {message.type}')
        channels.add(message.channel)
        sample = clock.to_samples(event.tick, sample_rate)
        if sample < frames:
            events.append((sample, message.bytes()))
    end = min(frames - 1, clock.to_samples(project.midi_duration_ticks, sample_rate))
    for channel in sorted(channels):
        for controller in (64, 66, 123):
            message = MidiEvent(0, {'type': 'control_change', 'channel': channel,
                                   'control': controller, 'value': 0}).to_message()
            events.append((end, message.bytes()))
    return sorted(events, key=lambda item: item[0])


def render_track(project, track, instrument, mix, *, cache, frames, sample_rate,
                 tail_seconds, timeout_seconds, cancelled, python=None):
    from .project import TrackRenderReceipt, _cancel, _digest, RENDER_SCHEMA

    if frames > MAX_VST_FRAMES:
        raise RenderError('VST3 render exceeds the current bounded-buffer limit.')
    instrument.validate_asset()
    events = performance_events(project, track, sample_rate, frames)
    scratch = TemporaryDirectory(dir=cache, prefix='tm-vst-track-')
    with scratch as folder:
        response = worker_request({'operation': 'render', **instrument.to_dict(),
                                   'events': events, 'frames': frames, 'sample_rate': sample_rate},
                                  folder, scratch, python=python, timeout=timeout_seconds,
                                  cancelled=cancelled)
        staged = Path(folder) / 'track.wav'
        if response.get('frames') != frames or _validate_wave(staged, sample_rate) != (frames, 2):
            raise RenderError('VST3 worker returned an incorrect PCM shape.')
        instrument.validate_asset()
        descriptor = {key: value for key, value in instrument.to_dict().items() if key != 'state_b64'}
        descriptor['state_sha256'] = hashlib.sha256(instrument.state).hexdigest()
        identity = {'render_schema': RENDER_SCHEMA, 'backend': 'pedalboard-vst3',
                    'host_version': response.get('host_version'), 'instrument': descriptor,
                    'worker_warmup_frames': response.get('warmup_frames', 0),
                    'events': events, 'sample_rate': sample_rate, 'frames': frames,
                    'tail_seconds': tail_seconds, 'nonce': uuid4().hex}
        # Some plugins use random oscillators/external sample libraries. A nonce prevents
        # falsely treating their output as reproducible; the same mixer can still verify PCM.
        key = _digest(identity)
        path, receipt = cache / f'{key}.wav', cache / f'{key}.json'
        digest = file_sha256(staged)
        _cancel(cancelled)
        _publish(staged, path, False)
        try:
            write_json_atomic(receipt, {'schema_version': RENDER_SCHEMA, 'cache_key': key,
                                       'identity': identity, 'sha256': digest, 'frames': frames,
                                       'channels': 2, 'sample_rate': sample_rate,
                                       'worker_clipped_samples': response.get('clipped_samples')})
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return TrackRenderReceipt(track.id, track.name, key, False, path, receipt,
                              digest, frames, mix.gain_db, descriptor)
