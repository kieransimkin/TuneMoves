# Dated decisions

## 2026-12-21 - Incoming MIDI Clock

- Incoming clock is separate from outgoing clock and audio sync. Round MIDI
  events forward to incoming pulses, honor absolute song positions, and do
  not relay clock, retrigger held notes, or let a busy input queue grow.

## 2026-12-21 - Clocked MIDI repeats

- A repeat with MIDI Clock stops and releases only the session's state, then
  re-cues the receiver. Do not advertise this as a gapless clocked loop.
- Separate lead-in pulses from running clock pulses and nominal wall time from
  score time. The desktop position comes from each pass's actual clock origin,
  not elapsed wall time divided by the score duration.

## 2026-12-21 - Offline mix automation

- Edit one typed curve per command so changes never overwrite racks, routes,
  unrelated curves or a send's pre/post tap. Store points in musical ticks.
- Convert once to the render sample clock. Interpolate amplitude for gain
  and signed balance for channel attenuation. Later ticks win a sample tie.
- Apply master fader automation before its rack and stamp it into every
  contribution stem. Keep the signed rack difference separate for reconstruction.

## 2026-12-21 - WAV delivery measurements

- Measure local WAV input using FFmpeg's loudness filter and discard its output.
  Store null for missing/gated readings, bind reports to exact source bytes,
  and keep gain/ceiling comparisons advisory, not automatic normalization.

## 2026-12-21 - Stereo master rack

- Put export master gain before master inserts, not after the final limiter.
  Export original pre-rack stem contributions plus a signed master difference
  for this balance only; never present nonlinear mastering as per-track stems.

## 2026-12-21 - Mixer dynamics

- Link the two stereo channels to one peak-driven gain envelope. Process
  prior history for section export. Report rack-stage reduction before makeup;
  the limiter controls samples at its insert, not true peaks at delivery.

## 2026-12-21 - Recorded-take comping

- Resolve picks against the current section and take boundaries. Snapshot
  dry clip trims and source identity, not source routing or automation.
  One transaction creates a separate sample-locked track.

## 2026-12-21 - Section punch recording

- Use exact authored section times, lead-in limited by project zero, and a
  bounded tail. Preserve the full dry capture; compute the half-open source
  trim after timing correction, without replacing existing clips.

## 2026-12-21 - Headphone monitoring

- Opt in and confirm headphones before opening devices. Mix foldback with
  backing on one bounded push output. Discard stale monitor samples, never
  substitute them in the recording, and don't reuse a pull-path calibration.

## 2026-12-21 - Loopback timing calibration

- Require explicit test confirmation and a direct return. Measure three
  normalized probe correlations after subtracting the host start gap, and
  apply the opposite signed offset only when the return is consistent.
  Keep the test audio in memory and invalidate the filled correction on route changes.

## 2026-12-21 - Backed audio recording

- Prepare the exact bounded mix slice before opening devices. Use a separately
  selected output, no input foldback, and keep only input PCM in the saved WAV.
  Host start-request timing seeds placement but is not a latency measurement.

## 2026-12-21 - Reviewed audio recording placement

- Use a verified current stereo render for a bounded, equal-level A/B preview.
  Apply a manual offset only when sample locking is enabled. Keep the WAV intact
  and trim only preceding project zero; insert under the original revision guard.

## 2026-12-21 - Outgoing MIDI Clock

- Keep clock opt-in. Use exact quarter-based pulse ticks, validated 14-bit
  song position, a short tempo lead-in, and Stop only for a started transport.
  Defer loop resynchronization and external hardware timing qualification.

## 2026-12-21 - External MIDI bar and section transport

- Resolve the transport range on the score clock. Repeat with absolute
  deadlines and one output port. Release only owned notes/pedals at each
  wrap before restoring known start controls; never reset the whole device.

## 2026-12-20 - Authored beat groups

- Store grouping on the meter row and keep numeric meter and MIDI click
  metadata independent. No automatic compound/additive inference.
