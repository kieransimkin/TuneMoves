# TuneMoves composition workspace

The optional React/TypeScript workspace is embedded by the PySide6 desktop shell.
All timeline rendering, note selection, pointer gestures and keyboard geometry
come from the canonical **react-timeline-sequence** component. TuneMoves owns the
musical fields, tick/tempo conversion, project commands and native bridge.

## Development

Use Node 24+. The Vite server binds to loopback:

```sh
npm ci --ignore-scripts
npm test
npm run build
npm run dev
```

From the repository root, `python scripts/build_ui.py` installs the exact
lockfile, verifies the dependency artifact, typechecks/builds, and stages the
bundle and dependency licences in `src/tunemoves/web/`.

The shared note editing API is proposed in canonical
[react-timeline-sequence PR #10](https://github.com/kieransimkin/react-timeline-sequence/pull/10).
The exact source commit is packaged in `vendor/` with provenance and hash checks.
It is an unpublished development dependency, not a claim that npm 0.8.2 has been
released. See [vendor provenance](vendor/README.md) for reproduction and the
planned switch to a normal published version.

## Composition controls

In the desktop app, an editable project snapshot enables:

- Controlled note selection, move, edge resize and semitone changes in the shared
  timeline. Arrow keys edit a focused note; Shift makes horizontal steps finer.
- A note inspector for pitch, start/duration in quarter-note beats, velocity and
  MIDI channel; add/copy/delete actions.
- Undo/redo, track creation/rename/removal, explicit channel splitting, transpose,
  and quantization of either the selected note or the active track's notes.
- Tempo points at an explicit quarter-note beat, plus gain/mute/solo per track.
- Local audition and playback of a native offline render aligned to project zero.
- Read-only authored mix automation curves on the shared timeline, with a
  keyboard-operated authored point navigator. Native sessions can open the
  selected curve and exact tick in the native editor, which owns writes.
  Draft a point at a typed tick or use the playhead, including on empty
  native targets. Move or remove an exact selected point in the native draft
  before applying it. Exported browser snapshots do not carry draft targets.

The desktop menus own project open/save, MIDI import/export, instrument selection,
rendering and audio export. Audio playback here auditions a rendered or selected
file; this is not a live instrument engine. Imported zero-duration note pairs
remain visible and inspectable; field edits can give them a positive duration.

The standalone browser and opened snapshot JSON remain **read-only**. A snapshot
is display/command metadata, not a complete musical project. Opening display JSON
is disabled in the native app so it cannot replace the native authoritative
project. Saving a snapshot explicitly removes its edit-enabled flag.

## Native protocol

The trusted Qt bootstrap installs `window.tunemovesNative.command(string)` and
emits `tunemoves-native-ready`. UI requests use:

```json
{"request_id":"uuid","project_id":"uuid","session_id":"native-generation","expected_revision":3,"command":{"type":"undo"}}
```

Only one command is in flight. UTF-8 payloads are checked against the native
128 KiB limit before a request becomes pending. Editing requires the current
native session ID, which changes when a project is replaced or reopened. The native core validates project/session/revision and
command fields. Validated edits yield a new monotonic revision and fresh
revision-scoped note IDs; the UI clears the old note selection. The
desktop-only `open_mix_automation` action validates the current curve and
authored tick before opening the native dialog; the action itself does not
write the project or advance the revision. `draft_mix_automation_point`
uses the same boundary, validating a current target and tick before adding
an unapplied row seeded from the project sample clock. The
`draft_move_mix_automation_point` and `draft_remove_mix_automation_point`
actions require a current authored point. Move requires an empty destination
tick; neither action writes a project until the native editor applies it. UI preview coordinates
are converted through the MIDI tempo map. Moving a note preserves its tick
duration across tempo boundaries; resizing changes the selected tick edge.

Native callbacks are:

- `window.tunemovesLoadProject(snapshot)`: validated version-1 DTO with score clock,
  optional note edit metadata, history state, mixer/instrument summaries, and
  bounded authored automation point data on the project sample clock.
- `window.tunemovesStatus({request_id,ok,message})`: releases the matching request
  and displays its outcome.
- `window.tunemovesLoadAudio({project_id,session_id,revision,url,name,duration_seconds})`:
  accepts only a matching project/session/revision and a local file URL. The native layer also
  enforces its exact cache-file allowlist.

A project/revision or native `session_id` change immediately invalidates the displayed render and stops
its transport source. Session replacement also clears any pending request. Legacy
display snapshots may omit the session ID and remain read-only. User-selected audio has a distinct “unaligned local
audition” label and uses object URLs, revoked on replacement/unmount. No file is
uploaded, no instrument path is opened by the frontend, and no hosted API is
called. Hosted integrations belong behind FlowProviders; music analysis belongs
to Stemlab.

## Verification

`npm test` exercises strict snapshot validation, default read-only behavior,
revision-scoped note metadata, variable-tempo coordinate conversion, preservation
of tick duration, and stale/remote rendered-audio rejection. Upstream shared
component tests exercise actual DOM pointer/keyboard callbacks and cancellation.
Desktop integration and platform audio qualification are separate checks; these
frontend tests do not establish native engine timing or plugin compatibility.
