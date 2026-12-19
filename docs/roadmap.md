# Roadmap and release gates

This is the delivery view of the complete
[development plan](planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md).
The initial archive is a Phase 0 foundation, not the completed first product
release. The root README lists the functionality actually present.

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

## Next concrete work

1. Qualify MIDI round trips, save/reopen and timing against the declared schema.
   Keep raw imported events and unsupported-format errors explicit.
2. Complete a real FluidSynth/SoundFont render and one supervised native Windows
   VST3 render with tempo changes, saved state and tails.
3. Add instrument discovery, missing-plugin placeholders and worker failure
   recovery before expanding the plugin list.
4. Add reusable note/clip editing in `react-timeline-sequence`; connect those
   interactions to validated TuneMoves commands and undo.
5. Complete the Phase 1 end-to-end project and export receipt on supported hosts.
6. Adopt one supported FlowProviders operation with recovered jobs and retrieved
   artifacts; implement missing protocol behavior upstream.
7. Integrate Stemlab's actual supported analysis interface and review/apply flow.
8. Qualify ACE-Step and Stable Audio profiles on Dragon, then add VibeFlow real
   completion events and controlled local editing.

The detailed roadmap retains live MIDI as Phase 3, but independent adapter work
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
