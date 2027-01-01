# Changelog

## Unreleased — actual VITS CPU qualification CI

- Add isolated real upstream CPU smoke workflow with native alignment build,
  explicit runtime inventory, bounded job and validated receipt artifact.
  Receipt verifier tests pass locally; actual workflow success remains a
  separate evidence gate.

## Unreleased — pinned VITS synthetic qualification worker

- Add a synthetic-only worker for the pinned original VITS implementation,
  source checks, bounded optimizer/inference/checkpoint smoke and runtime/memory
  receipt. Local orchestration tests use Torch stand-ins; upstream VITS CPU
  and CUDA qualification remain unexecuted.

## Unreleased — experimental VITS speech input frontend

- Select VITS as the first regional speech synthesis research architecture;
  add lossless UTF-8 text IDs and bounded CPU waveform/spectral collation
  through the live-checked batch path. No model weights, training or GPU
  qualification. Document citations and proposed acceptance gates.

## Unreleased — private research preprocessing cache

- Reuse converted PCM across overlapping live-checked batches with explicit
  private storage and grant-capped expiry. Persist digest-bound reference
  manifests, verify cache integrity, enforce logical quotas and expose purge.
  No cached transcript copies or training authorization.

## Unreleased — bounded speech preparation batches

- Prepare explicit clips from one pinned split with two complete live checks,
  per-clip integrity verification and shared resampling/annotation conversion.
  Return canonical batch manifests and per-example receipts within bounded
  payload and filtering budgets. No persistent cache or training authority.

## Unreleased — native-clock research example preparation

- Prepare a bounded in-memory example from an exact pinned research split plan.
  Reuse band-limited resampling, retain original and derived staged annotation
  clocks and record native/output PCM and evidence digests. Recheck live rights
  after conversion. No persistent dataset or training authorization.

## Unreleased — reference-only speech dataset planning

- Plan deterministic connected-component research splits for one pinned Gobshite
  export after live registry revalidation. Preserve native frame counts and
  annotation evidence status, reject duplicate PCM and inconsistent grant
  bindings, and leave insufficient independent components unassigned. No audio
  duplication or training authorization.

## Unreleased — speech corpus consumer

- Add experimental Gobshite native research clip ingestion with pinned manifest,
  required live registry callback and scoped annotation conformance. No training
  authorization; actual registry integration remains to be qualified.


## Unreleased - transfer closed MIDI controller gestures with sections

- Opt in to copy or move supported MIDI CC, pitch bend and channel pressure
  with a section while preserving same-tick note/controller order. Require
  matching explicit entry states and a return to the entry values before
  the source ends. Reject shared or unsupported state atomically.
  The desktop and CLI leave the existing default behavior unchanged.

## Unreleased - preview and batch edit mix automation

- Preview a half-open tick or named-section range on one mix curve. Shift
  points in time, offset gain or balance, or remove the range as one undoable
  transaction. Out-of-range or colliding points reject the whole edit.
  The CLI can preview the same plan or save a separate edited project.

## Unreleased - retime or remove a selected timeline automation point

- Move the exact selected automation point to an empty tick, retaining its
  authored value, or remove it from a native draft. Applying the draft is
  one undoable edit; closing it does not change the project. Reject stale
  selections and occupied or out-of-range move destinations.

## Unreleased - draft a mix point from the timeline

- Start a native automation draft at an exact tick or at the timeline
  playhead, including on an empty track, bus, send, or master curve.
  Seed its value from existing sample-clock interpolation or the base
  setting. An existing exact tick opens its row instead of making a copy.
  Apply is one undoable edit; closing the draft writes nothing.

## Unreleased - open a timeline automation point in the native editor

- Open the selected automation curve and exact authored tick from the shared
  timeline in the native editor. Reject stale project, session, or point
  references. Opening or canceling is read-only; Apply refreshes the lane
  from one undoable project edit.

## Unreleased - shared timeline automation preview

