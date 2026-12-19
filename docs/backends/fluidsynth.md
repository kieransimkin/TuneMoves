# Assigned SoundFont instruments and cached rendering

Implementation and qualification snapshot: **19 December 2026**.

TuneMoves can render an instrument assignment on each MIDI track into a stereo
master WAV. It uses an independently installed FluidSynth executable and a
SoundFont selected by the user. Assigned mode requires **FluidSynth 2.4.4 or
newer**, including its runtime library; earlier percussion-bank selection is
not qualified and had a documented upstream correction.[6] Each audible track receives its own process,
bank copy, MIDI performance and synth state. Two tracks using MIDI channel 0
therefore retain independent presets and controller state.

This is an offline SoundFont backend. VST3/CLAP hosting, plugin scanning,
realtime scheduling, audio-device latency qualification and native Windows
instrument testing remain separate work. No hosted provider or Stemlab process
is involved in this deterministic instrument-rendering path.

## Assignments and missing assets

`tunemoves.instruments.inspect_soundfont(path)` returns a tuple of
`SoundFontPreset` records with `name`, `bank`, `program` and `to_dict()`.
The bounded RIFF reader inventories actual preset headers without loading the
sample pool. FluidSynth performs sample decoding during the render.

Create a validated assignment with:

```python
from tunemoves.instruments import soundfont_instrument

instrument = soundfont_instrument(
    "/absolute/path/to/instruments.sf2", bank=0, program=0, channel=0
)
# Apply through ProjectSession.assign_instrument / the command controller.
```

The saved `Track.instrument` object has these exact fields:

```json
{
  "kind": "soundfont",
  "schema_version": 1,
  "path": "/absolute/path/to/instruments.sf2",
  "sha256": "<64 lowercase hexadecimal characters>",
  "bank": 0,
  "program": 0,
  "channel": 0
}
```

Bank/program/channel are zero based: bank 0–16383, program 0–127 and channel
0–15. A channel displayed as 1 in a conventional MIDI interface is stored as 0.
The path identifies the selected asset; its SHA-256 identifies its contents.
Absolute paths deliberately fail after a move to another computer until the
user relinks/reassigns the bank. There is no filename-based search, default bank
download, changed-file acceptance or missing-preset fallback.

Before rendering **and before cache reuse**, the service checks that every
audible track has a supported assignment, that its bank still exists, that the
complete bank hash agrees and that the requested bank/program is present.
`MissingInstrumentError` and `InstrumentAssetError` derive from
`InstrumentError`, which derives from `ValueError`, for actionable UI/CLI errors.
An inaudible muted/unselected track does not need an installed bank.

## MIDI semantics and bounded tails

An assignment deliberately selects one preset for the entire track. The render
projection replaces source program changes and bank-select controllers with
the assigned bank/program, and maps channel voice messages to the assigned
channel. It preserves note-on/off, release velocities, sustain, other
controllers, pitch bend, polyphonic pressure and channel pressure. The saved
project and normal MIDI export retain their original events.

A single source track containing several MIDI channels must first be split by
channel; otherwise remapping its controllers would combine independent states.
The service rejects such a track with that explicit instruction. Project SysEx
is also rejected, including resets held on a conductor/meta-only track. This
prevents a global reset from silently overriding the selected preset. The
legacy whole-file adapter remains available for complete-file MIDI semantics.

The project tempo map governs event timing. Each rendered track spans the
complete project duration so caches and the final mix share a sample origin.
At the project boundary, generated sustain/sostenuto-off and all-notes-off
messages release held notes; the requested tail follows. This bounds unfinished
notes rather than waiting indefinitely. Source MIDI is unchanged.

FluidSynth's fast renderer runs its MIDI player until the player finishes; its
native end behavior can extend beyond the MIDI terminator. TuneMoves therefore
extends the worker MIDI terminator, verifies the full native WAV and trims it
to the exact requested frame count. `tail_seconds` defaults to 2 and accepts
0–120; it is a deliberate output boundary, not automatic estimation of reverb
decay. Voices still sounding at that boundary are truncated. Reverb and chorus
are disabled in this first dry-instrument backend. The fixed settings also
select sample-clock timing, MMA bank selection, gain 0.2 and one synth CPU core.
These choices are recorded in every cache receipt.[1][2][3]

