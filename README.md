# TuneMoves

**Composition, MIDI and audio production for the DanceFlow ecosystem.**

By [Kieran Simkin](https://kieransimkin.co.uk/) ·
[DanceFlow](https://kieransimkin.co.uk/danceflow/) ·
[Songs](https://kieransimkin.co.uk/my-songs/) ·
[Contact](https://kieransimkin.co.uk/contact/)

TuneMoves brings authored music, MIDI performances, recorded sound, generated
audio and instrument rendering into one project. It is designed to grow into a
complete composition and production workspace while reusing the existing
DanceFlow tools.

**Version 0.2.0a1 adds the first editable MIDI-to-audio workflow.** It includes
guarded musical commands, undo/redo, shared-timeline note editing, saved SoundFont
instruments, background rendering, verified caches and WAV receipts. The native
realtime engine and AI model workflows remain subsequent milestones. An experimental
[offline VST3 worker](docs/backends/vst3.md) now supports CLI assignment, saved
state and mixed SoundFont/VST renders; native instrument qualification remains open.
The [spatial audio increment](docs/spatial-audio.md) adds native offline 5.1,
7.1 and 7.1.4 speaker renders, ACN/SN3D Ambisonics and tempo-mapped object
motion. The desktop Audio menu can edit spatial keyframes, audition a spatial
stereo preview and export speaker or Ambisonic PCM. Experimental polar and Cartesian ADM interchange is available for
interop testing; it is not a licensed or profile-validated Dolby Atmos master.

The [offline audio arrangement](docs/arrangement.md) supports desktop and CLI WAV
import, non-destructive clips, trims, fades, overlap and stereo mixdown with MIDI instruments.
24-bit PCM and 32-bit float WAV sources retain their precision through the mixer.

The product name is **TuneMoves**, following the naming pattern of **DanceMoves**.
The Python distribution is `danceflow-tunemoves`, the import is `tunemoves`, and
the command is `tunemoves`. Source is maintained at
[`kieransimkin/TuneMoves`](https://github.com/kieransimkin/TuneMoves). This is a
development alpha; source commits do not imply a published package release.

## What works now

| Area | Included now | Remaining production work |
| --- | --- | --- |
| Project core | Validated JSON, atomic saves, guarded revisions and bounded undo/redo | Rich asset database and persistent edit journal |
| Composition | Note/track commands, tempo edits, CLI audio clip placement, trimming and fades | Graphical clip editing, richer musical proposals and automation |
| MIDI files | Type 0/1 import/export, raw events and original-source provenance | Broader interchange, MIDI 2.0 and live-performance recording |
| MIDI devices | Optional native port enumeration and context-managed input/output APIs | Device-clock scheduling, latency compensation and playback/recording UI |
| Timeline | Canonical `react-timeline-sequence` with controlled note editing and MIDI pitch scale | Native-clock transport, arrangement clips and automation |
| Rendering | SoundFont/VST3 workers, PCM WAV clips, mixed stereo output, tails, receipts and verified instrument caches | VST3 native qualification, CLAP, routing, inserts and live audio |
| Hosted inference | FlowProviders 0.2 job submission/resumption/cancellation/artifact boundary | Account UI and qualified model-specific workflows |
| Analysis | Verified StemLab MIDI candidate review and undoable placement | Supervised analysis jobs and remaining evidence types |
| Research | Both research reports, full development plan, 43 discovery/patent backlog entries | Implementation and qualification of the planned adapters |

Optional native integrations require their corresponding installations. The
scaffold does not include AI weights, plugin binaries, SoundFonts, credentials
or generated music from third-party services. Nothing contacts a hosted model
when the package is imported, diagnostics run or the desktop opens.

The experimental [Gobshite speech corpus ingestion API](docs/gobshite-corpus.md)
loads reviewed, native research clips after a trusted live registry check and
can plan deterministic source/speaker-linked train/validation/test splits for a
single export without duplicating audio. Bounded in-memory example preparation
reuses the band-limited resampler and retains native and derived annotation
clocks. Single-split bounded batches share corpus revalidation and return
canonical private manifests and per-example receipts. An explicitly configured
private derivative cache reuses converted PCM subject to fresh live validation
and bounded retention. Speech synthesis training and end-to-end corpus
qualification remain outstanding.

## Quick start

Use **Python 3.12 or newer**, [uv](https://docs.astral.sh/uv/), and Git. Docker is
not required. Extract the archive and open a terminal in the `TuneMoves` folder.

```sh
uv sync --locked --extra dev
uv run --locked tunemoves doctor
uv run --locked tunemoves demo projects/demo.tunemoves.json
uv run --locked tunemoves show projects/demo.tunemoves.json
uv run --locked tunemoves export-midi projects/demo.tunemoves.json renders/demo.mid
```

Alternatively, `python scripts/bootstrap.py --dev` runs the same locked setup
with the inherited-ACL temporary-storage preflight used by the DanceFlow tools.
It requires uv to be installed and does not download an installer script.

### Desktop workspace

```sh
uv sync --locked --extra desktop
uv run --locked --extra desktop tunemoves gui projects/demo.tunemoves.json
```

The File menu handles projects and MIDI. Select a note in the shared timeline to
edit its pitch, position, length or velocity; use the controls for adding notes,
transposition, quantization and undo/redo. Transpose and quantize affect the
selected note, or all notes in the active track when no note is selected. Note
positions and lengths use quarter-note beats starting at zero; MIDI channel,
track gain/mute/solo and tempo-point controls are also available. Note lengths
represent key-down time; sustain and expression remain separate MIDI events.

Use **Instruments → Assign SoundFont** to select a bank and preset for each
audible track, then **Audio → Render for playback** (Ctrl+R). The background
worker freezes the revision and loads its finished WAV into the timeline. Editing
invalidates the current audition. Project/session/revision checks prevent a late
result from replacing the current project's audio, including after reopening the
same saved revision. **Audio → Render and export WAV** writes audio plus a render receipt.
See the [MIDI production guide](docs/midi-production.md) for the complete workflow.

The source ZIP includes the built local web resources. For UI development or
after changing UI source, use Node.js 24 and rebuild them:

```sh
python scripts/build_ui.py
```

The shared timeline remains the canonical DanceFlow component. Its opt-in note
editing extension is proposed in
[upstream draft PR #10](https://github.com/kieransimkin/react-timeline-sequence/pull/10)
and consumed from exact canonical commit `86b4d9185411560a341d39ebb8197b77a13fdb53`.
The packaged dependency's [provenance and checksums](ui/vendor/react-timeline-sequence.provenance.json)
are verified before UI builds. Its source version is **0.8.2, unpublished**;
this archive does not imply an npm release. No second timeline implementation is
maintained inside TuneMoves.

The browser development preview remains read-only. Desktop edits use a typed,
local Qt bridge with project/session/revision checks, and saving a timeline
snapshot does not save the musical project. See the
[integration contract](docs/integration-contracts.md#editable-qt-bridge).

After setup, `start_gui.ps1` on Windows or `./start_gui.sh` on Linux/macOS launches
the installed environment. These launchers do not install dependencies, change
global configuration or provision WSL. Windows VST instruments will run in a
native Windows host; future model workers may use separate Windows/WSL environments.

### MIDI import and export

```sh
uv run --locked tunemoves import-midi input.mid projects/song.tunemoves.json
uv run --locked tunemoves export-midi projects/song.tunemoves.json renders/song.mid
uv run --locked tunemoves export-midi projects/song.tunemoves.json renders/song-type0.mid --type 0
uv run --locked tunemoves timeline projects/song.tunemoves.json -o renders/song.timeline.json
```

Output files are protected against accidental overwriting; use `--force`
deliberately. Import retains note/controller/program events, release velocity,
pitch bend, pressure, SysEx, lyrics and unknown meta events. Export preserves
their musical semantics using the canonical project tempo/meter maps. Original
MIDI bytes are kept separately with their SHA-256 hash; regenerated MIDI is not
claimed to be byte-identical. Type 2 files and SMPTE time division are rejected
explicitly in this first schema.

### Render MIDI through an instrument

Install FluidSynth for your operating system and choose a SoundFont you may use.
The assigned-instrument desktop and cached-render workflow requires **FluidSynth
2.4.4 or newer, including its runtime library**. The `--soundfont` example below
uses the separate legacy complete-file route:

```sh
uv run --locked tunemoves render projects/song.tunemoves.json renders/song.wav --soundfont /path/to/instruments.sf2
```

Use `--fluidsynth /path/to/fluidsynth` or `FLUIDSYNTH_EXE` when it is not on PATH.
The adapter exports the complete event stream, renders in an owned worker
directory, validates the resulting WAV and publishes it atomically. A timeout
or failure before publication preserves any previous output. If scratch cleanup
fails after publication, the completed output remains and the cleanup error is
reported. No default sample bank is
downloaded or bundled. Native FluidSynth/audio-device qualification must be
performed on the intended workstation; fixture-process tests do not certify
the quality or compatibility of a real instrument.

For MIDI hardware, install `uv sync --locked --extra midi-devices` and run
`uv run --locked --extra midi-devices tunemoves midi-ports`. To use the desktop
recorder, sync both `desktop` and `midi-devices` extras and choose **Audio →
Record MIDI take**. See [MIDI recording](docs/midi-recording.md). You can also [play or repeat a bar range or named section through a MIDI output](docs/midi-playback.md).
For external sequencers, enable **Send MIDI Clock and transport**. Repeated
ranges send Stop and a short cue before each restart; they are not seamless
clocked loops. To play to an external clock instead, use
[Follow MIDI Clock](docs/midi-follow.md) with separate input and output ports.
You can also [record an audio take with headphone backing and review its placement](docs/audio-recording.md).
[Review MIDI note proposals](docs/note-proposals.md) from local musical edits or
model-generated JSON before applying them as one undoable edit.
Live software monitoring and latency-compensated overdubbing are separate.
[Add offline track and bus inserts](docs/mixer-inserts.md) for filtering, gain
and delay without changing source media.
[Create parallel sends](docs/mixer-sends.md) from several tracks into a
shared return bus. [Pack a portable project bundle](docs/project-bundles.md)
to move the score, clip media and frozen prints together.
[Lock audio to a precise sample or let it follow the beat grid](docs/clip-timebases.md).
[Duplicate](docs/arrangement.md#duplicate-a-section-across-tracks) or
[move](docs/arrangement.md#move-a-section-across-tracks) a section across tracks,
[preview and clear a section](docs/arrangement.md#clear-a-section-across-tracks),
[inspect authored mix curves on the shared timeline](docs/mix-automation.md#inspect-curves-on-the-timeline),
[duplicate or reorder tracks](docs/arrangement.md#duplicate-and-reorder-tracks), or
[split clips and crossfade their overlaps](docs/arrangement.md#split-clips-and-crossfade-an-overlap).
[Check a project's render readiness](docs/render-check.md) without launching instruments.
[Measure WAV loudness and estimated true peak](docs/wav-loudness.md) before delivery.
[Export 24-bit PCM or 32-bit float stereo WAVs](docs/high-resolution-wav.md) with
[band-limited conversion](docs/audio-resampling.md) when source rates differ.
[Automate track/bus gain and balance, send levels and master gain](docs/mix-automation.md)
before exporting [sample-aligned mix stems and a reference master](docs/mix-stems.md).
[Recover recent unsaved edits](docs/recovery.md) after an unexpected desktop exit.
[Name arrangement sections](docs/sections.md), loop them against a current
project render, or export an exact stereo WAV range.
[Freeze an instrument track](docs/track-freeze.md) to reuse its rendered PCM
without loading the original instrument while preserving the editable MIDI.

## Local AI generation

`tunemoves generate-local` runs a separately installed ACE-Step 1.5 runtime
for a single text-to-music take. Exports can be imported as ordinary audio
clips without changing the source project. See the
[local generation guide](docs/local-generation.md) for setup and limits.

## Required DanceFlow integrations

### FlowProviders: every external hosted service

All hosted text/composition, music, speech, sound generation, remote processing,
uploads, polling, cancellation and artifact downloads must cross FlowProviders.
TuneMoves contains no vendor SDK, direct vendor HTTP call or browser-automation
workaround. Unsupported provider operations must be implemented upstream.

```sh
uv sync --locked --extra hosted
uv run --locked --extra hosted tunemoves providers
```

FlowProviders 0.2.0 was merged upstream at
[`d985fd3`](https://github.com/kieransimkin/FlowProviders/commit/d985fd3de6946fedda062004dcad731f6482a8ea).
No public PyPI distribution was available when this archive was built, so
`tool.uv.sources` and `uv.lock` pin that immutable Git revision. Plain pip users
must first install that reviewed source revision or the corresponding official
wheel before requesting the `hosted` extra. A later release can switch to a
verified published package without changing the application contract.

`tunemoves.integrations.hosted.HostedJobs` wraps the real universal interface and
persists job handles for resumption. The application supplies the existing
credential resolver and disclosure/budget policy to FlowProviders. A network
timeout never triggers automatic resubmission. Crash recovery across the small
remote-acceptance/local-save gap is still provider-specific work; this foundation
does not claim exactly-once billing or submission.

### Stemlab: all music analysis

Separation, transcription, tempo/downbeat estimation, harmony, lyrics, pitch,
structure, waveform evidence and sonic measurements belong to
[Stemlab](https://github.com/kieransimkin/stemlab). MIDI event display and authored
tempo conversion do not infer properties from audio.

Stemlab can remain in its own compatible Python environment. Configure
`STEMLAB_PYTHON`, or put an installed `stemlab` command on PATH:

```sh
uv run --locked tunemoves stemlab-command recording.wav analysis/new-song --profile fast
```

This command prints a reviewable argument vector and **does not run analysis**.
It uses the inspected StemLab CLI and requests `--no-bootstrap`. For transcription,
use **Audio > Transcribe audio with StemLab** to run an installed local model,
then review and place the MIDI. Existing native reports still open through
**Audio > Review StemLab transcription**. See
[StemLab MIDI review](docs/stemlab-midi.md). Use **Audio > Review StemLab beat
grid** to fit a project tempo map to a source-bound rhythm comparison against a
sample-locked clip. Listen to the current and proposed quarter clicks over the
same audio before applying. A source-bound reported downbeat can be placed
at an authored bar start, with any disagreement shown before applying. The
fit can follow the score’s changing notated beat units instead of quarters.
Source-bound downbeat groups can also suggest a constant signature or a
series of sustained meter changes after you choose the detector’s written
beat unit.
See [StemLab beat-grid review](docs/stemlab-beat-grid.md).
Use **Audio > Analyze beats with StemLab** to estimate beat candidates for a
locked WAV and open review directly, without preparing a JSON report by hand.
With a compatible StemLab runtime and an installed Beat This! checkpoint, the
same action can also estimate downbeats locally. CUDA and CPU are explicit
choices for the neural route; it does not silently fall back.
Use **Edit > Time signatures** to author mixed meter and beat groups without moving notes or
audio. See [Time signatures](docs/time-signatures.md).

### Existing timeline UI

Note editing uses
[`react-timeline-sequence`](https://github.com/kieransimkin/react-timeline-sequence).
Future arrangement, automation, lyrics and analysis views will use the same component.
The current UI consumes a versioned projection of the Python project and the
canonical component's controlled note-editing API. TuneMoves owns MIDI ticks,
tempo conversion and guarded project commands. Native-clock transport and future
generic interactions belong in that shared package before consumers enable them.
Model or provider calls never originate in React.

## Speech synthesis research

The [regional VITS decision](docs/research/2027-01-01-regional-speech-vits.md)
selects the first local training architecture. An experimental CPU input
frontend prepares lossless text IDs, mono PCM, linear spectra and explicit
lengths through the pinned, live-checked Gobshite batch pipeline. A [pinned synthetic qualification worker](docs/research/2027-01-01-vits-synthetic-smoke.md)
can drive the upstream VITS model in a separately provisioned local runtime.
Orchestration tests passed; a dedicated VITS CPU CI workflow now builds the
pinned upstream model and validates its synthetic training receipt. Actual
workflow success, CUDA execution, regional conditioning and speech training
remain separate qualification gates.

## Research and implementation plan

Start with the [documentation index](docs/README.md).

- [Models and frontier platforms](docs/research/Music-and-Audio-Models-Research-2026-12-19.md)
- [Generation layers, papers, citation tracing and patents](docs/research/Music-Audio-Architectures-Papers-and-Patents-2026-12-19.md)
- [Complete development plan](docs/planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md)
- [Dated implementation addendum](docs/planning/2026-12-19-implementation-addendum.md)
- [Discovery backlog: D01–D38 and P01–P05](docs/planning/discovery-backlog.json)
- [Architecture](docs/architecture.md), [roadmap](docs/roadmap.md) and [integration contracts](docs/integration-contracts.md)

The three original reports are included unchanged, with checksums in
[source-manifest.json](docs/source-manifest.json). Their research snapshot is
19 December 2026. The addendum records changes discovered while building this
repository, including the newer FlowProviders contract. Research findings and
planned model integrations are not presented as implemented features.

## Repository layout

| Location | Responsibility |
| --- | --- |
| `src/tunemoves/core/` | Project records, timing, validation and persistence |
| `src/tunemoves/midi/` | MIDI files and optional native-port boundary |
| `src/tunemoves/render/` | Local instrument-render contracts and FluidSynth adapter |
| `src/tunemoves/integrations/` | FlowProviders, Stemlab and timeline projection |
| `src/tunemoves/platform/` | Owned temporary storage, atomic I/O and process supervision |
| `src/tunemoves/desktop/` | Optional PySide6 shell |
| `ui/` | React workspace using the shared timeline package |
| `src/tunemoves/web/` | Generated, local-only UI bundle and dependency notices |
| `docs/`, `schemas/`, `examples/`, `tests/` | Research, contracts, original fixtures and verification |

## Development and verification

Read [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md) and the
[repository conventions](docs/repository-conventions.md).

```sh
uv sync --locked --extra dev --extra hosted
uv run --locked --extra dev --extra hosted ruff check .
uv run --locked --extra dev --extra hosted python scripts/check.py -- tests/test_core.py tests/test_midi.py
uv run --locked --extra dev --extra hosted python scripts/check.py --full-suite
uv run --locked --extra dev --extra hosted python scripts/verify_repository.py
uv run --locked --extra dev --extra hosted python scripts/check.py --build
```

The `hosted` extra lets the tests exercise the real FlowProviders types with a
fixture client. These tests do not contact providers or require API keys. A
base-only development environment skips the optional hosted contract tests.

Tests and build children use preflighted, unique scratch directories. Windows
inherits LocalAppData ACLs; POSIX uses owned private directories and short CI
paths. The wrapper isolates TEMP/TMP/TMPDIR, pytest basetemp and caches, retries
only transient cleanup conditions, and treats cleanup failure as a failed check.
Binary assets are protected by `.gitattributes`; text and PowerShell are LF,
with CRLF checkout for BAT/CMD launchers. No global Git settings are changed.

CI is supplied for Linux, Windows and macOS. The archive's local verification
record is in [docs/validation.md](docs/validation.md); CI configuration is not a
claim that those remote jobs or native desktop/device checks have already run.

## Source archives

`scripts/make_archive.py` creates a deterministic source ZIP with a single
`TuneMoves/` root and a newly generated `ARCHIVE-SHA256SUMS.txt`. That checksum
manifest belongs to the generated archive and is not tracked as a stale source
snapshot. Environments, caches, credentials and user projects are excluded.

## Licence and related projects

TuneMoves is **GPL-3.0-only**, consistent with RasterMoves and VibeFlow. See
[LICENSE](LICENSE) and [NOTICE](NOTICE). Research documents cite their sources;
the licence does not grant rights to third-party papers, models, training data,
plugins, voices or sample libraries. Each optional runtime retains its own terms.

[FlowProviders](https://github.com/kieransimkin/FlowProviders) ·
[Stemlab](https://github.com/kieransimkin/stemlab) ·
[RasterMoves](https://github.com/kieransimkin/RasterMoves) ·
[FrameRudiments](https://github.com/kieransimkin/FrameRudiments) ·
[VibeFlow](https://github.com/kieransimkin/VibeFlow) ·
[Potbot](https://github.com/Synsphere/Potbot)