- Inspect authored track, bus, send and master mix automation in a read-only
  lane on the shared time and zoom axis. Inspect exact keyframes with
  keyboard controls. Gain curves use amplitude interpolation and show
  authored dB offsets in the point navigator. Native editing is unchanged.

## Unreleased - preview and clear section contents

- Preview the notes, clips and linked crossfades affected by clearing a section.
  Then clear complete contents in one undoable edit, with optional marker
  removal. Keep WAVs, registered assets, controller events and automation.
  Reject boundary conflicts and protect frozen instrument prints.

## Unreleased - move section contents

- Move an arrangement section and its complete notes and clips into a clear
  non-overlapping range, preserving section/clip IDs and linked crossfades.
  Keep absolute automation and all other content fixed. Preserve audio anchor
  clocks exactly or reject the edit. Desktop and CLI use the same transaction.

## Unreleased - multi-track section duplication

- Copy complete MIDI notes and audio clips into a clear named destination in
  one undoable edit. Remap crossfades without duplicating WAV files. Reject
  boundary conflicts, occupied destinations and incompatible audio tempo grids.
  The desktop section editor and validated CLI project edits use the same command.

## Unreleased - track variations and order

- Duplicate MIDI or audio tracks into an independently editable muted copy,
  preserving authored mix routing and shared WAV references. Remap copied
  crossfades to new clip IDs without copying media or frozen instrument prints.
- Reorder track lanes without moving notes or clips in time. Both commands
  support desktop undo and validated CLI project edits.

## Unreleased - incoming MIDI Clock

- Follow external MIDI Clock in the Windows desktop and CLI, using separate
  clock input and performance output ports and a bounded session. Support
  Start, Stop, Song Position Pointer and Continue without echoing clock.
  Release owned notes and pedals on stop, clock loss or input overflow.

## Unreleased - clocked MIDI repeats

- Add optional MIDI Clock to repeated ticks, bars and arrangement sections.
  Stop and re-cue on one open output, retaining the same musical tempo map
  in each pass. Desktop progress distinguishes cueing from score playback.

## Unreleased - offline mix automation

- Author track and bus gain and balance, send gain, and master gain curves
  in one desktop editor. Keep the same project clock for stereo previews,
  stems and section delivery.

## Unreleased - native VST3 first-note reliability

- Warm up the offline instrument worker before sending score MIDI. Discard
  the warm-up and trailing guard from the written PCM without changing the
  project's timing or export length.

## Unreleased - WAV delivery measurements

- Measure local WAV loudness, estimated true peak and sample rails without
  modifying audio. Save source-bound reports and optionally compare with
  a selected loudness target and peak ceiling.

## Unreleased - stereo master rack

- Process the summed stereo mix after master input trim and before WAV
  encoding. Preserve section history and include a reference-only difference
  stem when exporting with an active master rack.

## Unreleased - stereo mixer dynamics

- Add a linked compressor and a sample-peak limiter to offline track and bus
  racks. Preserve section history and report per-stage peak gain reduction.

## Unreleased - recorded-take comping

- Audition dry recorded slices by section and assemble a sample-locked comp
  track with short edge fades, without copying WAVs or changing the takes.

## Unreleased - section punch recording

- Record through a named section with pre-roll and a short tail, then insert
  only its reviewed sample window without altering the original take.

## Unreleased - live headphone monitoring

- Hear the live input alongside stereo backing on one selected output while
  recording. Monitor level and mute do not affect the saved dry WAV.

## Unreleased - loopback recording calibration

- Measure repeatable residual delay through a selected audio route, reject
  unreliable returns, and fill the backed recording timing offset without
  saving calibration audio.

## Unreleased - backed audio recording

- Play a verified stereo backing slice to an explicit headphone output while
  recording input, then review sample-locked placement with a manual offset.

## Unreleased - recorded take alignment

- Compare the current stereo mix with or without a saved audio take near
  its proposed placement. Move the take by a signed timing offset, lock it
  to samples, and insert it without rewriting the recording.

## Unreleased - outgoing MIDI Clock

- Send opt-in MIDI Clock, Start or Song Position/Continue, and scoped Stop
  to a selected output using the same stepped timebase as score notes.

