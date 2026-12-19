# Integration contracts

These boundaries are requirements from the project brief. They apply to future
features as well as the initial scaffold. Concrete adapter support is reported by
the installed package and its capabilities, not inferred from this document.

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

## Existing timeline UI

Use [react-timeline-sequence](https://github.com/kieransimkin/react-timeline-sequence)
wherever a timeline is needed: arrangement, notes, lyrics, automation and analysis.
The component owns reusable presentation and interactions. TuneMoves owns musical
semantics, validation, persistence and commands.

The local UI bridge exchanges versioned snapshots, selected object IDs, typed
commands, transport state and permitted local assets. It never sends provider
credentials to JavaScript or permits the timeline to call a hosted provider.

A read-only preview is a valid scaffold integration. Editing and native-engine
transport are separate milestones. The inspected shared timeline's internal
audio-element transport is not a sample-accurate native-engine clock. Add the
external-clock contract upstream before enabling live instrument playback;
disable duplicate browser playback in that mode.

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

[VibeFlow](https://github.com/kieransimkin/VibeFlow) remains the tray integration.
When this adapter is implemented, use its existing discovery and event protocol
for progress, completion and artifact/project links. Reuse the running tray and
its shared writable connection directory. A headless TuneMoves process may still
publish supported events. Creating a second notification application is outside
this project.
