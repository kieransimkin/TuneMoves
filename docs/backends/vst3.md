# VST3 offline instrument worker (development increment)

The existing assigned-track renderer can now select either FluidSynth or a VST3
instrument, and combine their stereo PCM tracks using the same mixer and atomic
master publication. This is an **offline Windows-qualified instrument workflow** for the reference synth below,
not a general-purpose live VST host or a release of version 0.3.

## Installation on Windows

Use a native Windows Python environment (not WSL) compatible with the installed
plugins' architecture. The optional worker uses [Spotify Pedalboard](https://spotify.github.io/pedalboard/reference/pedalboard.html).
No plugin or host is downloaded automatically. Pedalboard is GPL-3.0 licensed;
third-party instruments retain their own licences. Only scan or load plugins
whose executable code you trust, including when opening projects from elsewhere.
A separate worker isolates crashes/timeouts; **it is not a security sandbox**.
The core uv lock remains unchanged: install the optional host into a separate
native Python environment explicitly. Example in PowerShell (from the checkout):

```powershell
uv venv --python 3.12 .vst-host
uv pip install --python .vst-host\Scripts\python.exe pedalboard==0.9.23
$env:TUNEMOVES_VST_PYTHON = (Resolve-Path .vst-host\Scripts\python.exe).Path
uv run --no-sync tunemoves vst-scan
uv run --no-sync tunemoves vst-scan 'C:\Program Files\Common Files\VST3' --probe
```

The default scan enumerates candidates without executing them. `--probe` loads
plugin names in one supervised process per candidate; failures are reported per
path rather than aborting the scan. Pass one or more custom directories or
individual `.vst3` paths if required. No directory symlinks are followed; linked
bundle entries are currently rejected. Use `--timeout` to bound each probe.

## Assign and render

Use `tunemoves show PROJECT` to find the track UUID; select a plugin class by its
exact discovered name. `--preset` optionally loads an existing `.vstpreset` file.
The CLI captures raw state in a separate process and saves it in the project,
using the existing revision-guarded command. State is limited to 4 MiB per plugin.

```powershell
uv run --no-sync tunemoves assign-vst3 projects/demo.tunemoves.json --track TRACK_UUID --plugin 'C:\path\Synth.vst3' --name 'Synth' --output projects/vst.tunemoves.json
uv run --no-sync tunemoves render projects/vst.tunemoves.json renders/vst.wav --tail 2
```

All audible note tracks need an assignment (either VST3 or SoundFont); mute the
others if you only want to audition one. `--python` on scan/assign and
`--vst-python` on render override the environment variable; the default is the
current interpreter. The project's state is restored in a fresh host process
on every render. The bundle content hash detects missing or changed plugins;
reassign explicitly after an update or move. Plugin-specific external sample
libraries and licence state are not captured by the bundle hash. Keep the
original preset and dependencies backed up.

The PPQ tempo map determines note/controller sample positions, including tempo
changes. MIDI channels and expression messages remain intact; program-change
messages may change a plugin's restored preset. SysEx is rejected by the existing
assigned-render path. Sustain, sostenuto and all-notes-off messages terminate
the finite performance before its release tail. The offline host prerolls one
512-sample block so a plug-in that ignores its initial MIDI block does not
drop the first note. The worker removes that block from the PCM and records
the count in the track receipt. The exported sample clock and length are
unchanged; this is not plug-in latency compensation. Output must be finite stereo
16-bit PCM at the requested sample rate and exact frame count. The full-buffer
host path is bounded to 32 Mi frames (about 11.6 minutes at 48 kHz, including
release tail); this is not a cap on native plugin allocations. Track clipping
is recorded in the receipt separately from master clipping.

VST track PCM and receipts are stored beside existing track caches. For now,
**VST tracks are rendered fresh every time**: randomness, external libraries and
native dependency state mean a content hash alone does not establish repeatable
output. SoundFont cache behavior is unchanged. Mixer-only edits rerender VST
tracks; VST PCM/receipt pairs may be removed when not in use. Raw plugin state
is kept out of render receipts and timeline snapshots; receipt identity includes
its digest instead. Failure, cancellation and missing-plugin errors preserve an
existing master. The desktop can use the existing background render service for
saved assignments with the host environment configured; use the Instruments menu for VST3 assignments and recovery.

## Desktop workflow and moved plug-ins

Open **Instruments → VST3 instruments**. Choose a MIDI track and a plug-in.
Listing installations does not load code. **Scan selected plug-in** probes
the explicitly chosen file or bundle in a bounded worker. Choose an
instrument class, optionally choose a preset, then **Capture and assign**.
A native editor window is not required.

