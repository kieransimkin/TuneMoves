# Architecture

## Product boundary

TuneMoves owns the musical project, editing commands, orchestration and delivery.
It reuses established DanceFlow services rather than creating parallel provider,
analysis or timeline systems. The complete target design is in the
[development plan](planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md).
This document describes responsibility boundaries; it is not a claim that all
components are already implemented.

```mermaid
flowchart TD
    Desktop["Desktop workspace"] --> Timeline["Shared timeline"]
    Desktop --> Core["TuneMoves project core"]
    Timeline --> Core
    Core --> MIDI["MIDI files and performance"]
    Core --> Render["Local instrument workers"]
    Core --> Jobs["Generation jobs"]
    Core --> Analysis["Stemlab analysis"]
    Jobs --> Local["Local model workers"]
    Jobs --> Providers["FlowProviders"]
    Analysis --> Providers
    Providers --> Hosted["Hosted services"]
    Render --> Takes["Audio takes and receipts"]
    Local --> Takes
    Hosted --> Takes
    Takes --> Core
```

## Ownership

| Area | Owner | Boundary |
| --- | --- | --- |
| Project, tracks, notes, assets and revisions | TuneMoves | Versioned data with validation; one authoritative tempo map. |
| MIDI file interchange | TuneMoves | Preserve source events and declared format limitations. |
| Low-latency devices and live instrument hosting | Native audio service | Sample-clock scheduling independent of Python, Qt and browser animation. |
| Offline VST/SoundFont instruments | Supervised local workers | Native host, explicit plugin state, tails and failure reporting. |
| Hosted text, music, speech, training and file transfer | FlowProviders | Vendor authentication, protocol and network behavior live upstream. |
| Musical/audio analysis | Stemlab | Separation, transcription, timing, pitch, structure and evaluation. |
| Timeline geometry and interactions | react-timeline-sequence | Reuse the existing package; reusable additions belong upstream. |
| Local model execution | Isolated model workers | Model-specific dependencies, capabilities and measured resource admission. |
| Tray notifications | VibeFlow | Publish progress and artifact references through its supported interface. |

## Musical time

The initial MIDI-oriented project representation uses integer ticks and a declared
ticks-per-quarter-note value. This retains imported MIDI timing exactly on its
source grid. Tempo events convert ticks to seconds; sample positions use the
project sample rate and an explicit rounding policy. Meter controls bar/beat
presentation and does not redefine the length of a quarter note.

The full plan also calls for arbitrary rational musical positions, absolute-time
video/audio anchors, pickup notes and tempo ramps. Those extensions require a
schema migration and acceptance fixtures. They must not be introduced through
silent floating-point rounding of the saved tick representation.

## Persistence

The foundation uses a versioned JSON project as its inspectable interchange and
save format. Save operations use destination-local scratch files and atomic
replacement. Schema versions are validated, and unrecognized future versions
must fail clearly instead of being partially interpreted.

The planned production format adds an asset catalogue, immutable media files,
plugin-state blobs, generation receipts, undo history and SQLite metadata where
needed. MIDI remains an exchange format: it cannot represent the whole project.
Original media and imported events remain distinct from edited performances and
derived takes.

## Audio and worker isolation

Windows plugin binaries execute in compatible native Windows processes. WSL may
host selected model workers; it is not a Windows VST host. Worker requests use
asset IDs and explicit host path mappings. The application must not assume that a
Windows path exists inside WSL or that all workers share one Python environment.

Offline rendering is the first real instrument milestone. A diagnostic oscillator
or timeline preview, where provided by the scaffold, is not evidence that VST3,
SoundFont rendering or live MIDI has been qualified. The first release gate
requires an actual instrument with preserved tempo, state and release tails.

The later live engine owns the device clock. Inference, HTTP requests, plugin
scanning, file downloads, Qt work and Python garbage collection never run inside
its audio callback.

## Scope of the initial archive

The archive is the repository foundation for Phase 0. The root README is the
authoritative inventory of implemented commands and adapters. Editing, full
arrangement/mixing, plugin scanning, live MIDI, the model catalogue and training
are staged work in the [roadmap](roadmap.md). Models, sample libraries, plugin
binaries and credentials are not bundled.