## Unreleased - external MIDI section transport

- Play a tick range, authored bar range or named section to an external MIDI
  device. Repeat a bounded range on one clock and release notes at each wrap.

## Unreleased - authored compound and additive meter

- Save per-signature beat groups, audition compound and additive pulses,
  and review a source-bound tempo fit against authored group starts.
  Preserve written-unit and quarter-note workflows and MIDI timing.

## Unreleased - offline neural downbeat analysis

- Run installed Beat This! within the supervised StemLab beat-analysis job.
  Verify source and device, and review estimated downbeats without changing the score.

## Unreleased - supervised local beat analysis

- Analyze a sample-locked WAV with local StemLab, save its verified report
  and diagnostics, and open the beat-grid review without changing the score.

## Unreleased - reviewed mixed-meter suggestions

- Propose sustained time-signature changes from recurring groups of
  source-bound downbeats. Review the complete bar map and compare auditions
  before applying tempo and meter together.

## Unreleased - reviewed time-signature suggestions

- Suggest a constant signature from recurring source-bound downbeat groups,
  compare the existing and proposed bar clicks, and apply tempo and meter
  together only after explicit review.

## Unreleased - mixed-meter beat fitting

- Fit reviewed StemLab events to authored beat units across time-signature
  changes, with the same meter-aware audition, guarded apply and undo.

## Unreleased - reviewed downbeat placement

- Align a source-bound StemLab downbeat estimate to a chosen authored bar,
  surface disagreements before applying, and keep the existing meter intact.

## Unreleased - authored time signatures

- Stage and apply a mixed-meter map as one undoable desktop or CLI edit.
- Show the bar and beat in StemLab review, with optional time-signature clicks
  and bar-start accents. Meter edits do not retime any notes or audio.

## Unreleased - beat-grid comparison audition

- Listen to source-only, current-grid and proposed-grid versions of the same
  short WAV excerpt before committing a tempo edit. Clicks are sample-aligned.

## Unreleased - reviewed StemLab beat grids

- Verify a rhythm report against a sample-locked WAV, choose an estimated grid
  and explicitly review its phase. Apply the stepped tempo map as one undoable
  edit without moving the reference audio or changing meter.

## Unreleased - sample-locked audio clips

- Keep selected clips at an absolute sample while tempo changes move musical
  clips. Preserve the timebase when trimming, splitting and moving clips.

## Unreleased - anti-aliased offline audio conversion

- Add a band-limited clip resampler for mixed sample rates, used by desktop
  high-resolution and stem exports. Keep the original linear mode for compatibility.

## Unreleased - high-resolution audio sources

- Import 16/24-bit PCM and 32-bit float WAV from the desktop or CLI without
  transcoding, including WAV extensible layout used by common editors.
- Preserve source encoding in project bundles and reject malformed samples.

## Unreleased - high-resolution WAV

- Export full mixes or sections as 24-bit PCM or 32-bit float stereo WAV.
- Report the selected encoding, sample peak and clipped samples.

## Unreleased - stereo render readiness

- Check sources, frozen prints, instrument files and basic output constraints
  from the desktop or CLI without running a render.

## Unreleased - clip splits and crossfades

- Add reversible clip splitting and linked linear/equal-power crossfades
  across overlapping audio clips, through the desktop and edit CLI.

## Unreleased - aligned mix stems

- Export direct tracks and shared group/return buses as aligned stereo
  32-bit float WAVs, with a reference master and checksummed manifest.
- Support full mixes and exact arrangement sections from the desktop and CLI.

## Unreleased — desktop local generation

- Run installed ACE-Step and Stable Audio workers from a native dialog with
  a shared audio job lock and cancellation.
- Optionally place the new take as one undoable track, only if the captured
  project session and revision are still current.

## Unreleased — Stable Audio 3 Small

- Add an offline music/SFX CLI backend that reuses verified take output.
- Record the first real ACE-Step CUDA qualification on Dragon.

## Unreleased — verified generated take placement

