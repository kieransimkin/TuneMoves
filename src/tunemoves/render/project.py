"""Offline assigned-track rendering, verified PCM caches and transactional mixdown.

Each audible track owns a FluidSynth process. Tracks sharing a MIDI channel do
not share controllers, presets or synth state. Cache receipts attest exact PCM
bytes; neither a filename nor a successful old process is sufficient for reuse.
"""

from __future__ import annotations

from array import array
from collections.abc import Callable
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sys
from uuid import uuid4
import wave

from tunemoves.core import MidiEvent, Project, Track
from tunemoves.core.timing import require_int
from tunemoves.core.mix_routing import StereoStrip, mix_buses
from tunemoves.core.arrangement import AudioClip, CLIPS, protect_audio_source, track_clips
from tunemoves.core.freeze import FrozenTrack
from tunemoves.core.sections import section_by_id
from .arrangement import AudioMixer, PlacedClip, placed_clips
from tunemoves.instruments import InstrumentError, SoundFontInstrument
from tunemoves.instruments.soundfont import file_sha256
from tunemoves.instruments.vst3 import VST3Instrument
from .vst3 import render_track as render_vst3_track
from tunemoves.midi import export_midi
from tunemoves.platform.files import write_json_atomic
from tunemoves.platform.paths import cache_directory
from tunemoves.platform.process import ProcessCancelled, run_process
from tunemoves.platform.temporary import TemporaryDirectory

from .fluidsynth import FluidSynthRenderer, RenderError, _publish, _validate_wave
from .resample import describe_resampler
from .stereo_wav import ENCODINGS, StereoSignal, StereoWriter, file_size, verify_stereo

RENDER_SCHEMA = 1
CHANNEL_MESSAGES = {"note_on", "note_off", "polytouch", "control_change",
                    "program_change", "aftertouch", "pitchwheel"}
ENGINE_SETTINGS = {
    "player.timing-source": "sample", "player.reset-synth": "0",
    "synth.midi-bank-select": "mma", "synth.gain": "0.2",
    "synth.reverb.active": "0", "synth.chorus.active": "0", "synth.cpu-cores": "1",
}


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _cancel(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise ProcessCancelled("Instrument render cancelled before publication.")


def _number(value, name: str, minimum: float, maximum: float) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not minimum <= value <= maximum):
        raise ValueError(f"{name} must be a finite number from {minimum:g} through {maximum:g}.")
    return float(value)


@dataclass(frozen=True)
class TrackMix:
    gain_db: float = 0.0
    mute: bool = False
    solo: bool = False

    @classmethod
    def from_track(cls, track: Track) -> TrackMix:
        values = track.metadata.get("mixer", {})
        if not isinstance(values, dict) or values.keys() - {"gain_db", "mute", "solo"}:
            raise ValueError(f"Track {track.name!r} mixer needs gain_db, mute and/or solo.")
        mute, solo = values.get("mute", False), values.get("solo", False)
        if type(mute) is not bool or type(solo) is not bool:
            raise ValueError("Track mute and solo must be booleans.")
        return cls(_number(values.get("gain_db", 0.0), "track gain_db", -96, 12), mute, solo)


@dataclass(frozen=True)
class TrackRenderReceipt:
    track_id: str
    track_name: str
    cache_key: str
    cache_hit: bool
    path: Path
    receipt_path: Path
    sha256: str
    frames: int
    gain_db: float
    instrument: dict

    def to_dict(self) -> dict:
        result = asdict(self)
        result["path"], result["receipt_path"] = str(self.path), str(self.receipt_path)
        return result


@dataclass(frozen=True)
class ProjectRenderResult:
    path: Path
    receipt_path: Path
    sample_rate: int
    frames: int
    channels: int
    backend: str
    cache_hit: bool
    track_receipts: tuple[TrackRenderReceipt, ...]
    clipped_samples: int
    sha256: str
    project_id: str
    project_revision: int
    tail_seconds: float
    audio_clips: tuple[dict, ...] = ()
    spatial: dict | None = None
    stereo_routing: dict | None = None
    section_range: dict | None = None
    wav_encoding: str | None = None
    signal_levels: dict | None = None
    resampling: dict | None = None

    @property
    def duration_seconds(self) -> float:
        return self.frames / self.sample_rate

    def to_dict(self) -> dict:
        result = asdict(self)
        result["path"], result["receipt_path"] = str(self.path), str(self.receipt_path)
        result["track_receipts"] = [item.to_dict() for item in self.track_receipts]
        result["duration_seconds"] = self.duration_seconds
        result["audio_clips"] = list(self.audio_clips)
        if self.resampling is None:
            result.pop("resampling")
        if self.stereo_routing is None:
            result.pop("stereo_routing")
        if self.section_range is None:
            result.pop("section_range")
        if self.wav_encoding is None:
            result.pop("wav_encoding")
            result.pop("signal_levels")
        return result