- Review grouped-pulse fits separately from written-unit fits. Grouping alone
  changes neither note timing nor the validity of an existing instrument freeze.

## 2026-12-20 - Offline neural downbeat analysis

- Delegate Beat This! to StemLab’s native comparison command. Require local
  checkpoint and explicit device, and verify its reported device and source
  clock. Detector outputs remain estimates subject to review.

## 2026-12-20 - Local beat analysis

- Analyze the original sample-locked WAV through installed StemLab’s classical
  comparison command. Keep its source clock and native candidate indexes.
- Bound the job, bind the report to the exact WAV, and keep diagnostics.
  Open review only for the unchanged project; never apply a grid automatically.

## 2026-12-20 - Sustained mixed-meter suggestions

- Require three complete consecutive bar groups per proposed signature run.
  Do not smooth isolated changes, fill absent downbeats, or guess grouping.
- Record each proposed bar boundary and review the proposed click map. A
  later source anchor inherits the first proposed signature in the lead-in.

## 2026-12-20 - Time-signature suggestions

- Infer a beat count only from three or more complete, equal downbeat groups
  matched to one source-bound candidate. The written beat unit is explicit.
- The opt-in proposal replaces the whole meter and tempo map in one edit.
  Current and proposed audition must use their respective meter maps.

## 2026-12-20 - Mixed beat-unit fitting

- Keep quarter fitting unchanged by default. When explicitly chosen, walk the
  authored quarter-aligned or off-quarter bar’s exact MIDI beat ticks.
- Reject sub-tick fit targets. Fit stepped MIDI quarter tempos in integer clock
  units and use the identical proposed clock for audition and application.

## 2026-12-20 - Reviewed downbeat placement

- Use source-bound candidate estimates only. Pair an accepted downbeat with
  a nearby candidate beat and anchor it to an authored quarter-aligned bar.
- Show disagreement and retain review provenance; do not auto-edit meter or
  treat detector output as ground truth. Mark counts historical after meter edits.

## 2026-12-20 - Authored meter

- Start a new bar at each explicit time-signature change, counting any
  partial preceding bar once. Keep fractional beat positions exact at odd PPQ.
- Meter edits replace only the meter map. Keep source MIDI and all note, tempo
  and sample positions intact; audible bar accents are opt-in for review.

## 2026-12-20 - Beat-grid audition

- Compare exactly the same bounded, in-memory reference window with either
  tempo map. Mix clicks before playback, never via a GUI timer.
- Treat audition as temporary listening only. Changing selection, stopping
  or closing discards any pending playback; Apply still controls tempo edits.

## 2026-12-20 - Reviewed beat grid

- Fit actual source-local candidate events, not nominal BPM or cross-source
  shifts. Match the exact WAV identity and require a sample-locked trim.
- Choose the first source event and its project quarter explicitly. Retain
  fractional clock precision until the MIDI tempo field requires rounding.
- Apply as one guarded edit, preserving meter and absolute audio placement.

## 2026-12-20 - Clip timebases

- Store absolute placement as a sample and reference rate, not floating-point
  seconds or a tempo-dependent tick. Keep beat-based placement as the default.
- Derive the display tick from the current tempo map; render, preflight and
  linked fades use the actual sample coordinate, including at other rates.

## 2026-12-20 - Offline sample-rate conversion

- Derive every phase from the existing clip-relative integer render clock.
  Never let block boundaries or section offsets alter the conversion.
- Keep trim boundaries isolated, cache bounded sinc kernels, and bypass the
  filter entirely for matching rates and the legacy preview path.

## 2026-12-20 - High-resolution audio inputs

- Store source encoding only when not legacy PCM16, retain original bytes,
  and decode to the mixer's common units without quantizing to PCM16.
- The authored-clip reader is separate from captured/generated takes and dry
  instrument prints, which keep their PCM16 contracts.