## Mixer and Python API

Track mixer state is saved under `track.metadata["mixer"]`:

```json
{"gain_db": -6.0, "mute": false, "solo": false}
```

Missing fields mean 0 dB/unmuted/not soloed. Track gain accepts −96 through
+12 dB, matching the core/UI contract. Mute wins over solo; when any track is
soloed, other tracks are excluded. The master is a straight stereo sum with an
optional master gain. The mixer reports the number of PCM samples clipped to
the 16-bit output range; it does not silently normalize the result or claim
loudness/true-peak analysis. Music analysis remains Stemlab's responsibility.

```python
from threading import Event
from tunemoves.render import render_project

stop = Event()
result = render_project(
    project,
    "renders/master.wav",
    executable="/path/to/fluidsynth",
    sample_rate=48000,
    tail_seconds=2.0,
    timeout_seconds=300,
    overwrite=False,
    cancelled=stop.is_set,
)
print(result.path, result.receipt_path, result.duration_seconds)
print(result.cache_hit, result.clipped_samples)
print(result.to_dict())
```

The accepted sample rates are 8000–96000 Hz. Master gain is a separate backend
parameter accepting −120 through +24 dB. The timeout applies independently
to each native track worker, with a bounded 10-second backend-version probe.
Cancellation is checked between stages, during mixing and every 50 ms while a
worker runs. The supervisor stops the exact owned child/group before returning;
it does not kill by program name, request elevation or change host policy.
For POSIX teardown, completed leaders and completed output readers do not receive
an unnecessary second group signal. A still-live leader or inherited-output
writer triggers escalation; actual permission errors propagate. This supervision
is for trusted local executables, not a security sandbox against detached,
silent, deliberately uncooperative descendant processes.

`ProjectRenderResult` provides `path`, `receipt_path`, `sample_rate`, `frames`,
`channels`, `backend`, `cache_hit`, `track_receipts`, `clipped_samples`, `sha256`,
`project_id`, `project_revision`, `tail_seconds`, `duration_seconds` and
`to_dict()`. Track receipt records also provide `to_dict()`. A caller attaching
the result to an open project must check project identity/revision against the
frozen render snapshot; background completion does not authorize replacing a
newer project state.

## Cache integrity and recovery

The default cache is `platform.paths.cache_directory() / "renders"` and can be
overridden by `cache_dir`. Each track key covers its projected MIDI events,
PPQ, tempo/meter maps, output duration, instrument content hash and selection,
backend runtime/executable versions, executable hash, sample type, explicit
engine settings, sample rate and tail. The render schema versions the algorithm.
Names, revision numbers and mixer gain do not invalidate an unchanged audible
performance. Relinking identical bank bytes also preserves reuse.

A hit requires a readable JSON receipt whose canonical identity hashes to the
key, a complete stereo 16-bit PCM WAV with the right rate/frame count, and a
matching WAV SHA-256. Missing/interrupted receipts, truncated files, changed PCM
or inconsistent receipt identities cause a fresh worker render. Bank mismatch
is an error instead of a cache hit. Symbolic-link cache entries are rejected.

PCM and cache receipts publish separately and atomically. A crash between those
two writes leaves an incomplete cache pair, which fails validation and is
rebuilt. The service hashes track PCM again after streaming the mix, detecting
changes during that operation before master publication. A cache hit means all
audible tracks reused synthesis; gain/mute/solo changes still create a new master.

The final master is staged in owned storage beside the requested destination.
A uniquely named `<master.wav>.<id>.render.json` receipt is prepared there before
the WAV is atomically published. It records the frozen project hash/identity,
track receipts, backend identity, skipped tracks, clip count and master SHA-256.
Failures before publication preserve a previous master and remove this run's
prepared receipt. Existing output is protected unless overwrite is explicit.

Two independent filesystem names cannot be committed in one atomic rename.
A power loss after receipt preparation can therefore leave an orphan receipt;
the receipt's publication contract requires comparing its SHA-256 with the
actual output before treating it as current evidence. A later render does not
overwrite an earlier receipt. Cleanup failure after successful publication is
reported while retaining the complete master and receipt.

