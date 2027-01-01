# Roadmap and release gates

This is the delivery view of the complete
[development plan](planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md).
The initial archive established Phase 0. Version 0.2.0a1 implements the first
editable MIDI-to-SoundFont workflow. The root README lists the functionality
actually present; platform qualification remains an explicit gate.

## Current increment: 0.2.0a1

| Work | Implemented in this increment | Gate still outstanding |
| --- | --- | --- |
| WP01 musical project commands | Revision guards, note/track edits, tempo, undo/redo, channel splitting, persisted instruments | Larger project performance and persistent command history |
| WP02 shared composition UI | Canonical controlled note selection/move/resize/pitch with MIDI scaling; application forms and Qt bridge | Canonical package release, supported-host desktop qualification |
| WP03 instrument workflow | Real FluidSynth/SoundFont presets, isolated workers, tails, verified caches, stereo output and receipts | Native Windows VST3/state/plugin compatibility |
| Phase 1 workflow | MIDI import → edit → assigned SoundFont render → audition/export → save/reopen | Windows/macOS user-facing workflow and native driver qualification |

The experimental [VST3 offline worker](backends/vst3.md) adds supervised discovery,
state capture/restore and mixed-backend PCM publication. Native Windows plugin
qualification and host transport/latency remain outstanding.

The real SoundFont proof advances Phase 0, but does not stand in for the planned
native Windows VST proof. Live MIDI/audio remains Phase 3.

## Milestones

| Phase | Deliverable | Exit gate |
| --- | --- | --- |
| 0 — Foundation and host proof | Versioned project, timing, repository tooling, dependency boundaries and instrument-host experiments. | A known MIDI fixture renders through a real instrument with tempo changes and a saved preset. The scaffold alone does not close this gate. |
| 1 — Usable MIDI-to-audio tool | MIDI import/export, editable shared timeline, instrument assignment, cached playback and WAV rendering. | Import → edit → listen → instrument render → MIDI/WAV export → save/reopen succeeds. |
| 2 — Arrangement and mixer | Audio clips, sections, routing, fades, automation, freeze and state recovery. | A multitrack song preserves timing/tails and recovers from a missing plugin. |
| 3 — Live performance | Native audio/MIDI devices, recording, monitoring and transport. | Sustained real-device operation has no stuck notes or UI-caused dropouts. |
| 4 — AI creation and editing | ACE-Step/Stable Audio workers, typed symbolic edits, takes, job recovery and VibeFlow. | Local generation returns aligned takes; cancellation, OOM and stale revisions preserve the session. |
| 5 — Analysis and specialist output | Stemlab, corrected transcription, singing/speech, video cues and selected hosted adapters. | Recording → reviewed transcription → corrected MIDI → new instrument render preserves provenance. |
| 6 — Production beta | Installers, dependency recovery, exports, hardware/plugin qualification and documentation. | A fresh supported Windows install can create, reopen and deliver representative projects. |

The original plan estimates 18–33 engineer-weeks for a core beta, including
approximately 3–6 weeks through the first useful MIDI-to-audio release. These are
planning ranges rather than dates or a quote for every research entry. Re-estimate
after the instrument, shared-timeline and dependency integration proofs.

## Phase 2 first increment — offline arrangement

Implemented source-hashed PCM16 WAV assets, clip placement, source trims,
linear fades/overlap, gain, relinking, audio-only and mixed master rendering.
The [arrangement guide](arrangement.md) describes the CLI and current scope.
Desktop clip editing includes drag/trim, audio-track moves, tick splits,
[absolute sample placement](clip-timebases.md),
linked linear/equal-power crossfades and
[named arrangement sections](sections.md) are implemented. Sections appear
on the shared timeline, can be looped in a current offline render and can
export exact stereo WAV ranges without resetting the mix clock.
[Band-limited offline resampling](audio-resampling.md) supports clips captured
at another rate. Realtime automation and native-device gates remain open. [Instrument freeze/thaw](track-freeze.md) keeps a verified pre-fader
print so an offline export can recover from a missing instrument. The offline stereo mixer now has one-level
group buses and [mix automation](mix-automation.md) for track and bus gain/balance,
aux send gain and pre-rack master gain;
this does not close the live/device or spatial routing gates.
[Native stereo inserts](mixer-inserts.md) add ordered track and group-bus
processing without baking effects into instrument freezes. Linked compression
and sample-peak limiting retain state during section exports and report gain
reduction in receipts. The same inserts can process the stereo master.
Stem exports keep pre-rack contributions and a separate master difference
so the reference stays reconstructable at its original balance.
[Auxiliary sends](mixer-sends.md) add pre/post taps with automatable levels
and shared stereo return racks. [Mix stem export](mix-stems.md) prints
direct tracks and shared bus/return contributions from the same render clock
as the reference master, for an offline DAW handoff. Full and section stem
folders can be checked for manifest integrity and measured PCM reconstruction.
A verified stem handoff can be packed as a portable ZIP, rechecked without extraction,
or restored into a freshly verified folder. It can also seed an independent
editable sample-locked session without importing the reference master or delta.

