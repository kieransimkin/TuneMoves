# Verified project state

Snapshot: 19 December 2026. Development source version: 0.2.0a1.

- Application/repository: TuneMoves; distribution: danceflow-tunemoves;
  import/CLI: tunemoves. The name follows the DanceMoves naming pattern.
- Core runtime: Python 3.12+, standard-library project records, Mido and platformdirs.
- Projects: schema 1 JSON, nonnegative PPQ positions, stepped tempo/meter maps,
  raw MIDI events, stable identities and original MIDI bytes plus SHA-256.
- Editing: transactional commands, bounded undo/redo, revision-scoped note
  identities and detached project snapshots. Save/reopen retains schema 1.
- UI: optional PySide6/WebChannel shell and React workspace, using the canonical
  react-timeline-sequence controlled-note extension with exact package provenance.
- Native UI applies guarded edits and runs instrument renders in background
  workers. Stale renders cannot attach after an edit or project replacement.
- Hosted inference: only FlowProviders 0.2.0, pinned upstream commit d985fd3.
  Account and provider-specific live qualification remains outstanding.
- Music analysis: StemLab in a separate environment. Reviewed transcription
  imports MIDI; source-bound rhythm evidence can replace a tempo map after
  explicit phase review. The desktop auditions current and proposed quarter
  clicks over the same source samples. A supervised local StemLab comparison
  can generate classical beat-grid evidence or opt-in Beat This! downbeats
  directly from a locked WAV when the configured runtime supports the native
  command and has local weights. CUDA errors do not trigger a CPU fallback.
  Authored time signatures can be edited
  as one transaction and are reflected in the review's bar readout and optional
  metric click. A source-bound downbeat estimate can be mapped to an authored
  bar after review. Beat fitting can follow authored note units across meter
  changes, or explicitly authored compound/additive group starts. Regular
  source-bound downbeat groups can suggest constant or
  sustained mixed meter with an explicit beat unit. TuneMoves never applies
  the suggestion without review.
- External MIDI transport: bar, tick and named-section ranges with bounded
  repeats on an absolute monotonic clock. Each pass boundary releases owned
  notes and pedals. Optional outgoing MIDI Clock sends 24 pulses per quarter,
  Start or a representable song-position/Continue, and scoped Stop for every
  pass. Clocked repeats deliberately re-cue the receiver between passes.
  Incoming MIDI Clock drives channel-only playback through distinct input
  and output ports, with transport, scoped cleanup and a missing-clock timeout.
  Windows desktop and CLI are verified with fixture ports; physical clock
  lock and clock-locked audio remain separate.
- Instruments: inspected and hashed SoundFont assignments, isolated FluidSynth
  workers, verified PCM caches, stereo mixdown, explicit tails and render receipts.
  No third-party engine or SoundFont bank is bundled. The Windows desktop
  [qualification](docs/soundfont-desktop-qualification.md) covers saved presets,
  a two-minute score and cancellation with native FluidSynth 2.6.4.
  Experimental offline VST3 discovery, raw-state capture and render workers use
  an optional separate Pedalboard interpreter. The Windows offline worker
  primes the plug-in before dispatching score MIDI; its added input frames
  are not present in the master. Plug-in editors, native host transport and
  latency compensation, wider platform coverage, CLAP and live transport
  remain open.
- Arrangement: desktop and CLI audio imports, verified PCM16/24 and float32 WAV
  references, source trims, beat- or sample-anchored placement, fades and relinking.
  Offline rendering supports original linear or band-limited conversion at mismatched
  sample rates. Real-time device-rate conversion and hardware qualification are separate.
- Recording placement: the desktop can compare a saved WAV with the latest
  current stereo render and insert it at a section start or manual tick.
  Opt-in sample locking applies a signed offset without rewriting source audio.
  It can also record input while playing a bounded, verified PCM16 backing
  slice to a selected output. Placement starts from a host-clock estimate;
  an optional direct-loopback test measures a per-dialog timing correction.
  Optional headphone-only foldback mixes live input with the backing without
  altering the saved take. A section punch captures pre-roll and tail but
  non-destructively trims the inserted clip to the reviewed section window.
  Recorded-take comping assembles dry slices from named sections into a
  separate sample-locked track, referencing the original media.
  Real-device clock lock and qualification remain open.
- Audio edits: the desktop and CLI split clips at authored ticks, and link
  same-track overlaps with linear or equal-power crossfades. The offline
  mixer evaluates each transition at the current output sample rate.
- Offline mix automation: track and bus gain/balance, send gain and master
  gain curves. The desktop table places points by tick or named section start.
  One project clock drives stereo playback, sections and stem contributions.
- Stereo mixer dynamics: linked peak compressor and sample-peak limiter on
  track, bus and master racks during offline rendering. Section renders
  preserve envelope history; receipts report reduction per stage. When master
  inserts are active, aligned stems carry a separate reference-only difference.
  This is not true-peak limiting or a real-time plug-in host.
- Render readiness: desktop and CLI check audible sources, frozen prints, instrument
  files and known stereo render limits without executing the instruments.
- WAV delivery check: local FFmpeg input loudness and estimated true peak
  with a source hash and optional gain-only comparison. The WAV is read-only.