- Verify generated take receipts against PCM before one-step, undoable project
  import. Show read-only audio blocks on the canonical timeline.

## Unreleased — ACE-Step qualification preparation

- Add a local runtime, checkpoint and space preflight before loading weights.
- Avoid upstream auto-provisioning of the unused planner and add opt-in
  diffusion-model offload.

## Unreleased — local music generation and spatial motion

- Scrub interpolated panner motion against the render clock without editing
  keyframes.
- Add supervised single-take ACE-Step 1.5 Turbo generation with a validated
  PCM16 output and take receipt. The external model environment is opt-in.

## Unreleased — spatial audio

- Add a native per-track panner and tick keyframe editing, with one undo step
  per accepted dialog. Audition spatial stereo or export offline multichannel PCM.

- Add persisted spatial positions, revision-guarded motion keyframes, offline
  5.1/7.1/7.1.4 PCM and first-order Ambisonics from separate audio/instrument tracks.
- Add experimental polar BW64 and Cartesian BWF/RF64 object ADM writers,
  without claiming Dolby Atmos profile conformance or licensed encoding.

## Unreleased — offline audio arrangement

- Non-destructive, hashed mono/stereo PCM16 WAV assets and beat-anchored clips.
- Revision-guarded clip moves, source trims, linear fades, overlap and relinking.
- Audio-only or mixed instrument/audio master rendering with source checks,
  bounded block resampling, mixer controls, clipping reports and protected output.
- CLI import/relink/edit and additive timeline projection; graphical clip editing
  and production resampling remain planned.

## Unreleased — experimental VST3 offline worker

- Enumerate native VST3 paths, probe in isolated workers, and capture preset state.
- Schedule authored MIDI using the project tempo map and render mixed VST3/SoundFont tracks.
- Verify plugin content, preserve previous audio on failure, and keep native state out of web snapshots.
- Windows real-instrument, editor, host transport and latency qualification remains pending.

## 0.2.0a1 — 2026-12-19 — MIDI composition and instrument rendering

- Add transactional musical commands, bounded undo/redo, revision guards and
  editable note identities while preserving raw MIDI and original source bytes.
- Add note/track editing, transposition, quantization, tempo, channel splitting,
  instrument assignment and basic track gain/mute/solo commands.
- Extend the canonical shared timeline with opt-in note interaction and MIDI
  pitch scaling; connect it through a validated local Qt command channel.
- Add inspected SoundFont presets, asset hashes, isolated instrument workers,
  verified render caches, explicit tails, stereo mixdown and durable receipts.
- Add background rendering and cancellation, cached audition and WAV export.
  Late outputs never replace the current project's audition after an edit/reopen.
- Extend the CLI with note inspection, command files and instrument assignments.
- Preserve explicit MIDI text encoding and support Unicode exports without
  silently rewriting the original input bytes.
- Add native FluidSynth qualification using original generated sample fixtures,
  and address the macOS process-group teardown failure observed in initial CI.
- Keep Windows VST hosting, live devices, richer mixing and AI workflows planned.

## 0.1.0a1 — 2026-12-19 — Initial source foundation

- Adopt the exact name TuneMoves and DanceFlow repository metadata.
- Add validated project records, rational tempo conversion and atomic JSON saves.
- Add MIDI Type 0/1 import/export with raw-event and original-source preservation.
- Add an original eight-bar demonstration, CLI and read-only diagnostics.
- Reuse the published react-timeline-sequence component in an optional React/Qt preview.
- Add optional native MIDI-port helpers and the local FluidSynth render boundary.
- Integrate FlowProviders' actual 0.2 universal job contract and a separate Stemlab CLI boundary.
- Carry over the verified Potbot/VibeFlow repository and temporary-storage fixes.
- Include all research, papers/patents, the full development plan and 43 traceable backlog entries.
- Provide locked dependencies, CI, installed-wheel checks and reproducible source packaging.

This is an initial source snapshot. Native plugin hosting, the full editor,
realtime transport, analysis supervision and model-specific workflows remain planned.