## Portable project bundles

[Pack and restore](project-bundles.md) copies the project's PCM sources and dry
instrument freezes into a verified local ZIP. SoundFont banks are optional;
VST3 assignments retain their state and identity for relinking. This is a
portable project handoff, not plugin installation or public sharing.

## Save and recovery

[Desktop recovery checkpoints](recovery.md) preserve recent unsaved arrangement
edits through an app crash and let the user restore an independent copy.
Recovery is distinct from exporting media bundles and does not store audio bytes
or persistent Undo history.

## Spatial audio / Atmos extension

The [spatial guide](spatial-audio.md) records the native offline spatial PCM
and experimental ADM increment. Complete bed/object routing, validated Dolby
profile interchange, licensed local integration, binaural HRTF monitoring,
shared timeline automation lanes and real-time output before claiming native
Dolby Atmos delivery. Test reference renderer interchange and physical speaker
routing separately from offline PCM unit tests. The desktop panner now edits
per-track tick keyframes and exports offline PCM without replacing the audition.

## High-resolution delivery

[High-resolution WAV exports](high-resolution-wav.md) preserve the offline
mixer's precision and, in float, headroom above full scale. This advances
Phase 6 export handoff. Desktop and CLI import can bring those files back into
an arrangement without transcoding. Instrument caches and recording stay PCM16.

## Render readiness

[Project render checks](render-check.md) identify missing sources and other
known stereo export blockers before rendering. [WAV loudness checks](wav-loudness.md)
verify an exported master's sample peak, estimated true peak and loudness
without changing the file. This improves Phase 6 handoff
and does not qualify device drivers or native instruments by itself.

## Next concrete work

1. Extend the [Dragon desktop SoundFont qualification](soundfont-desktop-qualification.md)
   to macOS, third-party banks and physical audio output. The Windows check now
   covers preset selection, a two-minute score, cancellation and session reload.
2. Extend the two-instrument Windows [VST3 qualification](backends/vst3.md) to macOS and more plug-ins.
   Explicit desktop discovery, state capture and identical-bundle recovery are implemented;
   native host transport, latency compensation and live device support remain open.
3. Merge/release the canonical shared timeline extension and replace its pinned
   development package with that verified public release.