- High-resolution WAV: offline stereo exports to 24-bit PCM or 32-bit float
  directly from the mixer, with encoding and sample-peak evidence in the receipt.
- Mix stem export: desktop and CLI print aligned stereo float contributions
  from direct tracks and group/return buses, with the reference PCM master
  from the same pass. Full-mix and named-section exports are verified on
  Windows, including a mixed native VST3/audio render. This is not dry
  multitrack export or spatial interchange.
- Spatial audio: native offline speaker panning and first-order Ambisonics,
  saved motion keyframes and experimental polar/Cartesian object ADM. Dolby
  profile validation, licensed encoding, bed metadata, binaural monitoring and
  device output remain open. Native Qt controls author per-track positions and
  tick keyframes, audition spatial stereo and export offline spatial PCM.
- Local AI backends: CLI adapter for one ACE-Step 1.5 Turbo take in a separately
  installed environment, with bounded execution, validated WAV and a take
  receipt. A ten-second ACE-Step CUDA take was verified on Dragon. Stable Audio
  3 Small supports fixture-tested music/SFX takes; live qualification is pending. No models
  are bundled and no hosted fallback is provided. A native generation dialog
  shares the audio render lock and only places takes on an unchanged session.
  Desktop and CLI verify take
  receipts before placing each take on a new audio track. Read-only clip blocks
  use the canonical timeline; only compact provenance is stored in the project.
- Project license: GPL-3.0-only. Optional components retain their own licenses.

The three research reports are archival and checksum-verified. Changes in current
interfaces are recorded in dated addenda. See docs/validation.md for the checks
actually run, and docs/validation-0.2.md for this increment. CI definitions and
future acceptance gates are not evidence of completion.

## Speech corpus consumer (1 January 2027)

- Experimental Gobshite research clip loader: pinned manifest, required trusted
  live registry revalidation callback, lossless PCM and staged annotation view.
  Twelve isolated synthetic tests passed; actual registry integration and
  installed artifact qualification remain outstanding. No training authorization
  or synthesis engine is implemented by this increment.

- Experimental reference-only research dataset planner: validates every entry
  of one pinned export and requires a trusted live registry check; groups
  recorded speaker/source/session/capture/group identities transitively before
  deterministic component-level splitting. Reports insufficient components
  instead of forcing a holdout. Fifteen new isolated synthetic tests and twelve
  loader regressions passed. No materialized dataset, actual registry
  qualification, training authorization or model training.

- Experimental per-example speech preparation: recomputes pinned split plan,
  checks live registry before and after loading/conversion, reuses native
  band-limited filtering with explicit output rate and channels, preserves
  original annotations and derives a separate rounded clock. Collapsed timing
  is withheld, not fabricated. Thirteen new isolated synthetic tests and 27
  regressions passed; actual registry, installed wheel and model qualification
  remain open. No persistent dataset or training authorization.

- Experimental bounded single-split preparation batches: one pinned plan
  recomputation, initial/final full registry checks, per-clip WAV/PCM
  verification, shared conversion and canonical manifest bytes. Seventeen
  new isolated synthetic tests plus forty regressions passed. Payload/work
  limits are not peak RSS guarantees. Persistent cache, actual registry,
  installed artifact and training qualification remain outstanding.

- Experimental persistent private preprocessing cache: optional destination and
  retention configuration, per-clip recipe-addressed PCM, digest-addressed
  batch manifests, fresh live checks on every preparation, bounded logical
  storage and grant-capped expiry. Sixteen new isolated synthetic SQLite
  tests plus 57 regressions passed. Explicit maintenance/purge is required;
  installed artifact, Windows ACL and actual registry qualification remain
  outstanding. No model training or continuing rights authorization.

- Experimental VITS input frontend: fixed reversible UTF-8 byte IDs, 22.05 kHz
  mono PCM, CPU linear spectra and explicit lengths, at most two examples
  from one pinned split, with a final live check after tensor extraction.
  Sixteen new isolated synthetic tests plus 73 regressions passed with real
  CPU PyTorch 2.10.0. No VITS generator/discriminator, checkpoint, model fit,
  GPU qualification or actual regional conditioning. Architecture selection
  and proposed gates are in docs/research/2027-01-01-regional-speech-vits.md.

- Experimental pinned upstream VITS synthetic worker: source/extension identity,
  fixed analytic input and two optimizer updates per network, finite-loss and
  alignment checks, bounded deterministic-duration inference, temporary checkpoint
  reload, CUDA allocator headroom and metrics receipt. Eight new isolated tests
  with tiny Torch stand-ins plus 89 prior regressions passed. Actual upstream
  VITS/MAS build and CPU/CUDA execution were blocked by checkout DNS and remain
  unqualified. No actual model weights, real training or accent evaluation.

- Dedicated VITS CPU qualification workflow: isolated uv runtime, pinned
  CPU wheel and upstream source, native alignment build, bounded actual
  worker and validated receipt-only artifact. Nineteen new synthetic
  receipt tests plus 97 regressions passed locally; workflow YAML and
  Bash syntax checked. Real CI model execution and CUDA qualification
  require successful run evidence and remain unverified at this change.
