# Verified project state

Snapshot: 19 December 2026. Initial source version: 0.1.0a1.

- Application/repository: TuneMoves; distribution: danceflow-tunemoves;
  import/CLI: tunemoves. The name follows the DanceMoves naming pattern.
- Core runtime: Python 3.12+, standard-library project records, Mido and platformdirs.
- Projects: schema 1 JSON, nonnegative PPQ positions, stepped tempo/meter maps,
  raw MIDI events, stable identities and original MIDI bytes plus SHA-256.
- UI: optional PySide6 shell and React workspace, using published
  react-timeline-sequence 0.8.1. The initial timeline is a read-only view.
- Hosted inference: only FlowProviders 0.2.0, pinned upstream commit d985fd3.
  Account and provider-specific live qualification remains outstanding.
- Music analysis: Stemlab in a separate environment; its reviewed CLI command
  bridge exists, supervised execution and evidence import remain planned.
- Instruments: optional FluidSynth CLI adapter, no bundled engine/bank.
  VST3/CLAP scanning/state and native live transport are not implemented.
- Local AI backends: none loaded or bundled. Research capability is not runtime capability.
- Project license: GPL-3.0-only. Optional components retain their own licenses.

The three research reports are archival and checksum-verified. Changes in current
interfaces are recorded in dated addenda. See docs/validation.md for the checks
actually run; CI definitions and future acceptance gates are not evidence of completion.
