# Foundation validation

This is the original 0.1.0a1 validation record. See [0.2 validation](validation-0.2.md)
for the current implementation increment.

Snapshot: **19 December 2026**, TuneMoves **0.1.0a1**.

The maintainer confirmed the final name **TuneMoves**, matching **DanceMoves**.
The source package, commands, launchers, environment variables, project extension,
schema identifiers, desktop bridge, UI bundle and archive root all use that name.
The original research reports retain their original bytes.

This record distinguishes checks performed in the build environment from the
native qualification still needed on the intended workstation. It is not a
remote CI or model-quality report.

## Performed locally

| Check | Result |
| --- | --- |
| Python environment | Linux, Python 3.12.16, uv 0.13.15. |
| Source suite | **40 passed, zero skipped**, with the actual FlowProviders 0.2.0 types and a fixture client. |
| Core/MIDI | Project validation, atomic persistence, tempo conversion, Type 0/1 interchange, controllers, pitch bend, pressure, SysEx, source-byte provenance and explicit unsupported-format rejection. |
| Rendering/processes | Executed bounded fixture processes to test success, failure, timeout, output validation and preservation. The fixtures are not a real synthesizer. |
| Integrations/CLI | Persist/resume/cancel/download delegation, preservation of newer job state, Stemlab argument construction, tempo-aware timeline projection and CLI round trips. No hosted inference was submitted. |
| Storage/repository | Scratch preflight, child environment isolation, cleanup, paths with spaces, links/hardlinks, line endings, archive exclusions and deterministic archive fixtures. |
| JSON schemas | The original example, imported MIDI project and timeline projection validate against the shipped Draft 2020-12 schemas. |
| Static Python checks | Ruff passed for the complete repository. |
| Research preservation | All three original reports match the sizes and SHA-256 values in `source-manifest.json`; all D01–D38 and P01–P05 backlog IDs are present exactly once. |
| Web source | Node.js 24.24.0, npm 11.21.3; clean npm installation, TypeScript check and Vite production build passed. |
| Web reproducibility | Two complete UI builds produced identical hashes for all nine staged files. The generated bundle includes dependency licence texts, a matching script CSP hash and the exact `react-timeline-sequence` 0.8.1 package. |
| Web input validation | Valid snapshots accepted; unsupported schemas, nonfinite duration and duplicate lane identifiers rejected in a JavaScript smoke check. |

## Packaging and fresh-environment checks

- Built the wheel and source distribution through `scripts/check.py --build`;
  both passed Twine metadata checks, including a subsequent `--strict` check.
- Inspected the wheel for the local web entry point, generated-bundle marker and
  all four runtime dependency licence files. Inspected the source distribution
  for root launchers, documentation, schemas, examples and GitHub configuration.
- Extracted the candidate source ZIP to a fresh directory containing spaces.
  A locked development/hosted installation succeeded there. Replaced its editable
  package with the built wheel and confirmed the import came from
  `site-packages`, with source-path injection disabled.
- Ran the full suite against that installed wheel: **40 passed, zero skipped**.
  This establishes installed-resource and import-path behavior, rather than
  relying only on the working checkout.
- Verified the candidate ZIP's CRC and every member against its embedded
  `ARCHIVE-SHA256SUMS.txt`. The archive contains a single `TuneMoves/` root and
  keeps executable shell-launcher permissions and CRLF command scripts.
- Extended and reran the eight repository/storage tests after the final review:
  saved `*.tunemoves.json` projects outside `examples/`, credentials and secret
  JSON files are excluded from future source archives. The original example is
  deliberately retained.

The final delivery also receives manifest/CRC, metadata, initial Git staging and
source-hygiene checks after this record is written. Its checksum manifest covers
this record as well as the source, research and built UI.

## Native and external qualification remaining

The following were **not exercised** in this Linux build environment:

- Visible Qt/WebEngine operation and operating-system file dialogs. The optional
  PySide6 runtime was not installed; the desktop source was syntax checked.
- A browser UI session. The build environment has no installed Chromium binary.
- Windows/macOS execution, PowerShell launchers, Windows ACL behavior on an
  actual Windows filesystem, or native Windows plugin operation. Portable
  storage behavior has local tests; the supplied CI matrix must still run.
- Physical MIDI input/output, an audio device, realtime scheduling, or latency.
- An actual FluidSynth binary and SoundFont. The adapter is implemented, but
  native instrument compatibility and audible output require workstation tests.
- A native VST3/CLAP host, full timeline editing, the live engine, or model
  inference/training. These are planned capabilities, not completed foundation
  features.
- Hosted-provider accounts, billing, provider-specific cancellation semantics,
  real artifact downloads, Stemlab execution or GPU/model qualification.

No API keys, model weights, third-party music, plugin binaries or SoundFonts are
included in the archive. No public package, GitHub repository, release or remote
CI run was created by this packaging task.
