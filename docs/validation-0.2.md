# TuneMoves 0.2.0a1 — MIDI production validation

Recorded on 19 December 2026 against the first MIDI production development
increment, based on initial commit `424d69ad253c1adb42bf721984b1d6ed164747a0`.
This record separates measured functionality from the remaining platform gates.

## Local verification

| Gate | Observed result |
| --- | --- |
| Python source suite | **94 passed**, no skips, with an actual FluidSynth 2.4.4 executable enabled. |
| Installed wheel | **94 passed**, no skips, after replacing the editable install with the built wheel. Isolated `python -I` imports proved that both the package and command module loaded from `site-packages`; source-path masking was disabled. |
| Distribution build | Wheel and sdist built successfully; both passed `twine check`. The wheel's 40 source-backed entries and the sdist's 141 source-backed entries matched the checkout bytes. Web assets, licence notices and timeline provenance are present; the sdist also includes the vendor archive, build verifier and original research. |
| Python lint | Whole-project Ruff passed. |
| App UI | Frozen npm install, provenance verification, TypeScript check, Vite build and **11 tests** passed. |
| Shared timeline | **39 Vitest tests + 6 existing Node tests** passed, including pointer/keyboard editing, cancellation and legacy frequency display. |
| Native CLI workflow | Actual subprocesses imported a Type 0 two-channel MIDI file, inspected notes, edited notes/tempo, split channels, assigned two presets, rendered stereo WAV, reused verified caches, exported MIDI and reopened the saved project. |
| Desktop bridge | The packaged Qt WebEngine UI sent an edit and undo through the actual WebChannel; Python state and the visible React interface both changed correctly. |
| Desktop render | A real background FluidSynth render produced 120,000 stereo frames at 48 kHz (0.5 seconds of performance plus 2 seconds of tail); the embedded audio element decoded its metadata. A later edit cleared the stale audio and native file allowance. |
| Native backend build | The pinned official FluidSynth source was downloaded with digest verification, compiled into owned scratch storage, and tested. Executable and runtime both reported 2.4.4; the executable did not dynamically load a different host libfluidsynth. |
| Source hygiene | LF/CRLF policy, metadata, local README links, original research hashes and all 43 discovery IDs are checked by the repository scripts. |

The Qt check used PySide6 6.12.1 with a software/offscreen Linux surface as a
non-root user. Chromium sandboxing stayed enabled. The container emitted expected
GPU, DBus, netlink and udev availability diagnostics; the application workflow
completed successfully. This check verifies decoding and UI state, not an audible
hardware output device or interactive Windows/macOS operation.

Native instrument tests generate an original tiny SoundFont with two distinct
presets. They check preset/channel selection, stereo placement, sustain release,
controller response, output duration and PCM format. Cache tests verify content
hashes, corruption rejection, changed settings and reuse after mixer-only edits.
No third-party samples, paid inference, live MIDI ports or audio devices are used.

## Repeat the checks

From the development checkout, with Python 3.12+ and Node 24+:

```sh
uv sync --locked --extra dev --extra hosted --extra desktop
uv run --no-sync python scripts/build_ui.py
cd ui
npm test
cd ..
uv run --no-sync ruff check .
uv run --no-sync python scripts/check_checkout.py
uv run --no-sync python scripts/verify_repository.py
```

Set `TUNEMOVES_TEST_FLUIDSYNTH` to a real FluidSynth 2.4.4+ executable, then run:

```sh
uv run --no-sync python scripts/check.py --full-suite
uv run --no-sync python scripts/check_desktop.py --fluidsynth /absolute/path/to/fluidsynth
uv run --no-sync python scripts/check.py --build
```

The desktop check defaults to an offscreen software surface and uses the original
test SoundFont. `--screenshot /absolute/path/workspace.png` saves an optional
rendered-workspace image. It does not disable Chromium's sandbox. Native tests
without the explicit executable environment variable are reported as skipped;
those skips must not be presented as native qualification.

To repeat installed-wheel qualification after building, install the wheel with
`uv pip install --no-deps --reinstall dist/*.whl`, confirm the import location with
`uv run --no-sync python -I -c "import tunemoves; print(tunemoves.__file__)"`, and
run `uv run --no-sync python scripts/check.py --installed --full-suite`. Keep the
native executable environment variable set for the four real-render cases.

The CI workflow builds a pinned engine for the Linux/Python 3.12 native gate via
[`build_test_fluidsynth.py`](../scripts/build_test_fluidsynth.py). This development
helper requires Linux build tools, GLib development headers and libsndfile
development headers. The application never downloads an engine or SoundFont.

## Shared timeline provenance

Generic note interactions live in canonical
[react-timeline-sequence PR #10](https://github.com/kieransimkin/react-timeline-sequence/pull/10),
commit `86b4d9185411560a341d39ebb8197b77a13fdb53`. The dependency is an exact packed
build of that unpublished source revision. Its checked-in provenance file records
the source tree, package version, build procedure and hashes. A fresh install,
build and pack reproduced the vendored archive byte-for-byte:

```text
SHA-256: 3e124bcd9b7728a3e0330df311f037a32a454fa198af98c6d9aa69726b3b5ee9
```

TuneMoves reuses this package for note display, selection, move, resize and pitch
changes. Its own code translates those interactions into revision-guarded musical
commands. The development source identifies itself as 0.8.2; no public npm
release is implied.

## Process cleanup regression

The initial repository's
[macOS/Python 3.13 installed-wheel check](https://github.com/kieransimkin/TuneMoves/actions/runs/50524689598/job/155897548785)
failed while force-signalling an already exited process group. The shutdown
helper now observes both the owned process and the output-reader thread before
deciding whether escalation remains necessary. Regression tests cover the
unnecessary second signal and propagation of a real permission failure. Timeout,
cancellation and inherited-output descendant cases remain covered.

Local simulation verifies the fix; the new branch's macOS CI result is the
platform confirmation. The workflow tests Python 3.12, 3.13 and 3.14 on Linux,
Windows and macOS, plus the locked UI rebuild. It also tests the installed wheel
without source-path masking and produces wheel, sdist and source-archive artifacts.

The first development-branch run passed all ten jobs. A later docs-only run
exposed a separate test assumption on macOS/Python 3.14: a 150 ms timeout can
correctly stop Python before it prints startup output. The timeout test now
observes the real child handle and closed output pipe without requiring any
startup output. Descendant coverage waits for an atomic readiness signal before
cancelling a child that ignores SIGTERM, then verifies its actual termination.
The independent bounded-tail test retains output-capture coverage. All 11 focused
process/render checks passed after this test-only correction; runtime behaviour
was not changed to accommodate a test.

## Remaining qualification and delivery gates

- User-facing desktop workflow on Dragon and macOS, including actual audio
  output, dialogs, long projects and native driver behaviour.
- Native Windows VST3 discovery, state restoration, tempo transport, tails and
  missing/crashed plugin recovery. SoundFont rendering does not close this gate.
- Live MIDI/audio input, recording and monitoring. Current MIDI I/O is file based.
- Larger-project performance, persistent history and arrangement/automation.
- Canonical timeline review, release and replacement of the pinned development
  archive with a verified published package.
- Real hosted generation through FlowProviders, real analysis through Stemlab,
  local generation workers and VibeFlow completion events, as mapped in the
  preserved development plan.

The three original research/planning documents remain byte-for-byte unchanged.
Their preservation is verified against `docs/source-manifest.json`.