4. Expand reusable clip/automation interactions and routing for Phase 2.
   [Duplicate and reorder tracks](arrangement.md#duplicate-and-reorder-tracks)
   preserves authored positions and references while providing an editable, muted
   copy. [Copy a section across tracks](arrangement.md#duplicate-a-section-across-tracks)
   or [move it with its contents](arrangement.md#move-a-section-across-tracks)
   into a clear destination without rewriting WAVs. [Preview and clear section
   contents](arrangement.md#clear-a-section-across-tracks) without deleting
   sources. [Transfer closed MIDI controller gestures](arrangement.md#transfer-midi-controller-gestures)
   with named-section copies or moves. [Inspect authored mix automation](mix-automation.md#inspect-curves-on-the-timeline)
   on the shared timeline's read-only curve lane, or open the selected point
   in the native editor for a guarded undoable update. Draft a first or
   additional point from an exact tick or the playhead, or draft a move or
   removal of the selected point. [Batch edit a range of automation
   points](mix-automation.md#batch-edit-a-range) with preview and one undo,
   or use the same plan from the CLI. Whole-bar insertion without implicit splits is now supported.
   Verified empty bars can also be removed; ripple supports authored mixed meter and opt-in mix/spatial holds.
   Deleting filled spans, arbitrary curve splitting, arbitrary controller
   state reconstruction and direct timeline point gestures remain open.
5. Close the Phase 1 platform gates with representative project/export receipts.
6. Adopt one supported FlowProviders operation with recovered jobs and retrieved
   artifacts; implement missing protocol behavior upstream.
7. [Supervised local StemLab transcription, review and score placement](stemlab-midi.md) now
   run through the desktop and CLI. Basic Pitch is qualified; model comparison, broader hardware
   verification and audible evaluation of difficult recordings remain open.
   [Reviewed beat-grid import](stemlab-beat-grid.md) now aligns MIDI quarter
   notes to a sample-locked WAV. In-app audition compares the current and proposed
   quarter clicks over the same reference samples. [Authored time signatures](time-signatures.md)
   add bar positions and optional bar accents. Users can now place a reported
   StemLab downbeat at a reviewed score bar, fit quarters or changing authored
   beat units, and inspect disagreements. Constant-meter suggestions use
   repeated report groups and an explicit beat unit. The opt-in mixed suggestion
   requires sustained and unambiguous groups. Supervised in-app classical
   analysis supplies verified beat candidates, with opt-in local Beat This!
   downbeat estimates on a compatible StemLab runtime. Authored compound and
   additive groups can drive audition and source-bound beat fitting. Automatic
   grouping inference and short meter suggestions remain open.
8. The first [ACE-Step CUDA take](local-generation.md) is verified on Dragon.
   The offline Stable Audio 3 Small adapter is fixture-tested; qualify it with
   installed weights. VibeFlow completion, take editing and the restart-safe
   generation history are implemented. [Scoped symbolic MIDI proposals](note-proposals.md) now
   support local transforms and review of externally generated JSON. Integrated model requests,
   live Stable Audio and broader recovery/qualification gates remain open.

Phase 3 now includes bounded, explicitly armed MIDI input capture into an
undoable editable take, plus [bar/section-aware external MIDI playback](midi-playback.md),
bounded repeating ranges, and scoped note cleanup at each boundary.
The desktop records bounded PCM WAV takes, compares saved takes against the
current stereo mix, and supports manually corrected sample-locked placement.
Backed recording can play a bounded stereo cue to an explicit headphone output
while capturing input. An explicit direct-loopback test can measure a repeatable
delay correction for the current audio route without recording a test file.
Optional software headphone monitoring shares the backing output and never
enters the saved WAV. Section punch with pre-roll and post-roll inserts only
the reviewed window while retaining the complete take. Recorded-take
comping chooses one covering take per section and creates an independent
sample-locked track in a single undoable edit.
It also sends outgoing MIDI Clock for bounded repeats, with Stop and a new
clock cue at each boundary, exact song positions and the score's tempo map.
Incoming MIDI Clock can drive MIDI score playback through distinct input and
output ports, with Start/Stop, Song Position Pointer/Continue and a loss timeout.
Seamless clocked loops, clock-locked audio/device synchronization and sustained
hardware qualification of the overdub path are still open. Independent adapter work
may overlap after stable contracts exist. Dependencies and acceptance gates,
rather than phase numbers alone, determine release order.

## Work-package ownership

| ID | Owner | Work |
| --- | --- | --- |
| WP01 | TuneMoves | Project, musical commands, revisions, assets and timing. |
| WP02 | react-timeline-sequence | Shared note/clip/automation editing and viewport behavior. |
| WP03 | TuneMoves instrument workers | Real instruments, scanning, state, latency and tails. |
| WP04 | Native engine + shared timeline | Device clock, MIDI I/O, recording and external transport. |
| WP05 | FlowProviders | Media types, async lifecycle, transfers, authorization and accounting. |
| WP06 | FlowProviders | Selected provider-specific operations from D22–D28. |
| WP07 | Stemlab | Source-bound evidence, missing analysis backends and evaluators. |
| WP08 | TuneMoves local workers | Music generation, staged caches and source-preserving edits. |
| WP09 | TuneMoves + Stemlab + FlowProviders | Speech, singing and video-conditioned sound as appropriate. |
| WP10 | TuneMoves + model workers + Stemlab | Datasets, actual trainer wrappers, experiment records and evaluation. |
| WP11 | TuneMoves + VibeFlow | Existing tray discovery, progress and artifact links. |
| WP12 | Owning repositories | Reproducible packages, installers and clean-machine qualification. |

## Research admission

[discovery-backlog.json](planning/discovery-backlog.json) retains D01–D38 and
P01–P05 with proposed ownership, work-package mapping, original specification text
and source links. Every entry starts as **planned**. Registering a capability
requires an implemented workflow, compatible components, measured resource
profile, applicable terms and its own acceptance evidence.

Research entries without released weights or supported APIs remain investigations.
Patent publications are technical evidence, not source code, a licence grant or
proof of a commercial platform's current internals.


## Regional speech synthesis research (1 January 2027)

See the [VITS architecture decision](research/2027-01-01-regional-speech-vits.md).
The Gobshite corpus consumer, deterministic splits, preprocessing/cache and
experimental CPU input frontend are implemented. Next qualify a pinned actual
VITS generator/discriminator on synthetic inputs with bounded CPU/CUDA steps,
checkpoint reload and measured memory. Then qualify regional conditioning,
training authorization, live data lineage and speaker-disjoint evaluation.
These gates are not closed by tensor geometry tests.

The [pinned VITS synthetic qualification worker](research/2027-01-01-vits-synthetic-smoke.md)
is implemented and passes isolated orchestration tests. Run the documented
real upstream smoke on CPU and then Dragon CUDA before closing the model gate.

Dedicated CPU CI now provisions the pinned upstream backend and retains a
validated synthetic receipt. Inspect the actual workflow outcome and record
measured results before closing the CPU gate; then qualify Dragon CUDA.
