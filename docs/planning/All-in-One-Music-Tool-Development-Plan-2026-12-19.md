# Development Plan: An All-in-One Music Production Tool

## Proposal and assumptions

**Build one desktop composition and production workspace with a durable musical project model, a native instrument-rendering service, and replaceable AI providers.** The same project should hold editable notes, performances, lyrics, recordings, generated audio, instruments, effects and finished mixes.

**Required integration boundary: every external hosted service must be accessed through FlowProviders.** This includes hosted music, text/composition models, speech, analysis, remote training, uploads, job polling/cancellation and retrieval of generated assets. Vendor SDKs, credentials and service-specific network behavior belong in FlowProviders provider implementations. The desktop application and project core never call hosted vendors directly. Missing support is implemented in FlowProviders rather than bypassing it. Local instruments and model workers may use local IPC.

**Required analysis boundary: use Stemlab wherever music analysis is necessary.** Separation, audio-to-MIDI, beats/tempo/downbeats, key/chords, pitch and voicing, structure, lyric/phoneme alignment, sonic measurements and analysis used to evaluate generated music belong there. Extend Stemlab for a demonstrated missing capability. If an analysis backend is hosted, Stemlab accesses it through FlowProviders. The production application presents and applies those results; it does not grow a competing analysis stack.

**Required UI reuse: use the existing `react-timeline-sequence` wherever a timeline is needed.** Arrangement, note/performance views, lyric timing, automation and analysis share that component's geometry and transport presentation. Add reusable editing and external-clock capabilities to the canonical package; keep project commands and persistence in the application.

The first release milestone is concrete: **import a MIDI file, edit it, assign instruments, audition it, render it through a real instrument, export WAV and MIDI, then reopen the project intact.** Add AI creation through that established project and rendering system.

This plan assumes Dragon's Windows workstation, RTX 4060 Ti 8GB and 32GB RAM; WSL remains available for model workers. It favors a Python/PySide6 desktop shell embedding the existing React timeline, native Windows plugin/audio execution, and integration with the existing DanceFlow tools. These are proposed implementation decisions, not changes already made. No code, models, plugins or paid services have been installed.

The research companion documents the model architectures and papers behind these choices. Current software documentation was checked on 19 December 2026. Effort estimates below are planning ranges requiring refinement after the initial repository and host-compatibility work.

### Reading guide

Sections 1–12 define the product, project model, MIDI/audio engine and core roadmap. Sections 13–15 specify the FlowProviders, Stemlab and generation-stage contracts. Sections 16–20 map 38 model/research discoveries and five patent records to implementation work. Section 21 details reuse and extension of the existing timeline. Sections 22–26 cover training, evaluation, complete user workflows, repository ownership and delivery gates. Source links accompany the findings; implementation proposals are identified separately from verified upstream features.

## 1. Product scope

The application should support both composing instructions for instruments and working directly with recorded/generated sound. It should not require every musical idea to pass through an AI song model.

| Output or task | Creation/editing route | Deliverables |
|---|---|---|
| Full songs | Lyrics, sections, chords, MIDI parts, recordings and AI takes | Stereo master, stems, MIDI, project archive |
| Instrumentals and backing tracks | Manual/assisted composition, reference audio or text generation | Mixes, loops, instrument parts |
| Melodies, basslines, chords and drum patterns | Piano roll, step sequencer, live MIDI, constrained composition assistance | Editable clips, MIDI files and rendered audio |
| Individual instrument performances | MIDI through VST3, sampler, SoundFont/SFZ instrument or external hardware | Audio tracks and reusable instrument assignments |
| Singing | Notes/lyrics/phonemes through a singing provider, recorded vocals or generated song takes | Vocal audio, aligned lyric events and supported symbolic data |
| Spoken material | Recording or a TTS provider | Voiceovers, intros, narration and spoken interludes |
| Sound design | Synthesis, sample manipulation, effects or text/audio generation | One-shots, textures, transitions and loop packs |
| Film/video sound | Timeline cues, video-conditioned effects and music arrangements | Aligned audio/stems and video-reference metadata |
| Alternative arrangements | Reusable sections, parameter changes, alternate takes and batch jobs | Versions that retain their source composition and settings |

Notation and MusicXML should become supported views/exchange formats after the piano roll and timeline are dependable. Advanced engraving, collaborative cloud editing and a full plugin marketplace are later products rather than prerequisites for producing music.

## 2. The core user workflows

### Compose and perform

Start an empty project or import MIDI. Set tempo, meter and key annotations. Create sections and tracks. Enter notes through the piano roll, chord lane, drum grid or a MIDI keyboard. Assign an instrument, edit its sound, and record or draw expression. The user hears the same arrangement that the offline renderer will process.

### Generate and develop

Enter a style description, lyrics, a melody or reference recording. Choose a provider whose capabilities match the task. The result arrives as a new take: audio, symbolic material or both. Place it on the timeline, compare versions, edit sections, and combine it with recorded or instrument-rendered tracks.

### Rework existing audio

Import a recording, analyze timing, optionally separate sources and estimate MIDI. Retain the recording as the authoritative source. The estimated notes become an editable alternative that can drive a different instrument. A cover model offers another route, but it must not be described as preserving exact notes unless that capability is demonstrated.

### Deliver

Choose master, selected tracks, stems, loops, individual MIDI parts, a complete MIDI arrangement or a portable project. Export settings specify range, sample rate, bit depth, tails and naming. Files and their render receipts remain associated with the project.

## 3. Architecture

The project core is the common language between the editors, assistant, model providers and audio engine.

```mermaid
flowchart TD
    U["Shared React timeline and editing workspace"] --> P["Versioned musical project"]
    P --> M["MIDI and automation scheduler"]
    M --> I["Native instruments and effects"]
    P --> G["Generation jobs"]
    G --> L["Local model workers"]
    G --> H["FlowProviders"]
    H --> R["Hosted services"]
    P --> S["Stemlab analysis"]
    S --> H
    S --> P
    L --> A
    R --> A
    G --> A["New audio or musical takes"]
    A --> P
    I --> X["Audio mixer and renderer"]
    P --> X
    M --> E["External MIDI devices"]
    X --> O["Playback, recording and audio export"]
    P --> F["MIDI and project export"]
```

| Component | Proposed implementation and responsibility |
|---|---|
| Desktop UI | PySide6 shell with the existing `react-timeline-sequence` workspace; extend the shared React package for arrangement, piano roll, lyrics and automation; native plugin editors remain separate |
| Project core | Python package with versioned typed data, tempo conversion, validated commands, revision checks and undo/redo |
| Project storage | Manifest plus SQLite project/asset metadata; ordinary media files and plugin-state blobs; atomic saves and migration support |
| Offline instrument service | First adapter: DawDreamer in a supervised native Windows process; FluidSynth fallback; retain a replaceable backend contract |
| Live audio service | Native C++ service when low-latency plugin performance is introduced; JUCE is the preferred implementation subject to the chosen distribution licence |
| MIDI file and device adapters | Mido for event-level file handling; a native device/scheduling layer for low-latency operation |
| External-service access | FlowProviders exclusively; extend its provider implementations for missing hosted capabilities, including authentication, uploads, polling, cancellation and downloads |
| Local AI orchestration | App job graph and local worker adapters; reuse FlowProviders local-provider interfaces where they fit |
| Analysis | Stemlab exclusively for musical/audio analysis; extend its registries where needed and preserve source/model identity; hosted backends use FlowProviders |
| GPU workers | Separate Python environments/processes; native Windows or WSL per backend; measured memory profiles and queued execution |
| Notifications | VibeFlow progress/completion previews and artifact links; it remains the tray/notification integration |
| Workflow integration | App-owned job graph, with a later WorkflowMoves adapter where the existing interfaces fit |

Keep the audio callback independent of Python UI work, model inference, file downloads and network responses. For the initial offline version, playback can use rendered/cached audio. Live VST keyboard performance is an explicit later engine milestone rather than an assumed feature of a batch-render API.

### Why these host choices?

DawDreamer's current documentation covers routing graphs, plugin state, MIDI, tempo-aware automation and recording intermediate processor outputs. That makes it a useful first offline arrangement backend. Pedalboard provides a simpler instrument/effect API and is a good diagnostic or one-instrument prototype, but its inspected instrument interface is based on timed messages rather than a complete tempo-map/transport contract. Validate candidate plugins in a short host spike before committing to a backend.

