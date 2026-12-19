# Dated decisions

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