## 2026-12-20 - High-resolution stereo delivery

- Quantize only at the stereo master output, not by transcoding the existing
  PCM16 export. Keep float over-range samples and report the pre-output peak.
- Keep the audition, instrument caches, source import and spatial formats separate.

## 2026-12-20 - Render readiness

- Read-only checks use the renderer's audible track selection and sample clock.
- Keep readiness separate from executing plugins, probing hardware or claiming
  successful exports; expose dependency and filesystem checks with their limits.

## 2026-12-20 - Audio clip editing

- Link crossfades by clip identity on the same track. Evaluate the current
  overlap on the output clock rather than baking fades into source WAVs.
- Split only outside existing fades. Both halves retain the source identity,
  gain and provenance, as a single reversible edit.

## 2026-12-20 - Mix stems increment

- Capture contributors before the final PCM conversion, not by soloing and
  re-rendering tracks. A shared bus or aux return is printed only once.
- Give every stem and reference the same frame window. Preserve stateful
  pre-roll on section export and keep float headroom independent of the
  PCM16 reference. Publish the manifest last to identify a complete set.

## 2026-12-19 — Spatial audio increment

Native offline spatial audio is integrated before the master stereo sum.
Preserve separate objects, exact tempo mapping and the old stereo path. Do
not label generic ADM or the Cartesian candidate as Dolby Atmos: licensed
creation/encoding and independent profile qualification are explicit gates.
The new formats and authoring limitations are documented in docs/spatial-audio.md.

## 2026-12-19 — Offline arrangement increment

- User merged the MIDI/VST3 development work at `ce934e96761fcaa94a2cbaadce9d608a3bc79075`.
- Keep PCM source identity and source-frame edits in additive schema-1 records.
  A clip start follows PPQ; its audio duration does not stretch with tempo.
- Extend the existing mixer rather than creating a parallel timeline or render path.
  Audio clip presentation data is additive; graphical editing requires a verified
  shared-timeline build. Use Stemlab for inferred audio analysis.

## 2026-12-19 — First implementation milestones

- Kieran created `kieransimkin/TuneMoves` and requested the first major milestones.
  Work starts from initial commit `424d69ad253c1adb42bf721984b1d6ed164747a0`
  on a development branch with a reviewable pull request.
- Develop the usable MIDI-to-SoundFont workflow before loading AI models: musical
  commands/undo, shared editing, preset assignment, cached rendering and export.
- Reusable timeline improvements belong in the canonical timeline repository.
  Consume its exact development package with provenance pending a public release.
- Retain schema 1 and the original reports. Record working behavior separately
  from the remaining native Windows/VST and realtime qualification gates.

## 2026-12-19 — Initial foundation

- Kieran confirmed the final name TuneMoves, following the DanceMoves naming pattern.
- The requested deliverable is a ZIP ready for an initial commit; no remote
  repository, public release, model download or hosted generation is implied.
- Keep all hosted services behind FlowProviders, all music analysis in Stemlab,
  and all timelines in the existing react-timeline-sequence package.
- Preserve all three research/planning documents unchanged. Record source/version
  updates separately, including FlowProviders 0.2.0 replacing the earlier observed
  text-only 0.1.0 interface.
- Use the actual published timeline 0.8.1; source 0.8.2 is not a release.
- Carry forward the verified Potbot/VibeFlow storage, Git, CI and test-isolation
  fixes. Potbot's application-specific WSL/Xpra/sandbox setup stays in Potbot.
- Use GPL-3.0-only, matching RasterMoves and VibeFlow, and keep native plugin/model
  licensing decisions explicit as implementations are added.
- Prioritize a reliable MIDI/project foundation and the first real instrument
  workflow before broad model integrations. This snapshot is not a completed DAW.

## 2027-01-01 — Gobshite speech research handoff