def _guard_soundfont_channels(track):
    source_channels = {event.message.get("channel", 0) for event in track.events
                       if not event.is_meta and event.message["type"] in CHANNEL_MESSAGES}
    if len(source_channels) > 1:
        raise InstrumentError(f"Track {track.name!r} contains multiple MIDI channels; "
                              "split this track by MIDI channel before assigning one instrument.")


def _render_projection(project: Project, track: Track, instrument: SoundFontInstrument,
                       tail_seconds: float) -> Project:
    """Preserve channel performance except for the explicitly assigned program.

    Collapsing unrelated source channels would alter controller semantics, so a
    multi-channel SMF track must be split before assigning one instrument.
    SysEx may reset routing or select unrequested presets and is rejected here;
    the original MIDI and the legacy whole-file renderer retain those messages.
    """
    _guard_soundfont_channels(track)
    channel = instrument.channel
    events = [
        MidiEvent(0, {"type": "control_change", "channel": channel,
                      "control": 0, "value": instrument.bank // 128}),
        MidiEvent(0, {"type": "control_change", "channel": channel,
                      "control": 32, "value": instrument.bank % 128}),
        MidiEvent(0, {"type": "program_change", "channel": channel,
                      "program": instrument.program}),
    ]
    for original in track.events:
        event = deepcopy(original)
        kind = event.message["type"]
        if kind == "sysex":
            raise InstrumentError(f"Track {track.name!r} has SysEx. Assigned-preset rendering "
                                  "requires an explicit SysEx-free performance; MIDI export retains it.")
        if (kind in {"program_change", "end_of_track"}
                or kind == "control_change" and event.message["control"] in {0, 32}):
            continue
        if not event.is_meta and kind in CHANNEL_MESSAGES:
            event.message["channel"] = channel
        events.append(event)
    # End the finite offline performance, including notes missing a note-off.
    for controller in (64, 66, 123):
        events.append(MidiEvent(project.midi_duration_ticks, {"type": "control_change",
                           "channel": channel, "control": controller, "value": 0}))
    end_tick = max(project.duration_ticks,
                   project.tempo_map.to_tick(project.duration_seconds + tail_seconds) + 2)
    events.append(MidiEvent(end_tick, {"type": "end_of_track"}, True))
    events.sort(key=lambda event: event.tick)
    result = Project.from_dict(project.to_dict())
    result.tracks = [Track(name=track.name, id=track.id, events=events)]
    result.source_midi = None
    return result


def _backend_identity(executable: Path, scratch: TemporaryDirectory,
                      timeout_seconds: float, cancelled) -> dict:
    response = run_process([executable, "--version"], cwd=scratch.path,
                           env=scratch.environment(), timeout_seconds=min(timeout_seconds, 10),
                           cancelled=cancelled)
    versions = re.findall(r"FluidSynth (?:runtime|executable) version ([0-9][^\s]*)",
                          response.output_tail)
    if response.returncode or not versions:
        raise RenderError("Cannot identify FluidSynth executable/runtime version.\n" + response.output_tail)
    parsed = [re.match(r"(\d+)\.(\d+)\.(\d+)", version) for version in versions]
    if any(match is None or tuple(map(int, match.groups())) < (2, 4, 4) for match in parsed):
        raise RenderError("Assigned-track rendering requires FluidSynth 2.4.4 or newer; "
                          "older percussion-bank selection is not qualified.")
    return {"name": "fluidsynth", "versions": versions,
            "executable_sha256": file_sha256(executable),
            "sample_type": "double" if "Sample type=double" in response.output_tail else "float"}


def _cached_pcm(path: Path, receipt: Path, key: str, sample_rate: int, frames: int) -> str | None:
    if path.is_symlink() or receipt.is_symlink():
        raise RenderError("Refusing symbolic-link render cache entries.")
    if not path.is_file() or not receipt.is_file():
        return None
    try:
        if receipt.stat().st_size > 4 * 1024 * 1024:
            return None
        record = json.loads(receipt.read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("schema_version") != RENDER_SCHEMA
                or record.get("cache_key") != key or record.get("frames") != frames
                or record.get("sample_rate") != sample_rate or record.get("channels") != 2
                or _digest(record.get("identity")) != key):
            return None
        if _validate_wave(path, sample_rate) != (frames, 2):
            return None
        digest = file_sha256(path)
        return digest if digest == record.get("sha256") else None
    except (OSError, UnicodeError, ValueError, RenderError):
        return None


def _trim_pcm(source: Path, destination: Path, sample_rate: int, frames: int, cancelled) -> None:
    actual, _ = _validate_wave(source, sample_rate)
    if actual < frames:
        raise RenderError(f"FluidSynth returned {actual} frames; the requested performance needs {frames}.")
    with wave.open(str(source), "rb") as reader, wave.open(str(destination), "wb") as writer:
        writer.setparams((2, 2, sample_rate, frames, "NONE", "not compressed"))
        remaining = frames
        while remaining:
            _cancel(cancelled)
            count = min(remaining, 65_536)
            writer.writeframesraw(reader.readframes(count))
            remaining -= count


def _render_track(project, track, instrument, mix, *, cache, backend, executable,
                  frames, sample_rate, tail_seconds, timeout_seconds, cancelled) -> TrackRenderReceipt:
    projection = _render_projection(project, track, instrument, tail_seconds)
    identity = {"render_schema": RENDER_SCHEMA,
                "events": [event.to_dict() for event in projection.tracks[0].events],
                "ticks_per_beat": project.ticks_per_beat,
                "tempo_changes": [change.to_dict() for change in project.tempo_changes],
                "meter_changes": [change.to_dict() for change in project.meter_changes],
                "instrument": {key: value for key, value in instrument.to_dict().items() if key != "path"},
                "backend": backend, "settings": ENGINE_SETTINGS,
                "sample_rate": sample_rate, "frames": frames, "tail_seconds": tail_seconds}
    key = _digest(identity)
    pcm_path, receipt_path = cache / f"{key}.wav", cache / f"{key}.json"
    digest = _cached_pcm(pcm_path, receipt_path, key, sample_rate, frames)
    cache_hit = digest is not None
    if not cache_hit:
        scratch = TemporaryDirectory(dir=cache, prefix="tm-track-")
        with scratch as folder:
            directory = Path(folder)
            # Pin the worker input to the inspected content; a concurrently
            # edited source cannot silently produce a cache entry for old bytes.
            bank = directory / "instrument.sf2"
            shutil.copyfile(instrument.path, bank)
            if file_sha256(bank) != instrument.sha256:
                raise InstrumentError("SoundFont changed while copying it to the worker. Reassign and retry.")
            midi = export_midi(projection, directory / "performance.mid", text_encoding="utf-8")
            config = directory / "fluidsynth.conf"
            config.write_text("# Isolated TuneMoves render; no user configuration.\n", encoding="utf-8")
            raw = directory / "native.wav"
            command = [str(executable), "-ni", "-f", str(config), "-F", str(raw),
                       "-T", "wav", "-O", "s16", "-E", "little", "-r", str(sample_rate), "-L", "1"]
            for setting, value in ENGINE_SETTINGS.items():
                command += ["-o", f"{setting}={value}"]
            command += [str(bank), str(midi)]
            response = run_process(command, cwd=directory, env=scratch.environment(),
                                   timeout_seconds=timeout_seconds, cancelled=cancelled)
            if response.returncode or "fluidsynth: error:" in response.output_tail.lower():
                raise RenderError(f"FluidSynth failed on track {track.name!r} (code {response.returncode}).\n"
                                  + response.output_tail)
            staged = directory / "track.wav"
            _trim_pcm(raw, staged, sample_rate, frames, cancelled)
            digest = file_sha256(staged)
            _cancel(cancelled)
            _publish(staged, pcm_path, True)
            write_json_atomic(receipt_path, {"schema_version": RENDER_SCHEMA, "cache_key": key,
                "sha256": digest, "frames": frames, "sample_rate": sample_rate, "channels": 2,
                "identity": identity, "worker_output_tail": response.output_tail})
    return TrackRenderReceipt(track.id, track.name, key, cache_hit, pcm_path, receipt_path,
                              digest, frames, mix.gain_db, instrument.to_dict())


def _mixdown(receipts: list[TrackRenderReceipt], destination: Path, sample_rate: int,
             frames: int, master_gain_db: float, cancelled, audio_clips=(), *, window=None, stems=None,
             encoding="pcm16", resampler="linear") -> StereoSignal:
    with ExitStack() as stack:
        readers = [stack.enter_context(wave.open(str(item.path), "rb")) for item in receipts]
        audio = AudioMixer(audio_clips, sample_rate, stack, master_gain_db, lambda: _cancel(cancelled),
                           resampler=resampler)
        stream = stack.enter_context(destination.open("xb"))
        start, end = window or (0, frames)
        writer = StereoWriter(stream, encoding, sample_rate, end - start)
        for reader in readers:
            if start:
                reader.setpos(start)
        audio_ids = tuple(dict.fromkeys(clip.track_id for clip in audio_clips)) if stems else ()
        gains = [10 ** ((item.gain_db + master_gain_db) / 20) for item in receipts]
        remaining = end - start
        while remaining:
            _cancel(cancelled)
            count = min(remaining, 8192)
            total = [0.0] * (count * 2)
            for item, reader, gain in zip(receipts, readers, gains, strict=True):
                values = array("h", reader.readframes(count))
                if sys.byteorder != "little":
                    values.byteswap()
                if len(values) != len(total):
                    raise RenderError("Cached PCM changed or truncated during mixdown.")
                for index, value in enumerate(values):
                    total[index] += value * gain
                if stems is not None:
                    stems.write("track", item.track_id, values, gain=gain)
            contributions = {tid: array("d", [0]) * (count * 2) for tid in audio_ids} if stems else None
            audio.add_block(total, end - remaining, count, contributions=contributions)
            if contributions is not None:
                for tid, data in contributions.items():
                    stems.write("track", tid, data)
            writer.write(total)
            remaining -= count
        audio.verify()
        return writer.finish()


def _guard_sysex(project):
    if any(event.message["type"] == "sysex" for track in project.tracks for event in track.events):
        raise InstrumentError("The project contains SysEx, including possible global instrument resets. "
                              "Assigned-preset rendering requires an explicitly SysEx-free performance; "
                              "original MIDI export and the legacy whole-file renderer preserve it.")


def _section_window(project, section_id, sample_rate):
    if section_id is None:
        return None, None
    section = section_by_id(project, section_id)
    first, last = section.sample_range(project, sample_rate)
    if not 0 <= first < last <= project.duration_samples(sample_rate):
        raise ValueError("The section must cover at least one sample and end inside authored project audio.")
    return (first, last), {**section.to_dict(), "start_sample": first, "end_sample": last}


def _track_scope(project, strips, buses):
    """The render and read-only preflight use the same mute/solo/send decisions."""
    mixes = [TrackMix.from_track(track) for track in project.tracks]
    any_solo = any(mix.solo for mix in mixes)
    for track, mix in zip(project.tracks, mixes, strict=True):
        strip = strips[track.id]
        bid = strip.bus_id
        if (bid is not None and buses[bid].mute
                and not any(send.enabled and not buses[send.bus_id].mute for send in strip.sends)):
            yield track, mix, None, {"track_id": track.id, "reason": "muted bus", "bus_id": bid}
            continue
        if mix.mute or any_solo and not mix.solo:
            yield track, mix, None, {"track_id": track.id, "reason": "muted" if mix.mute else "not soloed"}
            continue
        if CLIPS in track.metadata:
            if track_clips(track):
                yield track, mix, "audio", None
            else:
                yield track, mix, None, {"track_id": track.id, "reason": "no clips"}
            continue
        if FrozenTrack.from_track(track) is not None:
            yield track, mix, "frozen", None
            continue
        if any(not event.is_meta and event.message["type"] == "note_on"
               and event.message.get("velocity", 64) > 0 for event in track.events):
            yield track, mix, "instrument", None
        else:
            yield track, mix, None, {"track_id": track.id, "reason": "no notes"}


def _instrument(track, *, verify_asset=True):
    try:
        cls = VST3Instrument if (track.instrument or {}).get("kind") == "vst3" else SoundFontInstrument
        return cls.from_dict(track.instrument, verify_asset=verify_asset)
    except InstrumentError as exc:
        raise type(exc)(f"Track {track.name!r}: {exc}") from exc


def _output_identity(project, destination, cache, overwrite):
    destination = Path(destination).expanduser().absolute()
    if destination.suffix.lower() != ".wav" or destination.is_symlink():
        raise ValueError("Choose an ordinary .wav destination, not a symbolic link.")
    if destination.is_dir() or destination.exists() and not overwrite:
        raise FileExistsError(f"Render already exists: {destination}. Choose a new file or explicitly allow replacement.")
    if destination.resolve().is_relative_to(cache.resolve()):
        raise ValueError("Master output must be outside the track cache directory.")
    protect_audio_source(project, destination)
    return destination


def _protect_instrument(instrument, destination, cache):
    path = instrument.path.resolve()
    if (destination is not None and path == destination.resolve()
            or isinstance(instrument, VST3Instrument) and instrument.path.is_dir()
            and (destination is not None and destination.resolve().is_relative_to(path)
                 or cache.resolve().is_relative_to(path))):
        raise ValueError("Master output or cache must not replace an input instrument.")


def _render_frames(project, sample_rate, tail_seconds, frozen_frames=()):
    frames = max(project.duration_samples(sample_rate) + round(tail_seconds * sample_rate),
                 max(frozen_frames, default=0))
    if not 1 <= frames <= (0xFFFFFFFF - 44) // 4:
        raise ValueError("Render duration must fit a non-empty standard PCM WAV.")
    return frames


def render_project(project: Project, destination: str | Path, *, cache_dir: str | Path | None = None,
                   executable: str | Path | None = None, sample_rate: int = 48_000,
                   tail_seconds: float = 2.0, timeout_seconds: float = 300,
                   overwrite: bool = False, cancelled: Callable[[], bool] | None = None,
                   master_gain_db: float = 0.0,
                   vst_python: str | Path | None = None,
                   spatial_format: str | None = None,
                   section_id: str | None = None, encoding: str = "pcm16", resampler: str = "linear",
                   _stems=None) -> ProjectRenderResult:
    """Render assigned tracks to a bounded-tail stereo WAV and a durable receipt.

    Mute/solo/gain come from ``track.metadata['mixer']``. Cache reuse still
    verifies the source bank, cache receipt, WAV shape and SHA-256. A new receipt
    is prepared beside the destination before atomically publishing the master;
    failures before publication leave an existing master untouched. The unique
    receipt records an output hash, so interrupted publication is detectable.
    """
    require_int(sample_rate, "sample_rate", 8_000, 96_000)
    tail_seconds = _number(tail_seconds, "tail_seconds", 0, 120)
    timeout_seconds = _number(timeout_seconds, "timeout_seconds", 0.01, 86_400)
    master_gain_db = _number(master_gain_db, "master_gain_db", -120, 24)
    if type(overwrite) is not bool or cancelled is not None and not callable(cancelled):
        raise ValueError("overwrite must be boolean; cancelled must be a callable or None.")
    if spatial_format is not None:
        from .spatial import ADM_FORMATS, FORMATS
        if spatial_format not in FORMATS:
            raise ValueError("Unsupported spatial output format.")
        if spatial_format in ADM_FORMATS and sample_rate != 48000:
            raise ValueError("ADM interchange requires 48 kHz.")
    resampling = describe_resampler(resampler)
    if encoding not in ENCODINGS:
        raise ValueError("Choose pcm16, pcm24 or float32 for stereo WAV.")
    if encoding != "pcm16" and (spatial_format is not None or _stems is not None):
        raise ValueError("Select WAV encoding for an ordinary stereo master, not spatial output or the stem reference.")
    if _stems is not None and spatial_format is not None:
        raise ValueError("Mix stems support stereo WAV only.")
    _cancel(cancelled)
    project = Project.from_dict(project.to_dict())
    _guard_sysex(project)
    cache = Path(cache_dir).expanduser().absolute() if cache_dir is not None else cache_directory() / "renders"
    destination = _output_identity(project, destination, cache, overwrite)
    if section_id is not None and spatial_format is not None:
        raise ValueError("Section export supports stereo WAV only, not spatial or ADM interchange.")
    window, section_range = _section_window(project, section_id, sample_rate)
    from tunemoves.core.inserts import master_inserts, validate_insert_rate

    from tunemoves.core.mix_routing import master_gain_points

    master_points = master_gain_points(project)
    buses = mix_buses(project)
    strips = {track.id: StereoStrip.from_track(track) for track in project.tracks}
    master_chain = master_inserts(project)
    validate_insert_rate(master_chain, sample_rate)
    master_active = any(item.enabled for item in master_chain)
    if master_active and spatial_format is not None:
        raise ValueError("Active master inserts require ordinary stereo WAV. Bypass them before spatial output.")
    routed = any(strip.active for strip in strips.values()) or master_active or bool(master_points)
    if routed and spatial_format is not None:
        raise ValueError("Stereo mixer routing, balance, gain automation and inserts require ordinary stereo WAV (including sends). "
                         "Clear the stereo routing and curves before using the spatial renderer.")
    selected, selected_audio, selected_frozen, skipped = [], [], [], []
    for track, mix, kind, skip in _track_scope(project, strips, buses):
        if skip is not None:
            skipped.append(skip)
        elif kind == "audio":
            selected_audio.append((track, mix))
        elif kind == "frozen":
            freeze = FrozenTrack.from_track(track)
            freeze.check_for_render(project, track, sample_rate)
            asset = freeze.asset
            clip = AudioClip(asset.id, asset.id, 0, 0, asset.frames, label="Frozen instrument")
            selected_frozen.append((PlacedClip(track.id, asset, clip, 0, asset.frames, mix.gain_db), freeze))
        else:
            instrument = _instrument(track)
            _protect_instrument(instrument, destination, cache)
            selected.append((track, instrument, mix))
    if not selected and not selected_audio and not selected_frozen:
        raise ValueError("No audible note tracks or audio clips: check instruments, notes, mute and solo.")
    clips = placed_clips(project, selected_audio, sample_rate)
    clips.extend(placed for placed, _ in selected_frozen)
    frames = _render_frames(project, sample_rate, tail_seconds, (placed.end for placed, _ in selected_frozen))
    if spatial_format is None:
        first, last = window or (0, frames)
        file_size(encoding, last - first)
    if _stems is not None:
        active = {track.id for track, _, _ in selected} | {clip.track_id for clip in clips}
        direct = [("track", t.id, t.name) for t in project.tracks if t.id in active and strips[t.id].bus_id is None]
        bus_ids = {strips[tid].bus_id for tid in active}
        bus_ids.update(send.bus_id for tid in active for send in strips[tid].sends if send.enabled)
        returns = [("bus", bid, bus.name) for bid, bus in buses.items() if bid in bus_ids and not bus.mute]
        first, last = window or (0, frames)
        delta = [("master_delta", "master", "Master rack difference")] if master_active and (direct or returns) else []
        _stems.prepare((*direct, *returns, *delta), sample_rate, last - first)
    if cache.is_symlink() or cache.is_junction():
        raise ValueError("Render cache must be an ordinary directory, not a link or junction.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    scratch = TemporaryDirectory(dir=destination.parent, prefix="tm-master-")
    prepared_receipt = None
    published = False
    with scratch as folder:
        try:
            has_sf = any(isinstance(instrument, SoundFontInstrument) for _, instrument, _ in selected)
            has_vst = any(isinstance(instrument, VST3Instrument) for _, instrument, _ in selected)
            executable_path = FluidSynthRenderer(executable)._resolve_executable() if has_sf else None
            backend = (_backend_identity(executable_path, scratch, timeout_seconds, cancelled)
                       if has_sf else {})
            receipts = []
            for track, instrument, mix in selected:
                common = dict(cache=cache, frames=frames, sample_rate=sample_rate,
                              tail_seconds=tail_seconds, timeout_seconds=timeout_seconds,
                              cancelled=cancelled)
                if isinstance(instrument, VST3Instrument):
                    receipts.append(render_vst3_track(project, track, instrument, mix,
                                                     python=vst_python, **common))
                else:
                    receipts.append(_render_track(project, track, instrument, mix,
                                                  backend=backend, executable=executable_path, **common))
            backend_name = 'mixed' if has_sf and has_vst else 'vst3' if has_vst else 'fluidsynth'
            if has_vst:
                backend = {'name': backend_name, 'fluidsynth': backend if has_sf else None,
                           'vst3': 'pedalboard; see per-track receipts'}
            if clips:
                backend_name = 'mixed' if selected else 'audio'
                backend = {'name': backend_name, 'instruments': backend if selected else None,
                           'audio': 'verified WAV sources'}
            _cancel(cancelled)
            master = Path(folder) / "master.wav"
            spatial = None
            signal = None
            dynamics = {}
            channels = 2
            if spatial_format is None:
                if routed:
                    from .mix_routing import mix_stereo

                    signal = mix_stereo(project, receipts, clips, strips, buses, master, sample_rate,
                                        frames, master_gain_db, lambda: _cancel(cancelled), window=window,
                                        stems=_stems, encoding=encoding, resampler=resampler, dynamics=dynamics,
                                        master_chain=master_chain)
                else:
                    signal = _mixdown(receipts, master, sample_rate, frames, master_gain_db, cancelled,
                                      clips, window=window, stems=_stems, encoding=encoding, resampler=resampler)
                expected_frames = window[1] - window[0] if window else frames
                verify_stereo(master, encoding, sample_rate, expected_frames, lambda: _cancel(cancelled))
                clipped = signal.clipped_samples
            else:
                from .spatial import render_spatial
                clipped, channels, spatial = render_spatial(
                    project, receipts, clips, master, sample_rate, frames, spatial_format,
                    master_gain_db, lambda: _cancel(cancelled), resampler=resampler)
            # Detect edits to cached files during streaming before publication.
            if any(file_sha256(item.path) != item.sha256 for item in receipts):
                raise RenderError("Cached PCM changed during mixdown. Retry to rebuild the affected entry.")
            digest = file_sha256(master)
            receipt_path = destination.with_name(destination.name + f".{uuid4().hex}.render.json")
            result = ProjectRenderResult(destination, receipt_path, sample_rate,
                        window[1] - window[0] if window else frames, channels,
                        backend_name, not clips and all(item.cache_hit for item in receipts), tuple(receipts),
                        clipped, digest, project.id, project.revision, tail_seconds,
                        tuple(item.receipt() for item in clips), spatial,
                        {"buses": [bus.to_dict() for bus in buses.values()],
                         "strips": {tid: strip.to_dict() for tid, strip in strips.items() if strip.active},
                         "automation_interpolation": "linear amplitude in output samples",
                         **({"balance_interpolation": "linear balance in output samples"}
                            if any(strip.balance_keyframes for strip in strips.values())
                            or any(bus.balance_keyframes for bus in buses.values()) else {}),
                         **({"master_gain_keyframes": [{"tick": p.tick, "gain_db": p.gain_db}
                                                       for p in master_points]} if master_points else {}),
                         **({"dynamics": dynamics} if dynamics else {}),
                         **({"master_inserts": [item.to_dict() for item in master_chain],
                             "master_insert_order": "master input trim, then inserts, then WAV encoding"}
                            if master_chain else {}),
                         **({"send_taps": "after track inserts; pre or post track fader and balance"}
                            if any(strip.sends for strip in strips.values()) else {}),
                         **({"insert_order": "track pre-fader, then bus pre-fader; dry instrument caches"}
                            if any(strip.inserts for strip in strips.values())
                            or any(bus.inserts for bus in buses.values()) else {})} if routed or master_chain else None,
                        section_range, encoding if signal is not None else None,
                        signal.to_dict() if signal is not None else None, resampling)
            write_json_atomic(receipt_path, {"schema_version": RENDER_SCHEMA,
                "kind": "tunemoves-render-receipt", **result.to_dict(), "backend_identity": backend,
                "master_gain_db": master_gain_db, "skipped_tracks": skipped,
                **({"frozen_tracks": [{"track_id": placed.track_id, **freeze.to_dict()}
                                      for placed, freeze in selected_frozen]} if selected_frozen else {}),
                "project_sha256": _digest(project.to_dict()),
                "publication_contract": "Verify output sha256; receipt is prepared before atomic WAV publication."})
            prepared_receipt = receipt_path
            _cancel(cancelled)
            _publish(master, destination, overwrite)
            published = True
            return result
        finally:
            if prepared_receipt is not None and not published:
                prepared_receipt.unlink(missing_ok=True)
