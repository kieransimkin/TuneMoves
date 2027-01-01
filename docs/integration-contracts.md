# Integration contracts

These boundaries are requirements from the project brief. They apply to future
features as well as the implemented milestones. The desktop protocol below
describes version **0.2.0a1**, updated on **19 December 2026**. Concrete adapter
support is reported by the installed package and its capabilities, not inferred
from a research report or planned contract.

## FlowProviders: every external hosted service

[FlowProviders](https://github.com/kieransimkin/FlowProviders) owns all hosted
service access: text composition, music/audio generation, speech, vision,
analysis backends, remote training, uploads, polling, cancellation and artifact
retrieval. TuneMoves must not import a vendor SDK or add direct vendor HTTP calls
to work around a missing upstream operation.

The verified 0.2.0 interface provides `UniversalProviderClient`,
`InferenceRequest`, `InputFile` and `InferenceResult`. Requests identify provider,
operation, model, native inputs and parameters. Typed files preserve bounded
bytes, filename and MIME information. Results retain native output, artifacts,
job identity, status, usage and metadata. Consult the upstream
[universal guide](https://github.com/kieransimkin/FlowProviders/blob/main/docs/universal-providers.md)
for actual accepted operations and provider-specific fields.

The application integration must:

1. Validate the requested operation against the installed provider's support.
2. Resolve credentials through the configured secret resolver, outside project
   documents and logs.
3. Submit once and persist the returned job immediately. Poll or resume that job
   rather than submitting again after a timeout.
4. Distinguish cancellation of local waiting from confirmed remote cancellation.
5. Retrieve artifacts through FlowProviders' supported transfer path, verify
   outputs, and commit them as new takes with provenance.
6. Preserve unknown cost, quota and entitlement values as unknown.

The 0.2.0 implementation covers buffered HTTP and asynchronous jobs. Its existence
does not promise a realtime WebSocket adapter or support for every model in the
research. Missing hosted capabilities are work in FlowProviders. The initial
scaffold does not run paid inference or auto-download model weights.

## Stemlab: all musical/audio analysis

[Stemlab](https://github.com/kieransimkin/Stemlab) owns source separation,
audio-to-MIDI, beats, tempo, downbeats, key/chords, pitch/voicing, structure,
lyric/phoneme alignment, sonic measurements and evaluation of generated output.
TuneMoves requests evidence, presents it for review and applies an explicit
project change. It does not duplicate Stemlab's model stack.

The target request records the source asset/hash, selected range, requested
analysis, backend/configuration identity and expected output roles. A result
records source offsets, time units, model/revision, confidence and provenance.
These are application-side requirements; they do not imply that a universal
Stemlab endpoint already implements every field.

Audio-derived notes remain estimated performances. A corrected score, original
recording and later instrument render are separate artifacts. Music analysis used
inside a generation workflow still belongs to Stemlab; a model's native codec
encoder or text/phoneme frontend remains part of its synthesis implementation.

Run Stemlab in a separately compatible environment when its model dependencies
require it. If Stemlab needs a hosted backend, that backend still goes through
FlowProviders. Do not force every analysis model into the application's Python
3.12+ environment merely to avoid a local process boundary.

## Gobshite: reviewed speech corpus

Gobshite owns collection, review, qualification and export. TuneMoves owns
synthesis training, with StemLab providing reusable audio analysis. The
[initial research clip ingestion API](gobshite-corpus.md) requires the original
live registry revalidation callback and retains native PCM and scoped staged
annotations. Historical wire identifiers remain stable. No training authority
or production synthesis capability is implied by the ingestion API.

## Existing timeline UI

Use [react-timeline-sequence](https://github.com/kieransimkin/react-timeline-sequence)
wherever a timeline is needed: arrangement, notes, lyrics, automation and analysis.
The component owns reusable presentation and interactions. TuneMoves owns musical
semantics, validation, persistence and commands.

### Canonical editing dependency

Controlled note selection, pointer move/pitch/resize, keyboard edits, and bounded
note geometry are implemented in the canonical component's
[draft PR #10](https://github.com/kieransimkin/react-timeline-sequence/pull/10),
at commit
[`86b4d9185411560a341d39ebb8197b77a13fdb53`](https://github.com/kieransimkin/react-timeline-sequence/commit/86b4d9185411560a341d39ebb8197b77a13fdb53).
The source manifest is **0.8.2**, an unpublished development version. TuneMoves
does not claim that this source has been released on npm.

The exact build is pinned as
[`ui/vendor/react-timeline-sequence-86b4d9185411.tgz`](../ui/vendor/react-timeline-sequence-86b4d9185411.tgz).
Its [provenance record](../ui/vendor/react-timeline-sequence.provenance.json)
contains the canonical commit/tree, build commands, runtime versions, and
SHA-256/SHA-512 digests. The [vendor guide](../ui/vendor/README.md) explains the
interim packaging: upstream does not commit `dist`, while installation here uses
`npm ci --ignore-scripts`. Every UI build verifies the archive and lockfile
integrity. Replace this pin with a reviewed published version after the normal
upstream release process. No second note renderer is maintained in TuneMoves.

Note lanes opt into `valueScale: "midi"`; the component's default frequency
display remains compatible with other consumers. Shared callbacks carry seconds
and MIDI pitch. TuneMoves converts those coordinates using the authored tempo
map, preserves tick duration when moving across tempo boundaries, and owns
musical quantization, channel/velocity fields, history and saved state. Neither
MIDI display nor this tempo conversion is audio analysis.

### Editable Qt bridge

The desktop installs Qt's trusted local WebChannel script in the main world,
exposes `window.tunemovesNative.command(string)`, and dispatches
`tunemoves-native-ready`. The frontend enables editing only when that native
port exists, the snapshot enables editing, a current `session_id` is present,
and no command is pending. The standalone browser remains read-only. A timeline
snapshot is not a complete saved musical project.

Every native command uses exactly these five envelope fields:

```json
{
  "request_id": "d6311093-21a0-4cc5-a04e-fd5c416fd06d",
  "project_id": "10000000-0000-4000-8000-000000000001",
  "session_id": "11111111111111111111111111111111",
  "expected_revision": 3,
  "command": {"type": "undo"}
}
```

`request_id` identifies the pending response. `session_id` is a fresh 32-character
lowercase hexadecimal generation ID whenever the native controller replaces or
reopens a project. It is not part of the saved musical project. The native
controller validates project, session and revision before applying the command;
opening a different copy with the same project ID/revision cannot authorize an
old queued edit. Duplicate JSON fields, nonfinite values, unknown envelope fields
and documents larger than **128 KiB in UTF-8** are rejected. The UI checks that
size limit before marking a request pending.

The command payload follows [command.schema.json](../schemas/command.schema.json)
and the Python session's cross-field validation. Current commands cover track
creation/rename/removal/channel splitting; note add/update/delete; transpose;
quantize; tempo and mixer changes; instrument assignment; and undo/redo. The
React controls issue the musical edits and mixer commands. Native menus own
instrument selection, project/MIDI files and rendering. The CLI accepts command
payloads separately; it does not use this Qt envelope.

| Direction | Entry point | Contract |
| --- | --- | --- |
| Native → UI | `tunemovesLoadProject(snapshot)` | Version-1 display DTO, authored tempo map and PPQ, lanes, revision-scoped note metadata, history flags, mixer/instrument information, and native session ID. |
| UI → native | `tunemovesNative.command(serializedEnvelope)` | One guarded request in flight; Python remains authoritative. |
| Native → UI | `tunemovesStatus({request_id, ok, message})` | Releases the matching pending request and displays its outcome. Native menu/job messages use a different request ID and do not release a user command. |
| Native → UI | `tunemovesLoadAudio({project_id, session_id, revision, url, name, duration_seconds})` | Accepts a render only for the current project/session/revision and a native local file URL aligned to project zero. |

The DTO is described by
[timeline-snapshot.schema.json](../schemas/timeline-snapshot.schema.json).
Note IDs such as `note:4:7` identify paired event positions within that
revision, not permanent musical objects. Accepted edits, including undo/redo,
advance the revision; the UI clears selection and consumes the fresh snapshot.
A rejected command returns authoritative state and an error status. The UI does
not optimistically mutate the saved project. An imported zero-duration pair can
remain visible; newly created or updated notes must have positive tick duration.

The UI validates bounded snapshots: at most 256 tracks, 100,000 notes, seven days
of displayed time, and bounded text/grid/tempo metadata. Browser-opened snapshot
JSON is limited to 16 MiB. Opening snapshot JSON is disabled in the native app so
display data cannot replace its authoritative project; saved display snapshots
disable editing. The native DTO can include a saved instrument descriptor, but
the frontend retains only its kind for display and never opens its asset path.

### Render audition and remaining transport work

A project/revision/session change invalidates displayed audio. Session replacement
also clears the pending request. Native render workers freeze their source state;
a late result from an earlier session or revision remains a separate output and
is not loaded as the current audition. The native request interceptor permits
only packaged resources and the exact approved local audio path; invalidation
clears that audio allowlist. User-selected audio uses a temporary object URL,
is labelled as unaligned local audition, and is not saved into the project.

The shared component's audio-element transport auditions a rendered or selected
audio file. A sample-accurate native-engine clock and live instrument playback
remain separate milestones. Add their external-clock contract upstream before
enabling that mode, and disable duplicate browser playback there. The current
bridge does not exchange a live engine transport state. It never sends provider
credentials to JavaScript or permits React to call a hosted provider.

## Native instruments and local model workers

Instrument requests identify the project revision, MIDI/events, tempo map,
instrument/preset state, sample rate, range, latency policy and tail length.
Results return validated audio plus a receipt. Scan and render failures leave the
project and source material intact. Plugin binaries and commercial sample banks
are dependencies, not portable project assets to redistribute automatically.

Local generation workers have model-specific capabilities and isolated
environments. A native codec, latent, token sequence, ABC score and MIDI file are
different artifact types. Saved intermediate states carry their required decoder,
conditioning, timing and version metadata. Unsupported controls fail clearly;
they are not silently discarded.

Remote execution of the same model is a hosted service and therefore uses
FlowProviders. Resource profiles are measured on the actual target hardware;
published accelerator results do not qualify Dragon automatically.

## VibeFlow

[VibeFlow](https://github.com/kieransimkin/VibeFlow) remains the tray integration. Install TuneMoves with
`uv sync --extra desktop --extra vibeflow` for desktop or `uv sync --extra vibeflow`
for CLI jobs. Both use the existing local discovery registry and a TuneMoves
producer socket. Desktop generation and explicit WAV exports supervise the
shared tray; CLI rendering and generation never start it.

Only validated final WAVs are sent to an already subscribed local receiver.
TuneMoves checks the entire PCM stream before offering it to VibeFlow.
Generation receipts, project files, prompts, lyrics and provisional audio are
not sent. In-app audition renders do not create archived copies. Failed and
cancelled jobs do not announce a final file. VibeFlow may keep an archived
copy of delivered audio; if unavailable, the ordinary job still works and the
output is not queued for later replay. This integration does not yet send
inference progress or project links.

## Gobshite: private speech research corpus

Gobshite owns collection, review, qualification and corpus exports; StemLab
owns reusable audio analysis; TuneMoves owns synthesis model training. The
historical export schema remains stable. TuneMoves may consume an exact native
clip or plan reference-only splits for a single pinned export after a trusted
live original-registry revalidation. Group linked source/speaker identities
transitively, retain staged-versus-final transcript distinctions and never
interpret a plan or import receipt as authorization to train. See
[the speech corpus consumer contract](gobshite-corpus.md) for the current
implemented API and outstanding qualification gates.