The maintainer confirmed the actual synthesis consumer is TuneMoves, not
SonicMoves. Gobshite retains collection, review, qualification and export;
StemLab provides audio analysis; synthesis training belongs in TuneMoves.
Preserve historical export wire identifiers for interoperability. Add the
private research-clip consumer first; training and live end-to-end
qualification are separate milestones.

## 2027-01-01 - Speech dataset split planning

- Use TuneMoves for synthesis training; Gobshite retains corpus ownership and
  live review/rights revalidation. Preserve historical wire schema names.
- Plan a single export by connected source/speaker components, not random clips;
  keep all transitive identity links together and leave fewer than three
  components unassigned. Approximate split ratios refer to component counts.
- Keep the plan reference-only and private. Do not copy audio, infer phonetic
  verification, claim cross-export independence or authorize training from a
  cached plan. Revalidate the original registry whenever loading a clip.

## 2027-01-01 - Native-clock speech example preparation

- Reuse the existing offline Blackman-sinc resampler, preserve native PCM and
  original annotation clock, and keep output-clock annotations separate.
- Round exact rational boundaries to nearest frame (ties up); withhold a
  collapsed derived interval view rather than inventing duration. Corrected
  final text remains separate from staged phonetic annotations.
- Recompute the exact pinned split plan and revalidate current rights during
  access and after conversion. A prepared example is private in-memory data,
  not a persistent dataset, rights lease or training authorization.

## 2027-01-01 - Bounded research batches

- Recompute one pinned plan per batch; permit explicit unique members of
  one split only. Check each selected native WAV and PCM independently and
  revalidate the complete source registry before and after preparation.
- Return no partial batch; maintain exact single-example conversion and
  receipts. Keep canonical reference manifest bytes separate from private
  PCM/transcripts; persistent cache/materialization is a later increment.

## 2027-01-01 - Private preprocessing cache

- Persistent derivative storage requires explicit private destination and
  retention configuration. Cache PCM and reference manifests only; reconstruct
  text and annotations from live-checked source. Never bypass native integrity
  or initial/final full registry checks on cache hits.
- Cap retention by grant expiry, never extend it on hits, and run explicit
  expiry and revocation purge. Logical quota and SQLite secure_delete do not
  imply physical storage bounds or secure erasure. Bump recipe identity when
  conversion changes; do not claim training authority from cached results.

## 2027-01-01 - Regional speech architecture

- Select VITS as first local experimental baseline; retain Qwen3-TTS 0.6B
  as comparison, and FastSpeech 2 plus HiFi-GAN for independently aligned
  duration experiments. Consult and pin upstream code before training.
- First text-byte control uses exact final transcript; no standard-English
  phonemization or old phonetic timings attached to corrected text. This is
  not stock checkpoint embedding compatibility. Compare accent-aware text
  frontends separately and qualify shared regional conditioning without
  binding region identity to an individual speaker.
- Preserve connected-component holdouts; do not allow an upstream random
  split. Real model, CUDA memory/finite-loss and actual registry gates remain
  open. Keep citations and decisions in dated research addenda.

## 2027-01-01 - Pinned VITS synthetic qualification

- Original MIT VITS revision 2e561ba58618d021b5b8323d3765880f7e0ecfdb is the
  first synthetic backend target. Verify exact source and native MAS identity;
  use a separately locked model runtime and modern mel/STFT adapter.
- The first bounded smoke uses deterministic duration prediction, two fixed
  analytic-fixture updates per network, finite gradient and alignment checks,
  bounded inference and temporary checkpoint reload. CPU first, then explicit
  CUDA:0; never treat fixture orchestration tests as real VITS qualification.

## 2027-01-01 - Actual VITS CPU qualification CI

- Use the dedicated synthetic CPU workflow to obtain actual upstream model
  evidence when local checkout DNS fails. Resolve and retain the exact
  dependency inventory per run; validate receipt consistency and inspect
  trusted workflow status/logs. Never promote from a fixture receipt or
  claim actual CPU/CUDA qualification solely from CI configuration.