If the original file or bundle moved, select its new location and choose
**Relink identical plug-in**. TuneMoves hashes the full original assignment
type (whole bundle or standalone file) and updates only its path. It does
not execute plug-in code, recapture the preset, accept a changed binary, or
modify the saved project file automatically. If you intentionally upgraded
to different bytes, capture a new assignment explicitly. The desktop edit
can be undone. A missing audible plug-in still stops rendering rather than
silently changing the mix.

```powershell
tunemoves vst-status original.tunemoves.json
tunemoves relink-vst3 original.tunemoves.json --track TRACK_UUID --plugin 'D:\VST3\Synth.vst3' --output recovered.tunemoves.json
```

On Windows, the worker selects the host-architecture binary inside a standard
bundle where present. The saved assignment and verification still refer to
the full bundle.

## Qualification and outstanding work

The portable tests cover discovery, bundle hashing, command/save/reopen,
performance scheduling, state preservation, synthetic PCM mixdown, mixed backend
cache behavior, invalid native file rejection, and preservation of existing output.
Synthetic workers do not prove native instrument compatibility. The optional real
instrument test requires an installed instrument with a non-silent default preset:

```powershell
$env:TUNEMOVES_TEST_VST3 = 'C:\path\Synth.vst3'
$env:TUNEMOVES_TEST_VST3_NAME = 'Synth'
uv run --no-sync python scripts/check.py -- tests/test_vst3.py
```

The optional native gate now checks both 44.1 and 48 kHz, confirms signal in
the first note window and after a tempo change, and verifies relinking still
uses the captured state. With Qt installed it also drives the desktop's real
Scan and Capture actions, saves the assignment and reopens it. Set
`TUNEMOVES_TEST_VST3_PRESET` for a known sounding preset if needed. For a
portable instrument that needs sibling factory files, optionally set
`TUNEMOVES_TEST_VST3_COMPANION` to that directory (for example, SurgeXTData
in the official portable Surge XT package). It is copied only into owned
test scratch for the relocation check; the application does not bundle or
relocate a plug-in's companion data.

Still outstanding: wider plugin and macOS qualification; class IDs
beyond the host's name selector; native editor and parameter UI; plugin-side host
BPM/PPQ transport (different from MIDI event timing), sample-accurate parameter
automation, reported latency compensation, streaming long renders and native
multi-bus/live audio. Pedalboard's documented instrument processing interface
provides MIDI timestamps and a duration, not the full transport API required by
those gates. A richer native host must implement them before closing WP03.

### Verification of this increment

Linux / Python 3.13.5, Pedalboard 0.9.23: `scripts/check.py --full-suite`
returned **91 passed, 10 skipped**. Six new passing cases include real host
rejection of an invalid plugin file and a subprocess protocol/PCM test using a
synthetic Pedalboard API fixture (not a native VST3 instrument). The ten skipped
cases comprise five missing FlowProviders dependency tests, four absent real
FluidSynth tests, and one actual VST3 instrument qualification. This environment
has no native Windows access, Qt desktop runtime or installed VST3 instrument.
No new package release is claimed; version and core dependency lock are unchanged.

### Windows reference proof

Dragon, Windows x64, Python 3.12 and Pedalboard 0.9.23: the official portable
[OB-Xf 1.0.3](https://github.com/surge-synthesizer/OB-Xf/releases/tag/v1.0.3)
bundle scanned, captured a preset, reopened it from a saved project, and
rendered an audible two-note score with a tempo change and a 0.3 s tail.
An intentionally missing assignment preserved the existing WAV. A
byte-identical relocated bundle rendered again with the saved state.
This is a single plug-in qualification, not a compatibility guarantee.


### Windows first-note regression (21 December 2026)

On Dragon with Pedalboard 0.9.23, the official portable
[Surge XT 1.3.4](https://github.com/surge-synthesizer/releases-xt/releases/tag/1.3.4)
scanned and captured state but exported silence for a note placed at sample
zero. The later note was present. A silent startup block restored the first
note. The tested two-note score plus 300 ms tail is exactly 101,430 frames at
44.1 kHz and 110,400 at 48 kHz. Repeat with the official portable factory data
present when relocating Surge XT. The OB-Xf 1.0.3 reference also renders both
notes at both rates and reopens from the desktop workflow. These are offline
checks, not native host-tempo, driver or timing-compensation qualification.