Sources: [DawDreamer documentation](https://dirt.design/DawDreamer/), [DawDreamer repository](https://github.com/DBraun/DawDreamer), [Pedalboard official instrument examples](https://github.com/spotify/pedalboard).

DawDreamer's plugin editor call blocks its Python thread until the editor closes. Initially open a separate native plugin window in the worker; do not embed it in Qt. Keep project-aware MIDI export in the project core because the renderer's own export path is documented in absolute time. The core must preserve the intended tempo map and musical positions. Sources: [plugin editor/state guide](https://github.com/DBraun/DawDreamer/blob/main/docs/user_guide/plugin_processor.rst), [timing guide](https://github.com/DBraun/DawDreamer/blob/main/docs/user_guide/index.rst).

Windows VST3 binaries must run in a compatible Windows host. WSL can run generation workers while the Windows host handles plugins, MIDI devices and the sound interface. File/job boundaries should carry explicit host paths and asset IDs rather than assuming Windows and WSL use identical paths.

For a future native engine, [JUCE](https://juce.com/features/) already supplies audio/MIDI and plugin-hosting facilities. Direct hosting through the [VST3 SDK](https://github.com/steinbergmedia/vst3sdk) is an alternative if the application needs a more narrowly licensed foundation and can absorb additional engineering work. CLAP should be another instrument format behind the same interface, not a different project model.

## 4. Project data and timing

MIDI is an exchange format, not a sufficient native project format. It cannot hold the whole application state: audio takes, plugin dependencies, generation provenance, undo history and alternate arrangements all require additional records.

| Object | Required contents |
|---|---|
| Project | Stable ID, schema version, revision, sample rate, tempo/meter maps and asset catalogue |
| Section | Musical range, name, lyrics, chord annotations and arrangement notes |
| Musical clip | Notes, rests, articulations, lyric associations, loop boundaries and track assignment |
| Performance | Original input events, velocities, release timing, pitch/controller curves and optional per-note expression |
| Audio asset | Immutable source file, content hash, sample rate, channel layout and provenance |
| Audio clip | Source range, project location, fades, gain, warp markers and time-lock policy |
| Track | Clips, instrument, effect chain, sends, outputs and automation |
| Instrument instance | Plugin/provider ID, version, preset/state blob, channel layout and sample dependencies |
| Render recipe | Exact project revision, range, transport, states, automation, engine version, format and tails |
| Rendered take | Produced assets, recipe reference, alignment/latency metadata and completion state |
| Generation job | Provider/model revision, input assets, selected objects, seed/settings, output contract and cancellation state |
| Derived relationship | Rendered from, transcribed from, separated from, edited from or regenerated from |

Composition, performance and audio should coexist. Quantizing a recording creates an edited performance; it must not erase the original timing. Audio-derived MIDI is an estimate with an origin, not an assertion that the audio generator internally used those notes.

### Three time coordinates

Use rational quarter-note positions for musical content, absolute project time for video/recording anchors, and integer sample positions for rendering. Convert through one authoritative tempo map. Meter affects bar/beat display without changing the meaning of a quarter note.

Every audio clip and automation lane declares whether it follows beats or remains fixed in seconds. Tempo edits then have defined behavior: move, stretch, or remain fixed. Support tempo changes first; tempo ramps can follow with a specified export approximation. Include pickup bars, pre-roll and events before the nominal song start.

Retain raw imported MIDI events and the original file alongside the normalized view. Initially support SMF Type 0 and Type 1. Treat Type 2 as independent sequences requiring an explicit import choice, and detect unsupported timing encodings rather than silently converting them incorrectly. A MIDI track is not necessarily an instrument or a channel.

Source: [Mido's Standard MIDI File documentation](https://mido.readthedocs.io/en/stable/files/midi.html).

## 5. The MIDI-to-instrument rendering subsystem

This subsystem is a first-class feature with its own API and command-line entry point. It should work without any AI models loaded.

### Import and instrument assignment

Read note on/off, velocity, release velocity where available, sustain, pitch bend, channel pressure, polyphonic pressure, controller changes, bank/program changes, tempo, meter, markers, lyrics and supported SysEx. Preserve events not yet exposed in the editor. Detect percussion routing and offer a General MIDI mapping when a compatible fallback bank is selected.

The instrument browser records format, stable plugin ID, architecture, path, version, inputs/outputs, available parameters and successful scan state. Scan each candidate in an expendable worker with a timeout. A crash produces a recoverable failed-scan entry. Missing plugins produce placeholders with their stored state and any frozen audio; they must not silently substitute an unrelated sound.

Allow one instrument per track initially, with MIDI-channel routing. Add multitimbral and multi-output configurations after the basic route is reliable. Do not treat “track 1” as synonymous with MIDI channel 1 or piano.

### Render execution

1. Freeze the requested project revision and resolve instruments, samples and preset states.
2. Convert beats to sample times using the complete tempo map.
3. Build the audio graph and determine channel layouts and latency compensation.
4. Initialize plugins with sample rate, block size and transport context.
5. Restore bank/program/controller state and required pre-roll.
6. Dispatch notes and automation at the correct offsets within each processing block.
7. Process instrument outputs through track effects, sends, buses and master routing.
8. Flush note releases, sustain and effect tails using a declared tail policy.
9. Export the requested master/tracks/buses and validate the assets.
10. Commit the render receipt and new audio take atomically.

Host tempo and bar position must reach tempo-synchronized plugins, not merely affect when note messages are dispatched. A delay set to dotted eighth notes should follow the same transport as the sequencer. Tails need a maximum bound for instruments with indefinite release or feedback; provide a user-defined duration when automatic detection is inappropriate.

Some plugins require real-time processing or UI initialization. The host contract should advertise offline capability and provide a compatible real-time render route where needed. A fast render must not be assumed correct merely because it returned nonempty audio.

Source for the block-processing/event/parameter host model: [Steinberg VST3 SDK documentation](https://github.com/steinbergmedia/vst3sdk/blob/master/README.md).

### Fallback instruments

Provide an installed SoundFont route through FluidSynth so imported MIDI can be heard without a commercial plugin. The engine and the sample bank are separately licensed assets. A user can select an existing bank; choose and verify a redistributable default bank during Phase 0 for the standalone installer. An optional SFZ sampler can follow for more detailed sampled instruments. Original sfizz is archived; evaluate a maintained library fork such as dusk-fizz and its actual supported targets before adopting it. Later add a small built-in oscillator/drum sampler for predictable testing and simple sound design.

Sources: [FluidSynth](https://www.fluidsynth.org/), [offline file renderer](https://www.fluidsynth.org/api/FileRenderer.html), [sfizz archive/release status](https://github.com/sfztools/sfizz/releases), [dusk-fizz scope](https://github.com/dusk-audio/dusk-fizz).

### Live MIDI and external hardware

Support device enumeration, input/output selection, timestamps, recording, channel filtering, keyboard splits and learnable controller mappings. Stop, seek, device disconnect and panic must release active notes and restore a known controller state. On seek, chase relevant controllers and instrument state and define whether notes spanning the seek point retrigger.

External MIDI output is separate from file export. It can drive hardware synths or another application. Rendering a hardware instrument requires real-time playback plus audio capture, with measured round-trip latency and an explicit audio-input route.

Preserve rich internal expression for later MPE/MIDI 2.0 support. Do not promise lossless conversion of every newer expressive feature into a conventional MIDI 1.0 file. Export should identify concrete losses.

## 6. Composition and editing

The composition workspace should use the existing shared timeline for section/arrangement lanes, piano roll, drum sequencing, chord annotations, lyrics with note/word associations, automation and alternate takes. Extend its generic interactions rather than building a second Qt timeline. Basic operations include transpose, quantize, humanize, repeat, vary, split, merge, stretch, velocity shaping and harmonization.

Implement manual and algorithmic composition first. Scale/chord constraints, rhythmic templates and repeat/variation operations provide useful assistance without a model. An LLM or symbolic model can later generate structured note/section edits through the same command interface. Validate ranges, durations, overlapping events, instrument capabilities and the user's selected edit region.

AI edits are transactions against a project revision. “Change the bass in bars 17–24” must return either a validated musical patch or a new audio take. Preserve the old version and enable audition/undo. If the user changes that region while generation runs, insert the result as an alternate take or rebase it; never silently overwrite newer work.

For symbolic edits, unaffected notes can be preserved exactly. For generative audio edits, the preservation guarantee depends on masks, context and splice boundaries. The interface should state the actual behavior of the selected operation.

## 7. AI provider strategy

An all-in-one tool needs multiple capability types rather than one universal prompt box.

| Capability | Input/output contract | Initial route |
|---|---|---|
| Symbolic composition | Musical context → structured notes/chords/sections | Deterministic helpers, then a validated language-model provider |
| Instrument rendering | Performance events + instrument state → audio | Native Windows render service; SoundFont fallback |
| Full-song generation | Description/lyrics/optional reference → song take | ACE-Step 1.5 standard 2B locally; supported hosted provider adapter |
| Instrumental/SFX generation | Text/audio/mask → audio take | Stable Audio 3 Small/Medium |
| Score-guided neural performance | Supported score/melody representation → audio | Experimental YuE2 adapter; later eligible specialist models |
| Speech | Text, voice settings/reference → speech | Qwen3-TTS locally; optional hosted TTS |
| Singing | Notes/phonemes/lyrics/reference → vocal audio | DiffSinger/compatible voicebank or an officially supported singing service |
| Transcription | Audio/stems → estimated notes and confidence/provenance | Existing Stemlab backend registry |
| Separation/alignment | Audio → derived stems/timing/lyric associations | Existing Stemlab interfaces |
| Video audio | Video/text → synchronized audio | Optional LiveAudio/MMAudio research adapters, with their actual usage terms |

Use ACE-Step as the first local song backend because its permissive code/weight terms simplify integration. Flash can be an optional adapter after its primary-music-service restriction is resolved for the intended distribution. A model being downloadable does not make it suitable for bundling in a music-generation service.

Hosted integrations must be implemented inside FlowProviders using supported APIs or account-connected interfaces. For Suno, the current official MCP is the supported integration evidence identified in the research; a FlowProviders adapter would own that client and its account connection. Do not base the product on an unofficial scraped API. For a first conventional hosted API provider, evaluate StepAudio 3 Music, Eleven Music or Lyria against the required task and account access. The application sees the same FlowProviders capability/job/artifact boundary for all of them.

Sources: [ACE-Step](https://github.com/ACE-Music/ACE-Step-1.5), [Flash licence](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE), [Stable Audio 3](https://github.com/Stability-AI/stable-audio-3), [Suno MCP](https://suno.com/mcp), [StepAudio API guide](https://platform.stepfun.ai/docs/en/guides/models/stepaudio-3-music).

### Provider contract and job management

Providers declare supported inputs, outputs, maximum duration, reference semantics, timing guarantees, sample rates, streaming behavior, memory requirements and adapter support. Results include actual artifacts and provenance. Do not fabricate MIDI, lyric timestamps or stems when the provider returns only a mixed waveform.

A job captures model revision, seed when supported, requested range, conditioning assets, adapter identities/strengths and output settings. Cache intermediate plans, tokens and latents when exposed, but treat them as model-specific formats. A universal latent format is not a practical first goal.

On Dragon, reserve capacity for audio playback, allow one heavy GPU job at a time initially, and unload stage-specific models where supported. Keep cancellation, progress, resumable download and worker failure explicit. A job that runs out of VRAM must leave the project usable and the original takes intact.

## 8. Reuse the existing tools

Stemlab's current MIDI documentation already describes Basic Pitch, piano-specific models, Transkun, MR-MT3 and YourMT3 adapters, preserving the original model-generated MIDI and provenance. Reuse this registry and its source-specific input selection rather than building a second transcription stack. The same documentation states the limits: a pitched-stem transcriber and a full-mix instrument-labelled transcriber solve different tasks, and estimated parts are not newly separated audio stems.

Source: [Stemlab MIDI documentation](https://github.com/kieransimkin/stemlab/blob/main/docs/midi.md).

| Existing project | Proposed integration |
|---|---|
| react-timeline-sequence | Mandatory shared timeline UI; generic note/clip/automation editing, synchronized viewports and native-engine transport mode are implemented upstream |
| FlowProviders | Mandatory boundary for every hosted service and its authenticated uploads/results; provider discovery, capabilities and normalized job/artifact handling; optional local adapters where supported |
| Stemlab | Mandatory music-analysis boundary: separation, transcription, beat maps, harmony, pitch, lyrics, sonic evidence and evaluation; extend canonical backends rather than duplicate them |
| DanceRudiments | Consume/export beat and per-word timing metadata where its current schema supports it |
| FrameRudiments | Use finished audio, stems, MIDI and timing to drive visual/video generation |
| VibeFlow | Show progress, completion previews and links to the project/output; reuse its discovery and notification path |
| Potbot | Optional conversational command client using the same validated project operations |
| WorkflowMoves | Later reusable multi-stage workflows, if the existing workflow contracts fit |

The first implementation phase must inspect those repository interfaces and licence boundaries. This table assigns proposed roles; it does not assume undocumented APIs already exist. Shared libraries should be extracted only where there is real reusable code and a stable boundary.

## 9. Mixing, recording and output

The production layer should provide audio recording, comping/alternate takes, clip fades, level/pan, sends, buses, automation, latency compensation and track freeze. Begin with a simple stereo mixer and a small reliable effect set. Keep a frozen render available when an instrument is missing or background generation consumes resources.

Export WAV and FLAC masters/stems, preview MP3 when its encoder is available, MIDI Type 0/1, selected MIDI parts, loop/sample packs and portable projects. Later add MusicXML and broader interchange after testing target applications. Offer 44.1/48kHz as common project/output choices, with additional rates exposed when the engine and instruments support them. Use floating-point processing internally and apply export conversion/dither at the appropriate final boundary.

Define stem modes precisely: dry instrument tracks, tracks with inserts, separate send/bus returns, or separated estimates from a finished mix. Tracks independently passed through nonlinear master processing will not necessarily sum to the original master. Export routing should make the intended relationship explicit.

Store plugin states, model settings and source references with each render, but do not automatically copy third-party plugin binaries or sample libraries into a project archive. A portable package contains owned media and dependency manifests, with frozen audio as a practical fallback.

## 10. Development roadmap and acceptance gates

Effort ranges are indicative **engineer-weeks**, not a promised delivery date. They assume an experienced Python developer with access to C++ audio expertise. Work on model adapters can overlap with editor work after the project/asset contracts are stable. A broader compatibility matrix or custom native host will increase effort.

| Phase | Scope | Indicative effort | Exit gate |
|---|---|---|---|
| 0. Contracts and host proof | Repository audit, project schema, licence choice, tempo model, one VST3 and fallback render experiment | 1–2 weeks | A known MIDI fixture renders through an actual instrument with tempo changes and a saved preset |
| 1. Usable MIDI-to-audio tool | Import/export, simple piano roll, tracks, instrument mapping, cached playback, WAV rendering, CLI | 2–4 weeks | Import → edit → listen → render → MIDI/WAV export → save/reopen succeeds |
| 2. Arrangement and mixer | Audio clips, sections, routing, fades, automation, freeze, plugin states and recovery | 3–5 weeks | A multitrack song renders with correct timing/tails and recovers from a missing plugin |
| 3. Live performance and recording | Native audio/device service, keyboard input/output, monitoring, audio/MIDI recording and transport | 3–6 weeks | Supported interface and keyboard pass sustained playback/recording without stuck notes or UI-caused dropouts |
| 4. AI creation and editing | ACE-Step and SA3 adapters, typed symbolic edits, takes, masks, job ledger, VibeFlow integration | 3–5 weeks | Local generation returns aligned takes; cancellation/OOM and stale project revisions preserve the session |
| 5. Analysis and specialist output | Stemlab reuse, transcription review, singing/TTS, video cues, selected hosted adapters | 3–6 weeks | Recording → transcription → corrected MIDI → new instrument render works with provenance intact |
| 6. Production beta | Packaging, dependency recovery, export presets, hardware/plugin matrix, performance profiling and documentation | 3–5 weeks | A fresh supported Windows install can create, reopen and deliver representative projects |

A meaningful first deliverable is Phase 1, approximately 3–6 engineer-weeks including the initial proof. The full sequence is substantially larger, approximately 18–33 engineer-weeks before additional scope. Re-estimate after Phase 0 using actual compatibility findings. The goal is to deliver useful complete workflows at each gate.

### First implementation backlog

1. Inspect current released Stemlab, FlowProviders, react-timeline-sequence and VibeFlow contracts and select supported reuse points.
2. Set the application/host licence and pin candidate runtime dependencies.
3. Define project, note, clip, tempo-map, instrument-state and render-recipe schemas.
4. Implement save/reopen, revision IDs, atomic asset commits and undoable commands.
5. Create MIDI import/export with preserved raw events and a normalized note view.
6. Build a tempo-to-sample scheduler with explicit rounding rules.
7. Implement FluidSynth instrument rendering and the first native Windows VST3 adapter.
8. Add plugin scanning, state persistence, failure isolation and missing-plugin placeholders.
9. Extend the existing timeline with minimal piano-roll edits and track/clip adapters; reuse its transport for cached playback.
10. Add WAV/MIDI export with release tails and a render receipt.
11. Connect progress/completion to the existing tray integration.
12. Run the acceptance project, then package a usable first release before expanding the model catalogue.

## 11. Verification that matters

| Risk | Meaningful acceptance check |
|---|---|
| Incorrect musical timing | A diagnostic project with multiple tempo/meter changes, triplets, pickup notes and long durations maps to expected sample positions |
| Lost MIDI expression | Import/export preserves sustain, bend, bank/program, channel identity, markers and raw unsupported events according to the declared format |
| Hanging notes or bad seeking | Repeated stop/seek/loop/device-disconnect operations end cleanly and restore controller state |
| Missing preset state | Reopen a project and compare controlled deterministic-instrument output and visible parameters; third-party randomization is recorded rather than hidden |
| Truncated releases | Long-release instruments and reverb tails render to the declared tail boundary without arbitrary cutoff |
| Plugin failure | A failed scan or crashed plugin worker leaves the editor/project usable and produces a recoverable error |
| Live/offline mismatch | Compare event/transport traces and representative renders in both modes; validate plugin-specific differences |
| GPU contention | Playback and project editing remain responsive while one model loads/generates; OOM and cancellation do not corrupt assets |
| Stale AI result | Edit a selected region during generation and verify the result cannot overwrite the newer revision |
| False transcription confidence | A real representative recording is auditioned and corrected; a nonempty MIDI file alone does not pass musical validation |
| Broken portability | Open a packaged project on a clean supported machine; missing dependencies are identified and frozen takes remain playable |

Measure audio latency and underruns on Dragon's actual interface and driver. Do not declare a fixed “sub-10ms” target achieved from buffer size alone. Bit-identical rendering is a useful requirement for deterministic built-in test instruments; it is not a universal property of third-party samplers, random modulation or hosted generation.

## 12. Licensing and distribution decisions

These are concrete dependency choices to resolve in Phase 0, not a reason to postpone writing the tool.

| Dependency | Verified boundary relevant to the plan |
|---|---|
| Steinberg VST3 SDK | Current MIT-licensed SDK supports commercial host development; third-party host/library licences remain separate |
| JUCE | AGPLv3 or JUCE commercial licence; choose a compatible distribution route |
| DawDreamer / Pedalboard | GPL-3.0 projects; process isolation does not itself settle distribution obligations |
| FluidSynth / sfizz | Engine licences and sample-bank/instrument-content licences are separate |
| AI model adapters | Code, weights, outputs and service permissions can have different terms; retain per-provider metadata |

Sources: [Steinberg licence FAQ](https://steinbergmedia.github.io/vst3_dev_portal/pages/FAQ/Licensing.html), [JUCE licensing](https://juce.com/get-juce/), [DawDreamer](https://github.com/DBraun/DawDreamer), [Pedalboard](https://github.com/spotify/pedalboard).

For the architecture, isolate plugins and models for reliability and resource management. Do not treat that engineering boundary as a licence workaround. Keep the renderer interface replaceable so an approved native host or direct SDK implementation can take over without rewriting projects or the UI.

## 13. Concrete FlowProviders extension

### 13.1 What exists and what must be added

The current repository was inspected directly, including `README.md`, `pyproject.toml`, `contracts.py`, `adapters.py` and `pricing.py`. It declares version 0.1.0 and Python 3.12+. Its public `ModelProvider` supports configuration, discovery, exact-model pricing, bounded text streaming and stopping local transport. `ProviderSelection` deliberately rejects recognized non-text model families. `ModelPrice` represents micro-USD per million text tokens. Those are useful existing contracts, but they do not yet implement the media lifecycle specified here.

Sources: [repository README](https://github.com/kieransimkin/FlowProviders/blob/main/README.md), [contracts](https://github.com/kieransimkin/FlowProviders/blob/main/src/flowproviders/contracts.py), [adapter protocol](https://github.com/kieransimkin/FlowProviders/blob/main/src/flowproviders/adapters.py), [pricing](https://github.com/kieransimkin/FlowProviders/blob/main/src/flowproviders/pricing.py), [package metadata](https://github.com/kieransimkin/FlowProviders/blob/main/pyproject.toml). These are inspected source capabilities, not a claim about the version installed on Dragon.

Add a sibling media interface while retaining the existing text interface and its validation. Do not remove the non-text guard to push music through a text stream. The following names and module locations are proposed additions, not existing FlowProviders APIs:

| Proposed contract | Required behavior |
|---|---|
| `MediaSelection` | Provider, exact model, operation, protocol/API version and account binding; independently validated for media |
| `MediaCapability` | Accepted source roles, score dialects, languages, duration/format limits, edit modes, native outputs, exposed stages and verified account access |
| `MediaRequest` | Immutable input assets/ranges, prompt/lyrics, typed conditioning, execution bounds, output requirements and canonical fingerprint |
| `MediaProvider` | `describe`, `prepare`, `upload`, `submit`, `get_status`, optional `watch`, `fetch_artifact`; remote cancellation only when supported |
| `RemoteJobHandle` | Opaque provider job/session identifiers, operation fingerprint, submission state and recovery information |
| `MediaEvent` | Accepted, queued, running, preview available, artifact available, completed, failed, or cancellation result; retain unknown progress as unknown |
| `MediaArtifact` | Normalized local artifact reference, hash, MIME type, actual media properties, origin, expiry/dependency information and optional provider metadata |
| `MediaPrice` / `MediaUsage` | Explicit units such as request, generated second, input second, character, credit or training minute; estimated/reserved/reported usage remain distinct |
| `MediaSession` | Persistent edit-chain or stored-reference handle, expiration and available operations, without implying that the remote state is permanent |

Reuse the existing configuration and secret-reference mechanisms, canonical serialization, sanitized errors, dispatch hooks and fixed destination policy. Preserve the authorization semantics through a new typed media authorization context/callback: the existing callback accepts a text `ProviderRequest` and must not silently receive a different object. Extend account credentials for an account-connected MCP provider rather than forcing every provider into an API-key field. The host's existing policy decides whether a configured request is authorized; routine permitted jobs should not acquire a new confirmation dialog merely because they are media jobs.

Hosted symbolic composition uses FlowProviders' existing text route where supported. The host validates the resulting project patch. Hosted music, speech, analysis and training use the media route. No vendor package is imported by the editor or project core. A remote machine running an open model is also an external service and uses FlowProviders.

### 13.2 Job persistence, accounting and result transfer

The application owns the durable project/job ledger. FlowProviders owns provider protocol behavior and remote communication. Persist the request fingerprint and operation ID before dispatch, then persist the returned remote handle immediately. Resume a known job after a timeout or restart; do not automatically submit a second paid generation. If submission may have succeeded but no handle is available, use documented idempotency or reconciliation. Otherwise retain an explicit unknown-submission state. Track remote execution, artifact transfer and local project commit separately: a remotely completed song can still have a pending or failed download. Retrying that transfer must neither regenerate nor create duplicate takes.

Keep `stop()` meaning local transport cancellation for existing consumers. A separate remote-cancellation capability reports whether the server acknowledged cancellation and whether usage is known. Closing a progress window must not imply that a remotely running job stopped billing.

FlowProviders must also own uploads, polling, previews and result downloads. Signed artifact URLs need a bounded transfer policy: accept only a result tied to the authorized provider operation, validate destination and transfer limits, avoid forwarding API credentials to storage hosts, and retain integrity/expiry metadata. This is a dedicated extension of the current fixed-origin behavior, not generic URL fetching from a prompt. The application receives an artifact handle or verified local file, not a URL it must fetch itself.

Add non-token billing without changing the semantics of `ModelPrice`. Keep unknown rates unknown, distinguish account credits from money, and preserve exact-model/version rate-card provenance. A UI cost estimate should show its unit and uncertainty. Local jobs record elapsed time and resources without inventing a monetary price.

Hosted model repositories and runtime reference downloads also use the FlowProviders transfer boundary. Installation resolves and verifies the required local assets before inference; inference workers then run with network downloads disabled. Local sample/plugin file access remains local.

### 13.3 Compatibility and acceptance

Deliver this as a released FlowProviders dependency, consumed by the new application and by Stemlab's hosted adapters. Preserve Potbot's existing request fingerprints, events, exception classes, text-model rejection behavior and `stop()` semantics. Add bounded media protocols instead of changing arbitrary compatible text endpoints into music routes.

The acceptance suite must establish: existing text examples still work; a mocked asynchronous media job resumes without resubmission; a lost result download retries without regenerating; expired references are identified; cancellation reports the actual server outcome; credentials do not enter project manifests; media units never reach a token-price calculator; and the desktop/analysis packages cannot invoke an external vendor through an unregistered side path. One real supported provider smoke test then verifies the complete submit-to-local-artifact route.

## 14. Stemlab as the music-analysis service

### 14.1 Reuse the current capabilities

The inspected Stemlab README already covers separation, spectrograms, beat/tempo evidence, harmony, structure, sonic measurements, lyric evidence and audio-to-MIDI. Its evidence registry includes continuous-pitch, chord, structure, alignment and drum-analysis routes; its MIDI registry selects appropriate source material for different transcribers. Reuse those capabilities and their evidence conventions rather than implementing them inside model adapters or the new UI.

Sources: [Stemlab README](https://github.com/kieransimkin/stemlab/blob/main/README.md), [MIDI contracts](https://github.com/kieransimkin/stemlab/blob/main/docs/midi.md), [evidence model registry](https://github.com/kieransimkin/stemlab/blob/main/docs/evidence-models.md), [beat evidence](https://github.com/kieransimkin/stemlab/blob/main/docs/beat-evidence.md), [lyric fusion](https://github.com/kieransimkin/stemlab/blob/main/docs/lyric-fusion.md).

Start with a supervised Stemlab worker using its supported Python/CLI interface and an explicitly pinned release. Keep its optional model environment separate: the present README recommends Python 3.11 for broad model compatibility, whereas FlowProviders requires 3.12+. Do not force the entire application and all audio models into one interpreter. If a hosted analysis backend needs FlowProviders, use a compatible environment or a small local FlowProviders bridge.

### 14.2 Proposed analysis contract

The application submits an `AnalysisRequest` containing source asset hash, native sample rate, selected source range, desired analysis types, selected backend identities, resource limits and optional canonical lyrics or reviewed timing. Stemlab returns an `AnalysisBundle` with independent native reports, derived assets, source-clock mappings, model/checkpoint versions, warnings and completion status. These envelope names are proposed; adapt them to the actual released interface during implementation.

| Required analysis | Stemlab responsibility | Application use |
|---|---|---|
| Source separation | Execute selected separator and retain all actual emitted stems | Audition, remix, transcription source selection and optional reference conditioning |
| Beat/tempo/downbeat evidence | Preserve competing tempo families, observed events, offset and uncertainty | Propose a project grid; apply only as a visible project edit |
| Chords/key/tuning | Retain native estimates and source spans | Chord lane, constrained composition and supported model controls |
| Notes/drums/pedals | Existing MIDI/evidence backend registry, raw MIDI and note/controller reports | Editable estimated performance followed by VST/SoundFont rendering |
| F0/voiced state | Existing pitch evidence or a new canonical backend where needed | SongEcho/MPEcho controls, singing comparison and melody inspection |
| Lyrics/phonemes | Known-text alignment, independent evidence, corrections and pronunciation mappings | Karaoke, singing timing, lyric replacement and pronunciation evaluation |
| Structure/semantics | Section proposals, sonic/style descriptors and supported embeddings | Arrangement suggestions, reference search and generated-take comparison |
| Loudness/timbre/stereo/quality | Sonic evidence and added evaluation metrics where necessary | Mix checks, benchmark reports and optional export targets |

Only request analyses needed for the operation. A chord-guided generation should reuse saved chord evidence, not rerun every separator and transcriber. Cache by source bytes, selected range, preprocessing, backend/checkpoint and relevant configuration. A change in the project mixer does not invalidate analysis of an unchanged source asset; a new processed render has a new identity.

### 14.3 Preserve evidence and timing

Stemlab reports remain bound to their actual source clock. Map them into project time through an explicit offset/warp map; do not rewrite the native observations. Imported transcription MIDI can use a default serialization tempo that is unrelated to measured song tempo. Keep that distinction when placing estimated notes.

Observed, inferred and artist-corrected values remain separate. Missing lyric words are not filled by interpolation merely to make a complete-looking lane. Half/double-time beat alternatives do not become a canonical grid by majority vote. The UI can offer an editable proposal, show disagreements and save a reviewed revision. Native MIDI and original analysis reports remain available.

Quality-control measurements and model judgments are evidence rather than an automatic claim of musical success. A clean file or high text/audio embedding score cannot establish good phrasing, exact lyrics or convincing bass. Listening and manual comparison remain part of the acceptance workflow.

### 14.4 Apply this boundary to model-specific workflows

MuLaCover's reusable audio-to-melody/chord/drum extraction belongs in Stemlab; the generation adapter normally consumes the reviewed MIDI bundle. If its specific upstream extraction is necessary, add it as a Stemlab backend. SongEcho receives Stemlab F0/voicing. MPEcho receives Stemlab phoneme alignment. JASCO receives Stemlab chord/melody estimates and separated drum audio when source analysis is needed. Flash cover transcription and YuE2 audio-to-score likewise run as Stemlab analysis operations.

Codec encoding, a synthesis model's text-to-phoneme frontend and its checkpoint-specific reference embeddings remain native generation preprocessing. They are not substitutes for the reusable musical evidence service. If an intermediate becomes a user-facing analytical feature, expose it through Stemlab with the same provenance requirements.

The ownership chain for any hosted analyzer is **application → Stemlab → FlowProviders → hosted service**. The application owns presentation and musical edits; Stemlab owns the analysis implementation; FlowProviders owns external communication.

## 15. Shared generation stages and cache contracts

### 15.1 Expose real stages without inventing a universal codec

Every backend declares an optional stage graph. Some expose planning, code generation, acoustic rendering and decoding; others only expose a whole generation operation. Use a common envelope with model-specific payloads:

| Artifact | Required contents | User-visible benefit |
|---|---|---|
| `ScorePlan` | Original native score, supported parsed notes/chords/sections, project-ID mapping and conversion losses | Inspect or edit a plan before synthesis |
| `ConditioningBundle` | Lyrics/style serialization, source selections, masks, pitch/phoneme schedules and preprocessing identity | Reuse preparation and inspect the actual controls sent |
| `TokenSequence` | Tokenizer revision, namespace, codebook layout, rate, lengths and exact IDs | Repeat a compatible acoustic stage without recomposing |
| `RendererConditionState` | Required continuous hidden features and other acoustic conditioning | Correctly cache pipelines such as MiniMax that need more than token IDs |
| `AcousticLatents` | Native tensor, layout, codec/decoder identity, rate, normalization, padding and time origin | Decode without rerunning the expensive generator |
| `DecodedAudio` | Native PCM, sample count/rate/layout, alignment and provenance | Audition, arrange, freeze and export |
| `StageReceipt` | Input hashes, component revisions, adapter strengths, settings, seeds and execution profile | Reproduce or invalidate the right work |

Store tensors as immutable files with versioned manifests. Do not put credentials in receipts. Final audio and portable musical data remain usable even when a model is uninstalled. Intermediate storage is an optional cache with quota/eviction controls; protect artifacts explicitly retained for a project experiment.

Two 25 Hz representations are not interchangeable. The same applies to similarly sized latent tensors or codebooks. Require a declared generator/renderer/decoder compatibility fingerprint. This follows directly from the different ACE-Step, Flash, YuE2, MiniMax, HeartCodec and SAME architectures described in the research companion.

### 15.2 Invalidation and resumption

Changing lyrics or an ABC plan normally invalidates semantic generation and everything downstream. Changing only a compatible acoustic sampling profile may reuse the plan and semantic stage. Changing a decoder may reuse latents only if the decoder explicitly accepts that representation. Changing a reference crop invalidates its conditioning and dependent stages. Training the text conditioner invalidates cached text embeddings; frozen codec latents can remain valid.

Resuming from a completed stage is the first supported recovery mode. Exact mid-autoregression resume additionally needs sufficient context, cache/RNG/model state and a defined continuation algorithm. A saved token prefix alone is not a promise of exact continuation. Chunked synthesis receipts retain context, overlaps and sample offsets, so resumed jobs do not repeat or omit audio.

### 15.3 Three control guarantees

**Exact symbolic edit:** the project command changes selected notes/controllers and leaves other project events unchanged.

**Neural musical guidance:** a score, reference, chord or phoneme sequence conditions a new performance. Measure adherence; do not describe it as MIDI-equivalent execution.

**Exact preserved audio:** the compositor copies original canonical PCM outside the declared replacement and crossfade region. This guarantee is evaluated before subsequent resampling or mix/master processing, which may change the waveform. A model's inpainting mask by itself is insufficient because encoding/decoding can alter context.

Each capability and resulting take states which guarantee applies. The same principle governs stems: explicitly distinguish recorded tracks, separately generated parts, instrument renders and separated estimates from a finished mix.

## 16. Discovery-to-implementation specifications: local music models

The identifiers below are backlog/traceability labels. Each entry specifies the reusable contribution, concrete work and completion criterion. A catalogue entry is enabled only after its workflow, resource profile and applicable terms have been verified.

### D01 — ACE-Step 1.5: first local song backend

**Discovery:** the released standard model separates a metadata/semantic planner, acoustic flow generation and waveform decoding. Reference audio can supply native conditioning without requiring the normal planner route. Reuse the official implementation; start with the standard 2B model and supported low-memory planner configuration. [Paper](https://arxiv.org/html/2602.00744v3), [repository](https://github.com/ACE-Music/ACE-Step-1.5), [workflow guide](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/Tutorial.md).

**Implement:** whole-song generation, instrumental generation, supported reference variation and repaint as separate capability profiles. Compile project lyrics, style, BPM/key/meter hints, selected reference range and mask into native conditioning. Save the planner metadata, exposed codes, acoustic latents and decoder revision. After the initial complete pipeline works, add stage hooks for rerendering a retained plan and decoding saved latents; validate each hook against the unmodified upstream path.

**Acceptance:** a 30-second then a representative full-song job completes on Dragon's measured low-memory profile; decoding works after the planner unloads; reference mode does not unnecessarily invoke planning; repaint uses the protected-PCM compositor; cancellation/OOM preserves the project. Stemlab measures lyric, tempo and pitch adherence. These controls are not hard note-level guarantees.

**Placement:** Phase 4 baseline. LoRA inference follows. Training is separate: the official training tutorial specifies a 16GB minimum, so do not promise ordinary 8GB Dragon LoRA training. [Training guide](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/LoRA_Training_Tutorial.md).

### D02 — ACE Music V1 Flash: editable planning and staged rendering

**Discovery:** optional ABC planning, semantic token generation, a flow renderer and spectral/iSTFT decoding are exposed as distinct parts of the released design. Its low-memory route is particularly interesting for Dragon, but published measurements are not a Dragon benchmark. [Architecture](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md), [cover workflow](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/COVER.md).

**Implement:** a native ABC preview plus a project-score projection, code generation, acoustic-window rendering and decoding. Preserve window offsets, overlap and context in the receipt. For a cover, request score extraction from Stemlab, then convert the reviewed score into Flash's supported dialect. Keep the original richer project score even when the provider uses a reduced representation.

**Acceptance:** changing the score invalidates codes and audio; replaying the decoder does not rerun planning; resumed windows neither duplicate nor drop events; unsupported notation produces a conversion report; no native-stem capability is fabricated.

**Placement:** optional after the intended distribution is compatible with the weight terms. Its primary music-generation-service restriction matters to this tool independently of the general revenue threshold. [Model licence](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE).

### D03 — YuE2: inspectable score-to-song pipeline

**Discovery:** readable ABC, semantic generation and acoustic synthesis are available, but the AR and acoustic branches share a mixture-of-transformers model. Its vocal/instrumental melody voices and chords are a compact song plan, not a separate score for every DAW track. [Generation API](https://github.com/multimodal-art-projection/YuE/blob/main/docs/generation.md), [paper](https://arxiv.org/html/2609.33757v1).

**Implement:** map selected project tracks into supported voices/chords, show omissions and merges, then expose plan → semantic generation → synthesis → decode operations where the released API supports them. Save ABC, semantic codes and native acoustic latents. Offer separate actions to change the plan, regenerate the performance or decode an existing result. Any audio-to-score analysis goes through Stemlab.

**Acceptance:** a score edit has traceable downstream effects; the source project survives reduction into two voices; Stemlab compares melody/chord adherence; cached latents reject a mismatched decoder. Profile the shared-model memory behavior instead of assuming each stage is an independent small model.

**Placement:** experimental adapter. The ordinary baseline is larger than Dragon's VRAM; the published 8GB path is limited validation. Apply the released individual-creator/company licensing distinction. [Hardware and release documentation](https://github.com/multimodal-art-projection/YuE), [licence](https://github.com/multimodal-art-projection/YuE/blob/main/MODEL_LICENSE).

### D04 — MiniMax Music 3: preserve complete acoustic conditioning

**Discovery:** a global LM predicts the leading RVQ stream, a local LM predicts residual streams, and fused hidden features condition flow rendering. Integer tokens alone are not a complete renderer cache. The native codec output and the reference server's resampled export also differ. [Model card](https://huggingface.co/MiniMaxAI/MiniMax-Music3), [Diffusers pipeline](https://huggingface.co/docs/diffusers/v0.43.0/api/pipelines/minimax_music3).

**Implement:** first wrap the complete released pipeline. Then add a MiniMax-specific `RendererConditionState` containing all required continuous features as well as codes. Cache acoustic output separately from VAE decoding. Retain native 44.1kHz stereo as source audio; project-rate or server-rate conversion is a derived artifact.

**Acceptance:** the staged wrapper agrees with the reference path within the pinned execution tolerance; cached state is sufficient for a new renderer run; sample-rate provenance is correct; layer-streaming measurements include system RAM, load time and decode peaks as well as VRAM. Any remote deployment is a FlowProviders provider.

**Placement:** optional after profiling and licence review. A published low-memory path does not establish useful speed on Dragon. [Licence](https://huggingface.co/MiniMaxAI/MiniMax-Music3/blob/main/LICENSE).

### D05 — HeartMuLa: alternative song LM with a separate codec

**Discovery:** the released 3B model uses matching HeartCodec components and supports lazy loading. Do not confuse the released model with internal 7B results or web-only product features. [Official repository](https://github.com/HeartMuLa/heartlib).

**Implement:** lyrics/style-tag serialization, complete generation and a verified token-cache hook before codec decoding. Unload the LM before decoding where supported. Give the codec its own reconstruction diagnostic, evaluated through Stemlab. Reuse Stemlab's HeartTranscriptor integration for analysis rather than adding a transcriber to the generator.

**Acceptance:** section markers survive serialization; cached tokens replay successfully; the supported codec precision is used; actual peak VRAM is recorded. A codec encoder's availability must not automatically enable reference prompting in a song LM that does not document it.

**Placement:** optional permissive alternative after the initial local adapter is reliable and Dragon fit is measured.

### D06 — DiffRhythm2: phoneme preparation and block-flow generation

**Discovery:** the released inference path uses English/Chinese phoneme processing, section markers, MuQ-MuLan style conditioning, block-cached flow generation and BigVGAN. The example defaults to artificial stereo widening of a mono result. [Repository](https://github.com/ASLP-lab/DiffRhythm2), [inference implementation](https://github.com/ASLP-lab/DiffRhythm2/blob/main/inference.py).

**Implement:** cache native lyric tokens and the exact style-reference crop; expose block generation and decoding where accessible. Save native mono output. Offer widening as a normal explicit effect. Use Stemlab for any musical analysis of the reference or generated result. Only expose released operations; repository TODOs do not become extension or instrumental-generation features.

**Acceptance:** repeated conditioning uses the same recorded crop; unsupported languages are reported; blocks join coherently; mono remains correctly labelled; native token preparation is not misrepresented as word-level alignment.

**Placement:** optional alternative after memory/quality profiling.

### D07 — LeVo2: investigate vocal/accompaniment factorization

**Discovery:** the model uses mixed semantic planning, vocal/accompaniment representations and a joint renderer. Its preference-training stages are already reflected in released weights. [Paper](https://arxiv.org/html/2606.30642v1), [repository and terms](https://github.com/levo-demo/LeVo).

**Implement:** wrap only released modes; retain exposed mixed and track-specific representations separately. Identify actual emitted waveforms before enabling stem export. The presence of two internal streams does not prove the API returns aligned independently usable stems.

**Acceptance:** verify offsets, durations and output roles for each real mode; use Stemlab for comparisons and leakage measurements where relevant. Ordinary inference must not load a DPO training pipeline.

**Placement:** restricted research catalogue, with suitable hardware; not the production default or a presumed 8GB model.

### D08 — MuLaCover: corrected lead sheets for neural covers

**Discovery:** the released workflow accepts either audio or MIDI and can export melody/chord/drum symbolic material. MIDI-only operation avoids loading its transcription stack; the pipeline writes the output WAV rather than returning audio. [Generation guide](https://github.com/HeartMuLa/MuLaCover/blob/main/examples/cover_song_generation.md).

**Implement:** Stemlab produces a melody/chord/optional-drum bundle, the user corrects it, and a converter supplies the documented MIDI input path. Add the model's specific extraction frontend to Stemlab only if existing compatible analysis is insufficient. Preserve estimated, corrected and compiled MIDI separately. Validate the written output file before committing a new take.

**Acceptance:** a corrected bundle can generate again without transcription; only one input mode is used; excluded source parts are reported; the original recording and score remain intact.

**Placement:** research/personal branch under the actual licence. Both weights and outputs have noncommercial restrictions without separate permission. [Licensing](https://github.com/HeartMuLa/MuLaCover/blob/main/LICENSING.md).

### D09 — MusicGen: melody-conditioned instrumental baseline

**Discovery:** AudioCraft provides text, continuation and melody-conditioned variants using codec tokens. Those tokens are not an editable score. [Model card](https://github.com/facebookresearch/audiocraft/blob/main/model_cards/MUSICGEN_MODEL_CARD.md), [paper](https://arxiv.org/abs/2306.05284).

**Implement:** distinct operations for supported text generation, continuation and melody conditioning; cache native EnCodec tokens with the matching decoder. A piano-roll melody can be rendered through a guide instrument and supplied to the supported conditioning route. Keep the guide MIDI authoritative. Any extracted/corrected pitch/chroma or output analysis is a Stemlab operation.

**Acceptance:** continuation placement and source offsets are correct; measure melodic adherence without promising exact octave/note preservation. Use the model as an instrumental/control baseline, not the primary realistic-vocal generator.

**Placement:** noncommercial-weight research catalogue; reuse AudioCraft environment management across compatible models.

### D10 — MAGNeT: parallel masked-token generation

**Discovery:** masked-token refinement provides a different generation strategy from next-token autoregression. [AudioCraft](https://github.com/facebookresearch/audiocraft).

**Implement:** a separate short-audio capability with its native iteration schedule. Share compatible codec utilities with AudioCraft but retain model identities. Cache completed token sequences first. Intermediate resume requires the mask schedule, iteration state and RNG, not only partially filled tokens.

**Acceptance:** compare latency and musical quality against MusicGen using matched durations and candidate budgets; cancellation never publishes incomplete tokens as finished sound. Parallel refinement is not itself a live-streaming guarantee.

**Placement:** research baseline under the weight terms.

### D11 — JASCO: time-varying control lanes

**Discovery:** released variants use timed chords and supported drum/melody controls for ten-second outputs. [Official documentation](https://github.com/facebookresearch/audiocraft/blob/main/docs/JASCO.md).

**Implement:** convert selected project beats through the entire tempo map to seconds; map chord vocabulary; supply reviewed melody controls and, where needed, Stemlab-separated drum audio. Save the compiled control timeline for inspection. Checkpoint-native conditioning encoders stay with the model.

**Acceptance:** tempo changes yield correct timestamps; unsupported chord labels are reported; no arbitrary-length song capability is inferred from a ten-second model. Stemlab measures control adherence and unintended changes.

**Placement:** specialist research experiment and concrete test of the general control-lane design.

### D12 — Muse: section-specific style and reproducible experiments

**Discovery:** the ACL Findings Muse release explores global and segment-level style conditioning and reproducible training. This is distinct from December's MuseCodec/MuseGen paper. [Paper and release links](https://aclanthology.org/2026.findings-acl.1129/).

**Implement:** global style plus section/lyric-segment overrides, compiled into the model's actual native format. Retain the native segment description and codec identity. A segment label is not automatically an exact time boundary.

**Acceptance:** compare fixed requests with and without an override, using Stemlab evidence and listening to determine whether the intended section changed. Preserve the previous take.

**Placement:** research catalogue and later training sandbox, after checking the selected checkpoint/data terms. Adapting the recipe to Kieran's recordings is a separate training project.

### D13 — SongEcho: editable melodic contour

**Discovery:** pitch/voicing conditioning is implemented on the ACE-Step 1.0 lineage. It is not a compatible adapter for ACE-Step 1.5 or Flash. [Paper](https://arxiv.org/abs/2602.19976).

**Implement:** request F0 and voiced/unvoiced evidence from Stemlab or compile an authored monophonic MIDI part into a contour. Add a pitch/voicing editor. Resample the reviewed contour to the model's expected grid, then synthesize an alternate take. Cache source separation and pitch extraction independently of synthesis.

**Acceptance:** measure pitch following and inspect articulation; changing the contour invalidates only dependent synthesis; incompatible backbone/adapter pairs are rejected.

**Placement:** specialist experiment. Porting the control method to a different backbone requires new adapter training and validation.

### D14 — MPEcho: explicit phoneme duration alongside pitch

**Discovery:** a phoneme encoder and length regulator extend the melody-conditioned lineage. Available evaluation and checkpoint coverage are language-specific, and the checkpoint's abbreviated licence metadata needs resolution. [Paper](https://arxiv.org/abs/2607.26698), [repository](https://github.com/YatingMusic/MPEcho).

**Implement:** a phoneme/duration lane next to the pitch contour. Any Phonsa or other audio aligner belongs in Stemlab. Preserve canonical lyrics, frontend-generated phonemes, observed timings and artist corrections separately. The generator consumes the reviewed schedule.

**Acceptance:** measure pronunciation and alignment within the checkpoint's demonstrated language scope. Do not transfer Mandarin performance numbers to English rap by changing the text frontend alone. Confirm exact backbone/checkpoint compatibility.

**Placement:** research-only until the licence and language scope are resolved. English adaptation requires suitable aligned recordings and new training/evaluation.

## 17. Discovery-to-implementation specifications: sound, speech and singing

### D15 — Stable Audio 3: instrumental/SFX generation and local edits

**Discovery:** Small Music, Small SFX and Medium are distinct released choices using latent flow generation and SAME decoding. Post-trained eight-step profiles ignore CFG/negative-prompt controls; base checkpoints need a different sampling profile. [Repository](https://github.com/Stability-AI/stable-audio-3), [model overview](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/guides/model-overview.md), [inference guide](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/inference.md).

**Implement four operations:** text generation; audio variation using native initialization/noise controls; masked replacement; and continuation by generating an appended region. Resolve duration, checkpoint and active controls before dispatch. Build edit masks from source time, include context, generate an alternate take, and assemble only the replacement/crossfade span into canonical source PCM.

**Cache:** frozen text conditioning where valid, SAME source latents, generated latents and decoded native audio. Keep native format and project-rate conversion separate. Small Music/SFX are the first Dragon profiles; Medium gets its own measured admission test. Published H200 memory numbers are not a local qualification.

**Acceptance:** sampling and decoding both fit; inactive controls are absent; multiple edit regions do not shift subsequent material; continuation preserves original placement; Stemlab evaluates seam/transient/stereo behavior and requested content. Do not offer intelligible full-song singing as a claimed SA3 capability.

**Training:** wrap the released paired audio/caption → SAME latent pre-encoding → `train_lora.py` workflow, with base/codec compatibility, trainable-module identity and held-out Stemlab/listening evaluation. Cache text conditioning only when its conditioning path is frozen. Start with measured Small-model admission; qualify Medium separately. Section 22 specifies dataset, resume and remote FlowProviders handling. [LoRA guide](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/lora.md).

### D16 — SAME and other codecs: reusable encode/decode boundaries

**Discovery:** audio representations differ materially. SAME is deterministic and continuous; EnCodec/DAC-style quantizers produce discrete code streams; other pipelines use waveform VAEs, mel features plus a vocoder, or spectral predictions plus iSTFT. [SAME paper](https://arxiv.org/abs/2605.18613), [SA3 autoencoder workflow](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/autoencoder.md), [MMAudio paper](https://arxiv.org/html/2412.15322v2).

**Implement:** a component registry and optional encode/decode service with precise frame rate, padding, valid sample count, tensor layout, codebook structure, normalization and paired decoder. Spectral representations additionally retain FFT/window/hop/centering and complex/phase conventions. SAME's `chunk_size` and `overlap` use latent frames; dataset pre-encoding `sample_size` uses waveform samples. Record each parameter's units explicitly. Compute valid lengths from the implementation, not a contradictory prose example.

**Acceptance:** correct roundtrip duration/layout; incompatible codec rejection; chunked/unchunked seam comparison; Stemlab reconstruction evaluation on impacts, sustained bass, quiet decays and stereo ambience. Reconstruction quality and generation quality are separate reports.

**Placement:** infrastructure, using released compatible components. Training a replacement codec requires adapting the generator that consumes it; a decoder swap is not automatically an audio-quality upgrade.

### D17 — Qwen3-TTS: spoken material and speaker adaptation

**Discovery:** the release has separate Base cloning, CustomVoice and VoiceDesign capabilities. Instruction control differs between 0.6B and 1.7B variants. The released 12Hz-tokenizer route uses a causal codec decoder; it must not be confused with the technical report's alternative 25Hz architecture. [Repository](https://github.com/QwenLM/Qwen3-TTS), [paper](https://arxiv.org/html/2601.15621v1).

**Implement:** checkpoint-specific speech requests with text, language and either speaker ID, description or reference recording/transcript. Preserve reference role and generated audio placement. Add streamed preview only after complete-file output is reliable. Use Stemlab when word/phoneme alignment or musical/spoken timing analysis is needed; token frame times alone are not word timestamps.

**Training:** wrap the released single-speaker JSONL → audio-code preparation → SFT workflow. Record held-out utterances and reference-speaker setup. Do not label this LoRA or documented multispeaker training. [Fine-tuning guide](https://github.com/QwenLM/Qwen3-TTS/blob/main/finetuning/README.md).

**Acceptance:** pronunciation, text retention, speaker consistency and sentence joins; separately measured 0.6B/1.7B resources; resumed training reloads the intended speaker behavior. Hosted alternatives use FlowProviders.

### D18 — DiffSinger/OpenUtau: score-controlled vocal rendering

**Discovery:** a singing renderer takes notes, lyrics/phonemes and performance controls, unlike a general speech model or mixed-song generator. The OpenVPI implementation, voicebank and matched vocoder have separate compatibility/licensing requirements. [DiffSinger](https://github.com/openvpi/DiffSinger), [OpenUtau](https://github.com/stakira/OpenUtau).

**Implement:** lyric assignment in the piano roll, phoneme dictionary/overrides, phrase segmentation, pitch/vibrato/expression lanes and a voicebank browser. Compile notes, ties/slurs, tempo and phoneme timing into the engine's native request. Render a dry vocal stem with consonant pre-roll and phrase tails. Reuse completed phrase renders after unrelated edits. Where a supported headless API is absent, implement a verified adapter or explicit project interchange rather than assume unattended GUI automation.

**Acceptance:** correct lyric/phoneme sequence and note order; sustained pitch and intentional vibrato; preserved consonant lead-ins; phrase edits invalidate only necessary context; missing voicebanks retain playable frozen vocals. Stemlab supplies alignment/measurement, while synthesis frontends generate the required phonemes.

**Training:** a separate aligned-singing/voicebank programme, not Qwen speech SFT. Existing commercial singing tools can be supported through documented local plugin/project interfaces; externally hosted singing always uses FlowProviders.

### D19 — MMAudio: offline video-conditioned effects

**Discovery:** semantic visual features and timing features condition flow generation, followed by latent/mel decoding and a vocoder. Its normal training/default duration is short, and the official memory/platform observations are not a Windows guarantee. [Repository](https://github.com/hkchengrex/MMAudio), [paper](https://arxiv.org/html/2412.15322v2).

**Implement:** preserve source video presentation timestamps, trim/crop and clock map; create model-specific CLIP and Synchformer frame streams; cache each by source hash, range, preprocessing and encoder revision. Start with supported short offline clips. Place output using explicit sample offsets and actual channel metadata. Musical/audio event analysis belongs in Stemlab.

**Acceptance:** synchronized impacts and repeated events, prompt relevance, omissions and clip-boundary behavior; Native Windows/WSL installation tested independently. An output file beginning at time zero does not mean its first audible event occurs at zero.

**Placement:** optional video-audio research adapter under the released weight terms; new training is not required for initial integration.

### D20 — Woosh, AudioX-Turbo and TangoFlux: specialist alternatives

| Model | Reusable discovery and concrete implementation | Acceptance and limit |
|---|---|---|
| Woosh | Register the released AE, text/audio conditioning and full/distilled text/video flow variants as distinct profiles. Keep native configuration and matching decoder. Optional semantic sound-library search belongs in Stemlab. | Compare impacts, repeated events and ambience at matched duration. Public-data releases are not all private-data paper results; retain NC weight status. |
| AudioX-Turbo | Wrap the released four-step student, VAE and required modality encoders. Keep older dependency requirements in its worker environment. Expose text, video and audio conditioning only where verified. | Test modalities independently; do not load teacher/discriminator for ordinary inference or call reference conditioning exact inpainting. |
| TangoFlux | Wrap prompt/duration conditioning, the native flow sampler and decoder, with validated 25/50-step profiles. Store actual 1–30-second output requests and native format. | Stemlab plus listening compares prompt adherence, artifacts and diversity. Current research/noncommercial terms prevent blanket commercial-default status. |

Sources: [Woosh](https://github.com/SonyResearch/Woosh), [AudioX-Turbo](https://github.com/NoizAI/AudioX-Turbo), [TangoFlux](https://github.com/declare-lab/TangoFlux). Pin the actual upstream release referenced by the model catalogue.

### D21 — LiveAudio and LiveFoley: bounded streaming experiments

**Discovery:** causal/blockwise models can produce sound incrementally, but published accelerator performance and released duration limits constrain product claims. LiveAudio publishes 100ms, four-step blocks and a ten-second text-only CLI limit; LiveFoley's released implementation caps output at 9.92 seconds and its checkpoint alone is about 5GiB. [LiveAudio paper](https://arxiv.org/abs/2611.30714), [released implementation](https://github.com/streamaudio/LiveAudio), [LiveFoley paper](https://arxiv.org/abs/2611.05988), [release limits](https://github.com/dalision/livefoley/blob/main/docs/MODEL.md).

**Implement:** file-fed streaming first, with timestamped frames, exact output sample offsets, causal state, bounded queues and an explicit end signal. Save a playout-delay estimate and per-block timing distribution. Run on an otherwise idle GPU; never call a model from the native audio callback. Enforce each checkpoint's cap. Midstream prompt changes are exposed only where supported, with their event times recorded.

**Acceptance:** sustained delivery, first-audio latency, queue underruns, bounded memory and causal-prefix consistency. Stemlab compares audible event timing to annotated cues. If Dragon fails real-time delivery, retain an offline capability; no silent quantization or invented infinite continuation.

**Placement:** experiments after offline video sound works. These downloadable NC models are not a reason to delay the core production tool.

## 18. Discovery-to-implementation specifications: hosted platforms

**Every adapter in this section is implemented in FlowProviders.** The application sends a typed request and receives normalized progress/results. Provider SDKs, MCP clients, account credentials, uploads, polling, cancellation and artifact retrieval remain inside that boundary. Analysis operations offered by these vendors are selected and interpreted by Stemlab, with FlowProviders executing the remote protocol.

### D22 — Suno: account-connected creation and transformation

**Verified surface:** Suno's official MCP uses an authorized account, its credits and its library. Advertised operations include creation, uploads, covers, mashups and extension. The current product release is v6.1/v6.1-wild, but product names do not prove a particular MCP argument exists. [Official MCP](https://suno.com/mcp), [current product site](https://suno.com/).

**Implement in FlowProviders:** account/session connection, live tool-schema discovery, bounded invocation, job/library-item persistence and entitled artifact import. Bind only actual account-visible operations. A custom Suno model is an opaque hosted model identifier, not a downloadable LoRA. Keep generation credits and download entitlement separate. Retain a library link even when a permitted downloadable artifact is unavailable.

**Acceptance:** reconnect without duplicate generation; recover a completed library item after restart; handle absent tools and insufficient download allowance; store actual resolved identifiers when returned. Stemlab compares lyrics and musical adherence after audio is available. Suno's unpublished current acoustic internals do not become assumptions in the adapter.

### D23 — Mureka: model/version-specific asynchronous operations

**Verified surface:** song generation and query routes, uploads and additional editing/analysis operations are documented. The platform advertises V9.6 while some detailed constraints remain explicitly bound to `mureka-9.5`. [Generation API](https://platform.mureka.ai/docs/api/operations/post-v1-song-generate.html), [documentation](https://platform.mureka.ai/docs/).

**Implement in FlowProviders:** separate generation, reference roles, region edit, remix and complementary-track capabilities. Begin with a documented accepted model profile; enable another version only after its real contract is verified. Preserve requested versus reported model. Do not transfer 9.5 duration/reference constraints to 9.6 by inference.

**Acceptance:** incompatible options fail before dispatch; task IDs survive restart; partial uploads recover; actual output duration/format is recorded. Stem separation or transcription is requested through Stemlab. A newly generated complementary track and a stem separated from a mix are different artifact types.

### D24 — ACE hosted v1.1: restricted ABC guidance

**Verified surface:** `song_generate` tasks accept `acemusic1.0` or `acemusic1.1-preview`; only the preview accepts ABC. The service treats the score as guidance and returns audio. Transcription is a different operation. [Song-generation guide](https://acemusic.ai/api-docs/song-generation/).

**Implement in FlowProviders and the project converter:** validate the restricted vocal/instrumental two-voice ABC dialect, complete bars and aligned sections. Preserve the original project score and a detailed conversion report. Do not silently flatten unsupported tuplets, chords, repeats or notation. Request lyric timestamps only where applicable and preserve partial/null results as optional metadata. Use documented idempotency and task recovery; fetch expiring artifacts promptly.

**Acceptance:** bar arithmetic and dialect validation; no ABC sent to v1; no fabricated returned MIDI. If editable notes are requested from the result, Stemlab invokes a supported transcription route and marks them as estimates from generated audio.

### D25 — Lyria 4: branching remote edit state

**Verified surface:** the current API uses `lyria-4` on `v1beta`, accepts text and instrumental audio, and supports chained edits. It returns audio and visible plan/lyrics information. A stem edit returns one stereo track rather than automatically producing a complete stem package. [Current API](https://ai.google.dev/gemini-api/docs/music-generation).

**Implement in FlowProviders:** explicitly pin the API version; preserve `previous_interaction_id` ancestry, references and expiration metadata; use supported inline references where appropriate. The app stores a take graph so the user can branch from an earlier edit. Generated vocal tracks stay editable through their interaction chain rather than being re-uploaded as unsupported vocal references. Prepend/insert operations produce explicit timeline changes.

**Acceptance:** branching preserves both takes; correct placement after insertion/prepend; expired Files references and remote interactions are identified; local audio remains playable. The documentation's 48-hour Files lifetime and 55-day stored-interaction window require recoverable state handling. The retired RealTime/Live Music API is not an implementation target.

### D26 — Eleven Music: plans, kept chunks and regenerated chunks

**Verified surface:** `music_v2_5` accepts a prompt or a composition plan. Plans support up to 30 chunks, with documented chunk and total-duration bounds. Inpainting distinguishes existing-audio slices from newly synthesized chunks and conditioning references. [Composition plans](https://elevenlabs.io/docs/eleven-api/guides/how-to/music/composition-plans), [inpainting](https://elevenlabs.io/docs/eleven-api/guides/how-to/music/inpainting).

**Implement in FlowProviders plus the shared timeline UI:** optional draft-plan generation, editable section/chunk projection, exact submitted-plan storage and a persistent `song_id`. Compile kept sections into `AudioRefChunk` slices and changes into generation chunks. Validate prompt/plan exclusivity, 3–120-second generated chunks, 3–600-second total duration and the 30-second conditioning-reference limit. Distinguish a stored song, a conditioning clip and a custom finetune.

**Acceptance:** reopening restores the plan and source audio; edits use the intended chunks; compare kept decoded PCM where the chosen output path permits meaningful comparison; Stemlab checks seams and lyrical changes. Account tier, WAV access and intended release/distribution use remain separate entitlement fields. [Music terms](https://elevenlabs.io/music-terms).

### D27 — StepAudio 3 Music: dry-vocal accompaniment and full songs

**Verified surface:** the production `stepaudio-3-music` asynchronous API supports text, lyrics, dry vocals and audio references. External ABC remains forthcoming, despite internal ABC planning in the paper. [API guide](https://platform.stepfun.ai/docs/en/guides/models/stepaudio-3-music), [paper](https://arxiv.org/abs/2609.16034).

**Implement in FlowProviders:** separate text/instrumental, lyrics and dry-vocal accompaniment requests; immutable source-role manifests; persisted task IDs and retrieved artifacts. Use the production identifier, not a retiring preview alias. Record the input-dependent billing class. Do not expose internal semantic tokens or ABC as returned/editable artifacts unless the service adds that interface.

**Acceptance:** correct input/billing profile, job recovery, source placement and dry-vocal alignment assessed by Stemlab. Unsupported external-score requests fail before dispatch.

### D28 — SkyAudio-V1: instruction-based audio editing

**Verified surface:** the official repository describes a hosted key/task/poll/download route and releases evaluation material. It does not establish a public local core checkpoint. [Official repository](https://github.com/SkyworkAI/SkyAudio-V1), [paper](https://arxiv.org/abs/2612.11830).

**Implement in FlowProviders:** obtain and pin the actual portal schema before writing endpoint code; add verified generation/editing operations, original instruction, source range and optimizer flag. Preserve any expanded instruction only if returned. Understanding/analysis capabilities, if actually available, are exposed through Stemlab.

**Acceptance:** requested change versus unwanted change, placement and task recovery. Adapt EditBench evaluation into Stemlab, with prompt optimization disabled for comparable benchmark requests. A model judge score does not replace listening or measurable preservation checks.

### D29 — Udio and inaccessible product-only capabilities

The inspected official help reports no public Udio API and disabled audio/video/stem downloads. Maintain an informational catalogue entry and source link; no executable production adapter is promised. Revisit when a supported interface changes. [API status](https://help.udio.com/en/articles/10756277-udio-public-api), [download status](https://help.udio.com/en/articles/12683565-changes-associated-with-the-universal-music-group-umg-partnership).

The same rule applies to product-only features elsewhere: browser automation or an unofficial API must not become an application-level bypass of FlowProviders. A user's manually obtained audio can still be imported as an ordinary asset with its origin recorded.

## 19. Research findings that require architecture work or new training

These entries keep the latest scientific discoveries actionable without pretending every paper ships a usable model.

### D30 — Hierarchical audio generation and non-AR alternatives

The SoundStream → AudioLM → MusicLM lineage motivates separate semantic, acoustic and waveform artifacts. MusicGen supplies a simpler codec-token baseline; MusicFlow shows that semantic/acoustic stages need not both be autoregressive. [AudioLM](https://arxiv.org/abs/2209.03143), [MusicLM](https://arxiv.org/abs/2301.11325), [MusicFlow](https://proceedings.mlr.press/v235/prajwal24a.html).

**Implement now:** optional stage graphs, codec compatibility, independent sampling profiles and persistent intermediate artifacts. Stage types describe actual input/output behavior, not a hard-coded assumption that all planning is a language model. Use the released pipelines to exercise these contracts.

**Research gate:** any new hierarchical model must outperform its simpler baseline at a matched generation budget. A hierarchy can improve control but also accumulate upstream errors and latency.

### D31 — MusiCoT: plans can be embeddings rather than notation

MusiCoT's musical planning uses quantized audio-semantic representations; it is not ordinary prose reasoning or a MIDI score. [Paper](https://arxiv.org/html/2503.19611v1).

**Implement now:** an opaque `musical_embedding_plan` artifact alongside readable `ScorePlan`; allow replay and version comparison when a backend actually returns it. Display supported section metadata separately instead of manufacturing readable notes from embedding indices.

**Research work:** reproducing the learned planning stage needs compatible encoder/codebooks, training data and a downstream generator. A hosted text model writing a musical brief is useful but is a different capability.

### D32 — Qwen-Music: melody planning and optional refinement

The report describes melody planning, semantic generation, flow rendering and refinement. This research did not establish an official downloadable complete pipeline. [Technical report, latest inspected revision](https://arxiv.org/html/2607.11699v3).

**Implement now:** editable planning, model-specific score envelopes and an optional refinement node. Exercise the UI with Flash/YuE2 where their released stages permit it. Give an independent reproduction its own identity, capabilities and terms; a general Qwen checkpoint does not reproduce Qwen-Music.

**Research work:** obtain compatible released components or train the missing melody planner, semantic generator, spectral representation and refiner. Hold upstream material fixed for evaluation. Pass only if refinement improves sound without unacceptable lyric, melody or timing drift.

### D33 — MiguMusic: semantic/residual streams and a second acoustic pass

The December report describes a semantic stream and an aligned residual stream carrying complementary acoustic detail, followed by separate rendering/refinement. No official reusable checkpoint was verified. [Paper](https://arxiv.org/html/2612.01638v1).

**Implement now:** keep initial render and refinement as separate, reversible takes; retain shared upstream conditions and before/after comparisons. Support multiple token streams in the manifest without assuming they are independent instrument tracks.

**Research work:** a compatible tokenizer, joint generator and trained renderer/refiner. Arbitrary audio enhancement or two unrelated token files are not an implementation of this method. Stemlab compares fixed-input quality, timing, pitch, lyrics and resource cost.

### D34 — FullDiT: renderer robustness to imperfect plans

The paper addresses the mismatch between ideal training conditions and imperfect generated codes, with condition-specific guidance and robustness training. No official reusable weights were verified. [Paper](https://arxiv.org/html/2608.08787v2).

**Implement now:** separate caption, lyric and code inputs in receipts; expose separate strengths only where a backend actually supports them. Add evaluation fixtures for reference/ideal conditions and actual upstream-generated conditions.

**Research work:** implement the compatible corruption/curriculum and train or adapt a renderer. Adding random token noise at inference to an unrelated model is not the proposed method. Require improvement on real upstream errors, not only synthetic corruptions, at matched candidate/sampling budgets.

### D35 — MuseCodec/MuseGen: spectral structure and codec research

The 13 December report introduces frequency-aware spectral representation, structured token prediction and alias-controlled, structure-preserving sampling. Its reported mono continuation setting is different from a full stereo-vocal-song product. No official code/weights were verified. [Paper](https://arxiv.org/html/2612.20515v1).

**Implement now:** reserve a distinct research catalogue entry and spectral-codec manifest fields. Do not confuse it with the released ACL Muse family in D12.

**Research work:** reconstruction first, then continuation generation with its compatible token representation. Stemlab evaluates aliasing, transients, tonal detail, continuity and reconstruction; listening follows. A new codec changes what its generator must learn, so this is a model-training project rather than a drop-in decoder upgrade.

### D36 — Mureka-Synth: one controllable performance stem

The December paper synthesizes individual singing/instrument performances from score/F0/phonemes and timbre references. It does not disclose the entire Mureka song platform, and no official synthesizer checkpoint/API was verified. [Paper](https://arxiv.org/html/2612.01613v1).

**Implement now:** define `PerformanceRenderRequest` with notes/F0, phonemes, duration, expression and timbre reference, returning one aligned stem. Implement the practical instrument route through MIDI/VST/SoundFont and the vocal route through DiffSinger. Preserve the contract for a future neural synthesizer.

**Research work:** train a suitable acoustic representation and conditioned flow model or integrate a genuine future release. Evaluate pitch, articulation, timing, timbre and sustained-note stability on held-out phrases; do not register a runnable backend solely because the broader Mureka platform has an API.

### D37 — ARC, distillation and preference training

ARC and later accelerated flow systems show that few-step operation is learned, not simply an arbitrary reduction of an existing sampler's steps. LeVo2 and TangoFlux also demonstrate preference-training routes with different losses and data. [ARC](https://arxiv.org/html/2505.08175v3), [SA3](https://arxiv.org/html/2605.17991v1), [LeVo2](https://arxiv.org/html/2606.30642v1), [TangoFlux](https://github.com/declare-lab/TangoFlux).

**Implement now:** checkpoint-class-aware sampling profiles, inference dependencies that omit training-only teachers/discriminators, and matched quality/latency comparisons. Use released accelerated weights where eligible.

**Research work:** separate flow pretraining, teacher/student distillation, adversarial post-training and preference learning. Record only the components each recipe actually uses: ARC does not require distillation, while later SA3 has its own distillation warmup. Preserve applicable teacher/discriminator, data and evaluation revisions. Prefer LoRA adaptation before funding a new foundation model. A reduced loss or faster render alone is not a success criterion.

### D38 — Fugatto and unreleased demonstrations

Fugatto's text/audio transformation demonstrations are useful directions for sound design, but the research did not verify official downloadable weights or a public production API. [Project](https://fugatto.github.io/).

**Implement now:** capability vocabulary for supported transformations and before/after audition using available backends. Keep the particular model as a research watch item. Do not invent an installation procedure or reconstruct a proprietary model from marketing examples.

## 20. Patent findings translated into engineering decisions

The patent review is a technical map, not a determination of claim coverage or freedom to operate. Publication of a method neither supplies a checkpoint nor proves that a current commercial platform uses it. Record grant/application status separately from implementation status.

| Record | Discovery | Concrete work in this tool | Acceptance/evidence |
|---|---|---|---|
| P01: [US12020138B2](https://patents.google.com/patent/US12020138B2/en), Google | Semantic sequence → acoustic sequence → audio decoding | Typed stage artifacts and replaceable compatible stages; D30 and §15 | Reject incompatible token/codec combinations; verify staged replay |
| P02: [WO2025116912A1](https://patents.google.com/patent/WO2025116912A1/en), Google | Melody, voice, lyrics and timing conditioning | Separate score, phoneme schedule and voice identity; D13/D14/D18/D36 | Change one control while measuring effects on the others through Stemlab |
| P03: [US20250349276A1](https://patents.google.com/patent/US20250349276A1/en), DeepMind | Images converted into musical descriptions | Optional image → editable musical brief → music-provider workflow | Preserve the image and derived brief; verify grounding; hosted vision/text/music all use FlowProviders |
| P04: [US12475869B2](https://patents.google.com/patent/US12475869B2/en), Stability | Low-rate latent generation with high-rate audio reconstruction | Exact representation/decoder metadata, staged memory use and chunked decoding; D16 | Duration/channel/roundtrip checks; do not impose one patent's numerical thresholds on every codec |
| P05: [US20260350390A1](https://patents.google.com/patent/US20260350390A1/en), Stability | Adversarial acceleration of rectified flows | Released accelerated profiles first; separate adversarial post-training research; D37 | Matched runtime/quality/diversity comparison, with no training discriminator loaded unnecessarily for inference |

The scientific companion contains the inspected dates and claim context. No confidently attributable published music-generation family was located for several named closed-platform companies in the bounded search; this is not evidence that none exists. If development proceeds into a specific new training method or commercial distribution, the concrete implementation and applicable licence/claims can then be reviewed rather than treating a broad architectural similarity as a legal conclusion.

## 21. Detailed reuse of the existing timeline UI

### 21.1 Verified starting point

The canonical package is [`react-timeline-sequence`](https://github.com/kieransimkin/react-timeline-sequence). Stemlab's inspected dependency pins 0.8.1, while the timeline repository's current source declares 0.8.2. These are source/dependency observations, not proof of the latest published stable npm release. Phase 0 must select a verified official release and integrity hash.

The current `TimelineSequence` has shared lanes, ruler, transport/playhead, zoom/follow, waveform/image display, blocks, notes, curves, timing edits, beat-grid mapping and lyric audition. Timing edits provide opt-in callbacks, selection, parent bounds and snapping. `TimelineLoop` uses source sample frames with an exclusive end. The host supplies waveform/analysis data; the component does not run music analysis.

Sources: [Stemlab dependency](https://github.com/kieransimkin/stemlab/blob/main/package.json), [timeline package](https://github.com/kieransimkin/react-timeline-sequence/blob/main/package.json), [public types](https://github.com/kieransimkin/react-timeline-sequence/blob/main/src/types.ts).

### 21.2 Embed and connect it

Package a local React workspace with the Python desktop shell. A Qt WebEngine view and typed local bridge are the initial embedding proposal, subject to the Phase 0 packaging spike. The renderer and project core remain available without the UI, so CLI rendering and automated jobs use the same operations.

The bridge exchanges versioned project snapshots, commands, analysis references, local artifact URLs and transport state. React never calls a hosted provider or downloads its output. FlowProviders fetches hosted artifacts; Stemlab creates analysis/display evidence; the local asset service exposes permitted files to the workspace.

Gesture previews are transient UI state. Committing a drag, trim, note edit or automation point produces a validated project command with base revision and stable object IDs. The core returns the new revision or a conflict. Undo/redo, save/reopen and concurrent model-job results share this mechanism. Provider JSON and opaque plugin states do not become timeline component dependencies.

### 21.3 Required shared-package extensions

| Feature | Existing part to reuse | Work to add to the canonical package | Completion criterion |
|---|---|---|---|
| Arrangement | Lanes, blocks, labels, ruler, zoom, loops | Stable clip IDs, selection, drag/trim/split gestures, track moves and proposed-edit callbacks | Move/trim a clip, undo, save and reopen with its exact source range |
| Piano roll | Note rendering and common time geometry | Pitch grid, note create/delete, pitch/duration edits, multiselect and snapping hooks | MIDI import → edit → export preserves untouched events and intended changed notes |
| Drum grid | Note/matrix/custom lane primitives | Instrument-row mapping, step entry and velocity editing through the same command model | Pattern repeats at the correct musical positions across tempo changes |
| Lyrics/phonemes | Existing timing edits and `lyricAudition` | Composition associations, phoneme lanes and alternate reviewed timing projections | Line/word/phoneme edits keep source evidence and note associations recoverable |
| Automation/F0 | Curve and timing lanes | Value-axis editing, point/tangent shapes, parameter units and pitch/voicing controls | Edited points survive replay/export; unsupported interpolation is reported |
| Shared viewport | Existing time window and observation callbacks | Optional controlled window state and cross-view synchronization | Arrangement and piano roll keep identical horizontal position/zoom |
| Musical ruler | Existing fixed/variable `beatClock` | Meter/bar labels and adapters for authoritative project tempo maps | Pickups, meter changes, tuplets and long projects display without cumulative drift |
| Live transport | Existing transport controls/playhead presentation | Optional external engine state/command contract | Play/seek/stop/loop follow native acknowledgements without duplicate browser playback |

New API names should be agreed in the shared repository; do not claim these additions already exist. Generic interactions belong there. Music project semantics, model capabilities, instrument routing and Stemlab evidence interpretation stay in their owning applications/services.

### 21.4 The transport gap is an explicit milestone

The inspected transport hook owns an `HTMLAudioElement` and `LoopAudio`. The public `onTimeChange` and `onWindowChange` callbacks are notifications, not a complete external transport or controlled viewport. [Transport implementation](https://github.com/kieransimkin/react-timeline-sequence/blob/main/src/useTimelineTransport.ts).

For the first offline release, reuse browser playback of the cached local render. For native live MIDI/VST playback, add an optional external mode: the engine publishes its current sample position, sample rate, play state, loop range and acknowledgement sequence; timeline actions issue play, pause, seek and loop commands. The UI may interpolate the playhead between updates, but it never schedules MIDI from animation frames. Disable the internal media playback path in that mode.

Preserve current browser mode and public callbacks for Stemlab and other consumers. Do not add a competing playhead in Qt. A seek acknowledgement reconciles the displayed position to the engine; project tempo edits are converted by the core, not approximated by the visual grid.

### 21.5 UI acceptance project

One representative saved project must show arrangement, notes, lyrics, automation and Stemlab evidence on a common viewport/playhead. Verify selection, drag, keyboard entry, undo/redo and reopening. Test dense note/automation displays with virtualized or decimated presentation while preserving full underlying data. Test display scaling and keyboard focus in the desktop wrapper and in the shared package's browser examples.

The native-clock extension has a separate gate: repeated seek/loop/stop with a real instrument, acknowledgements during loading, and no browser/native double playback. Existing Stemlab timing/lyric/loop examples must keep working before a shared-package release is consumed by either app.

## 22. Training and personalization implementation

### 22.1 One experiment registry, several real training methods

Training is a first-class asynchronous job with its own dataset, checkpoint and evaluation records. It is not a generic checkbox labelled “train my sound.” Different architectures require different data and trainers.

| Training route | Reusable implementation | Work in this tool/ecosystem | Admission gate |
|---|---|---|---|
| ACE-Step LoRA | Official matching-model trainer | Dataset inventory, compatible base/adapter binding, resource profile and evaluation manifest | Suitable GPU; no ordinary 8GB guarantee |
| SA3 LoRA | Official trainer, latent pre-encoding and adapter-only save | Source/caption validation, latent-cache identity, training controls, progress and exportable adapter manifest | Small trial first; measure actual crop/batch/decode peaks |
| Qwen speaker SFT | Released single-speaker audio-code/SFT recipe | Reference transcripts, held-out speech, speaker profile and evaluation | Do not mislabel SFT as LoRA or promise a documented multispeaker recipe |
| DiffSinger voicebank | Acoustic/variance/phoneme/pitch training workflow | Aligned singing dataset, pronunciation dictionaries and matched voicebank/vocoder packaging | Voice/data/engine compatibility and held-out phrase rendering |
| SongEcho/MPEcho port | Method and compatible released baseline | New adapter modules and aligned melody/phoneme supervision | New training when changing backbone or language scope |
| Preference learning | Applicable released LeVo/Tango-style recipes | Chosen/rejected audio records, prompt/duration context and stable ranking protocol | Held-out listening improvement and retained diversity |
| New codec or foundation model | Papers and any actually released component trainers | Data, tokenizer/codec, generator, renderer, acceleration and full evaluation programme | Separate research budget; not included in the product beta estimate |

SA3's official LoRA documentation currently has inconsistent Medium-memory guidance: low figures in a table and an approximately 16GB reduced-memory heading. Resolve this through a measured configuration rather than promising all Medium training on Dragon. The trainer can adapt conditioner layers, so cached text embeddings are only valid if that conditioning path is frozen. Frozen audio-codec latents have a separate cache identity. [SA3 LoRA guide](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/lora.md).

### 22.2 Dataset and resume records

Keep a dataset manifest with source recordings, ownership/permission metadata, original hashes, segmentation, captions/lyrics, analysis references and train/validation/test membership. Stemlab supplies source-derived timing, pitch, phonemes and quality measurements. Split at song/recording level before making training windows, so near-identical slices of the same song do not leak into validation.

Record base model/component revisions, adapter rank/targets where relevant, precision, crop duration, batch/accumulation, learning rate, steps, seeds and checkpoint policy. Adapter-only weights are sufficient for inference loading but not necessarily exact training resume. Exact resume requires optimizer, scheduler, RNG and data-order state where the trainer supports it; otherwise label recovery as a restarted training run.

Training output is a candidate adapter or voicebank with evaluation results, not an automatic replacement of the default model. The user can audition fixed prompts against the base model, retain multiple versions and select strengths only for architectures that actually support adapter scaling/composition.

### 22.3 Local and remote execution

Local training uses the same GPU/RAM scheduler as generation and Stemlab analysis. It yields at supported boundaries and keeps cached playback available. A hosted training service, remote worker or uploaded dataset is accessed exclusively through FlowProviders. If no provider supports the required training contract, export a reproducible local training bundle rather than inventing a remote capability.

Model/adapter installation verifies compatible components and required terms before a worker starts. No inference process silently downloads a new encoder or switches to a different model to avoid an error. Multiple LoRAs are offered only after a backend-specific compatibility and quality test, not as a universal feature.

## 23. Evaluation and Dragon resource qualification

### 23.1 Measure the requested use cases

Use a small versioned evaluation set built from owned prompts/recordings and controlled fixtures. Initial categories should reflect Kieran's actual work: dark conversational UK rap, a clear female chorus, UK garage offbeat chords, liquid DnB, sustained wobbling bass, intimate guitar/vocal material, instrumental passages, speech and short video effects. Add unfamiliar prompts to detect overfitting.

Each trial records prompt, lyric/score/reference access, duration, seed if supported, number of candidates, selected checkpoint/decoder, sampling profile, adapter strength, hardware, wall time and peak memory. Compare like tasks with the same selection budget. Best-of-eight results are not directly comparable to a single unselected sample. A published preference leaderboard or author metric is supporting evidence, not proof of superiority for this project.

| Dimension | Implementation and evidence owner |
|---|---|
| Lyric retention/pronunciation | Stemlab recognition/alignment plus manual listening; preserve canonical words and language-specific uncertainty |
| Melody/pitch/chords | Stemlab F0/note/harmony analysis against the requested score or annotated reference |
| Timing and rhythm | Stemlab beat/onset/source-clock evidence; distinguish generation error from exact engine scheduling |
| Long-form structure | Section recurrence, transitions and ending behavior; Stemlab proposals plus listening |
| Timbre and production | Loudness-matched blind audition; Stemlab sonic/stereo evidence; inspect bass stability, transients and quiet decays |
| Prompt/reference adherence | Supported semantic measures in Stemlab plus human judgment; avoid using one embedding score as the whole objective |
| Editing | Requested change, preserved region and seam quality; canonical-PCM comparison where exact preservation is promised |
| Video sound | Stemlab audio-event timing against reviewed video cue annotations and explicit source-clock maps |
| Reliability | Runtime/asset checks for failures, cancellation, reopen, cache replay and recovery; no musical-quality claim from nonempty audio |
| Efficiency | Actual elapsed time, first-audio delay, blocks per second, VRAM/RAM peaks and CPU/I/O pressure on Dragon |

SongBench and comparable research suites can inform dimensions and prompts; adapt their methodology and data terms, and retain the metric version. [SongBench](https://arxiv.org/abs/2604.25937). Additional FAD/embedding/perceptual analyses, if adopted, are implemented as Stemlab evaluation backends.

### 23.2 Resource profiles are measured capabilities

Start with one GPU-heavy local job across generation, decoding, training and Stemlab. Use measured device availability plus a reserve for the desktop, CUDA/runtime overhead and the embedded UI. Record whole-device use as well as framework allocated/reserved figures. Include CPU offloading, model-load peaks and the 32GB system-RAM limit. A model that fits sampling but fails decoding is not admitted.

Give live audio and MIDI scheduling priority over model loading or file transfer. Keep compute out of the audio callback; bound worker CPU threads and disk activity. Use separate environments for incompatible packages and native Windows for Windows plugins. WSL workers exchange asset IDs and explicit path mappings. Docker is not required by this plan.

Profiles should declare supported duration, precision/offload mode, actual memory peaks, expected processing range and tested versions. Unsupported profiles remain unavailable or can be explicitly routed through a configured FlowProviders service. Do not silently substitute a smaller model, change stereo to mono or degrade quality to make a job finish.

A real-time generative claim needs sustained block delivery with the actual audio driver, GPU and UI running. A fast datacenter benchmark or a short synthetic test is insufficient. Offline generation remains useful even when real-time qualification fails.

## 24. End-to-end implementation walkthroughs

### 24.1 Import a MIDI file and render it through an instrument

Import preserves the original SMF, native events and normalized project representation. The existing timeline displays notes and tracks; new edit callbacks submit validated commands. Instrument assignment stores plugin/SoundFont identity and state. The render worker resolves the full tempo map, sends sample-offset events and host transport, processes routing, flushes tails and writes a new audio take. Cached audio drives initial timeline playback. MIDI export uses the project core rather than re-exporting through an audio transcriber or renderer.

**Done means:** the file can be edited, heard, rendered to WAV/FLAC, exported back to MIDI and reopened with its instrument state. A missing instrument leaves the MIDI and frozen render usable. No AI or analysis service is required to play an already-authored score; Stemlab is available when analysis of rendered sound is requested.

### 24.2 Create a new bassline and arrangement from a text request

The assistant receives the selected bars, key/chords, meter, tempo, instrument ranges and intended feel. Deterministic helpers can create constrained rhythms/voicings; an optional hosted language model uses FlowProviders. Its output is a typed proposed patch: create/update notes, velocities, controllers and sections using stable IDs and rational musical positions.

The project core rejects invalid durations/pitches, edits outside the requested scope, unsupported per-note expression and stale revisions. Musical constraints can flag out-of-range or unwanted chord tones without claiming that all unusual notes are errors. The existing timeline shows the proposal and supports audition/undo. A VST or fallback instrument renders it; the user can vary the performance without losing the composition.

**Done means:** “change the bass in bars 17–24” changes those musical objects and preserves unaffected notes. It does not require regenerating an entire mixed song.

### 24.3 Turn a guitar/vocal recording into a new arrangement

Import and hash the recording. Request only needed Stemlab jobs: source separation, pitch/chords/tempo and transcription/alignment. Show independent estimates on shared timeline lanes and allow corrections. Commit a reviewed beat map and melody/chord representation as project objects while retaining original evidence.

Choose a route: exact edited MIDI through instruments; score-controlled singing; or neural cover/performance generation using a compatible backend. The converter reports controls that cannot be represented. A remote route uses FlowProviders. Every returned waveform is a new take with its actual alignment, source links and model identity.

**Done means:** source recording → analysis → corrected score/performance → different instrument/vocal rendering works without discarding the source or calling estimated notes ground truth.

### 24.4 Replace one line or one section of a generated song

The timeline selects the requested region and context. Stemlab supplies lyric/beat evidence where needed. For a symbolic or dry-vocal project, edit the notes/phonemes and rerender the affected performance. For a mixed song, select a provider with actual inpainting/editing support or a supported local mask operation.

Record the requested span, generated span, context and splice/crossfade region separately. Preserve original canonical PCM outside that declared region when using local assembly. Store provider edit ancestry for stateful services. If the user edits the same region while the job runs, return an alternate take rather than overwrite the newer revision.

**Done means:** requested change is audible, protected material follows the declared preservation contract, boundaries are acceptable, and both versions remain playable after reopening.

### 24.5 Score and sound for video

Keep the source video's presentation timestamps and rational timebase. Use shared timeline cue lanes for intended musical/foley events. Compose MIDI against cues, render instruments, or run a video-audio model with its required frame sampling while preserving the original clock map. Stemlab checks audible events/placement. Final audio export or muxing follows the selected duration and tail policy; intermediate sampling never silently changes the video timeline.

**Done means:** cues, audio clips, MIDI and video stay aligned through trim, render and reopen. A model with a ten-second release limit is represented as a short-clip operation rather than an unrestricted soundtrack generator.

## 25. Repository work packages and delivery sequence

### 25.1 Assign implementation to the correct repository

| Work package | Owning project | Concrete deliverable | Main dependency/gate |
|---|---|---|---|
| WP01 Project and musical commands | New music application/core | Versioned project, three clocks, assets, undo and typed edits | Save/reopen and deterministic timing fixtures |
| WP02 Timeline composition interactions | react-timeline-sequence | Shared clip/note/curve editing and viewport extensions | Existing consumer compatibility plus one editable MIDI project |
| WP03 Instrument renderer | New native worker/backend package | FluidSynth, supervised DawDreamer VST3, scanning/state/tails | Real instrument render and crash recovery |
| WP04 Native live transport | Native engine + react-timeline-sequence | Device clock, MIDI I/O, recording and external timeline transport | Sustained real-device session and no stuck notes |
| WP05 Media provider contract | FlowProviders | Separate media types, transfer/auth/accounting and async lifecycle | Existing text consumers unchanged; recovered media job |
| WP06 Hosted provider extensions | FlowProviders | Selected provider-specific implementations from D22–D28 | Live schema/entitlement and submit-to-artifact smoke tests |
| WP07 Analysis bridge and gaps | Stemlab | Source-bound analysis requests/results, needed new backends/evaluators | No duplicated analysis stack; corrected-score workflow |
| WP08 Local generation | New local worker adapters | ACE-Step and SA3 first, compatible stage caches and editing | Measured Dragon fit and preserved source takes |
| WP09 Speech/singing/video | Local adapters, Stemlab and FlowProviders as appropriate | Qwen, DiffSinger and one offline video-audio route | Timeline placement, save/reopen and domain-specific evaluation |
| WP10 Dataset/training workbench | Application + model workers; Stemlab evaluation | Versioned datasets, supported trainer wrappers and experiment registry | Held-out improvement; restart/compatibility handling |
| WP11 Notifications/ecosystem | Existing VibeFlow integration and application | Progress, preview and artifact/project links | Actual existing tray receives real completion events |
| WP12 Distribution | Owning packages + application installer | Pinned releases, optional model provisioning, dependency manifests and clean install | Complete representative workflow on a fresh supported system |

### 25.2 What the initial estimate includes

The 18–33 engineer-week range in §10 is an initial core-product planning envelope, not a quote for every model and research idea in this document. Re-estimate after the shared-timeline/host/FlowProviders spikes. The added media contracts, native transport and multi-repository release dependencies are concrete schedule risks. A single developer needs the sequential effort; parallel contributors can overlap independent work after contracts stabilize.

The core beta includes the reusable project, existing timeline integration, MIDI import/export and devices, instrument rendering, arrangement/mixing, local ACE-Step/SA3, a minimal Stemlab bridge, one supported hosted provider through FlowProviders and recovery/export. Additional local/hosted adapters are individually scoped follow-on packages. Full foundation training, new codec research, all live video-audio models and every provider in the catalogue are explicitly outside that initial estimate.

A useful sequence is: complete the MIDI-to-audio slice; complete arrangement and cached playback; release the shared editing/FlowProviders/Stemlab interfaces; add local AI and one hosted provider; introduce the native live clock; then add specialist adapters and training. Parts of the core roadmap can overlap, but each release must leave a complete working musical workflow.

### 25.3 Final acceptance gates

**First useful release:** use the existing timeline to import/edit MIDI, assign a real instrument, audition a cached render, export audio and MIDI, and reopen the project. Preserve raw events, tempo and state.

**Integrated production beta:** combine recorded material, MIDI instruments, generated takes and Stemlab analysis; record MIDI/audio; perform a selective edit; render aligned stems/master; and recover after a worker failure or restart. Every hosted operation traces through FlowProviders and every musical analysis through Stemlab.

**Specialist release:** admit each additional model only after its own end-to-end gate, measured resource profile and applicable usage terms. Keep unavailable-paper entries as research tasks with concrete data/training requirements.

## 26. Recommended implementation decision

Build a **local Windows production workspace that reuses react-timeline-sequence for timelines, Stemlab for music analysis and FlowProviders for every external hosted service**. Give it a durable musical project core, native MIDI/instrument rendering and replaceable local model workers. Preserve composition, performance, source audio, analysis evidence and alternate renders as related but distinct objects.

The initial implementation should prove a complete MIDI-to-instrument-to-audio workflow, then add ACE-Step/SA3 creation and one hosted service through the extended FlowProviders contract. The research discoveries become optional stages, controls, adapters, evaluation methods and explicitly scoped training projects around that working foundation. This document specifies the work; it does not claim that the application, integrations or benchmarks have already been implemented.