## Actual qualification

On 19 December 2026, the backend was exercised on Debian 13/Linux x86-64,
Python 3.12.16, using the official Debian FluidSynth 2.4.4 executable extracted
into owned scratch and the already available FluidSynth 2.4.4 library. No global
package installation was performed. The reproducible test bank is generated by
`tests/soundfont_factory.py` from an original sine wave; it contains separate
left/right presets and no third-party samples.

The focused render and teardown suite passed **29 tests**, including real worker tests of
both assigned channels 0 and 9, two presets on the same source channel, stereo
output, exact duration, content-identical cache reuse, CC7 isolation and sustain
after note-off. The first direct smoke produced 24000 stereo frames at 24000 Hz
(0.5 seconds of notes plus 0.5 seconds of tail), with nonzero 16-bit PCM extrema
−968 and +967 and the expected preset panning. Additional teardown regression
tests cover the observed macOS post-exit `killpg` path without pretending that
the regression fixture is a native macOS run. See the accompanying
[qualification record](fluidsynth-qualification.json) for byte identities.

Run native tests intentionally using an installed FluidSynth:

```sh
TUNEMOVES_TEST_FLUIDSYNTH=/path/to/fluidsynth \
  .venv/bin/python scripts/check.py -- tests/test_render_project.py -k native
```

Without that variable the native tests are explicitly skipped. Fixture workers
test cache/failure/transaction behavior; they do not substitute for the separate
real engine checks. This evidence does not qualify Windows/macOS FluidSynth,
arbitrary third-party SoundFonts, VST instruments, realtime devices or musical
quality. No native executable, generated bank or render is bundled in source.

### Pinned CI engine build

The Linux CI qualification step uses `scripts/build_test_fluidsynth.py` instead
of accepting an arbitrary distribution FluidSynth version. The builder pins
the official 2.4.4 commit `8a76c4f8c1cfa1476bbb3106dbfae5a6fc047fff` and verifies
the downloaded source archive SHA-256 before extraction. It builds the offline
CLI with a static FluidSynth library, so an older host `libfluidsynth` cannot be
loaded accidentally. GLib, libsndfile and compiler/build tools remain normal
system dependencies. Optional audio/network backends are disabled for this
test engine. No SoundFont is installed with the engine.

The exact builder was also executed locally using isolated build tools and
extracted development headers, with no global host changes. The resulting
runtime and executable both reported 2.4.4; dynamic linkage inspection confirmed
that the binary did not load `libfluidsynth`. All **four native instrument/CLI cases**
passed against this newly compiled executable, including the complete CLI
import/edit/split/assign/render/cache/export/reopen workflow. Its source/archive/binary
identities are recorded in the qualification JSON. This is local evidence for
the configured CI build path; the remote CI result is reported separately when
that workflow executes. Source pinning is not a claim of identical binary bytes
across compilers and operating systems.

## Primary references

1. [FluidSynth CLI manual](https://www.fluidsynth.org/wiki/UserManual/) and
   [2.4.4 fast renderer implementation](https://github.com/FluidSynth/fluidsynth/blob/v2.4.4/src/fluidsynth.c).
2. [MIDI player timing settings](https://www.fluidsynth.org/api/settings_player.html)
   and [2.4.4 end-of-song/voice handling](https://github.com/FluidSynth/fluidsynth/blob/v2.4.4/src/midi/fluid_midi.c).
3. [Synthesizer settings and bank-selection rules](https://www.fluidsynth.org/api/settings_synth.html)
   and [2.4.4 preset-selection implementation](https://github.com/FluidSynth/fluidsynth/blob/v2.4.4/src/synth/fluid_synth.c).
4. [FluidSynth SoundFont reader](https://github.com/FluidSynth/fluidsynth/blob/v2.4.4/src/sfloader/fluid_sffile.c).
5. [Official Debian package used for local qualification](https://deb.debian.org/debian/pool/main/f/fluidsynth/fluidsynth_2.4.4+dfsg-1+deb13u3_amd64.deb).
6. [Upstream percussion-channel bank-selection correction](https://github.com/FluidSynth/fluidsynth/issues/1475)
   and [merged implementation](https://github.com/FluidSynth/fluidsynth/pull/1486).
