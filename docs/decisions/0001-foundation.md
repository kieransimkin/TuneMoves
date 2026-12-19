# ADR 0001: repository foundation and integration ownership

- **Date:** 19 December 2026
- **Status:** accepted for the initial scaffold
- **Product:** TuneMoves
- **Package/command:** `tunemoves`

## Context

TuneMoves combines editable musical composition, MIDI, instruments, recorded audio
and generated takes. It belongs to the DanceFlow ecosystem. The initial commit
must be usable as a development foundation and preserve the full research without
claiming to implement the complete production plan.

## Decisions

1. Use Python 3.12+ for the application/core and ordinary packaging. Keep model
   environments separate when their dependencies require another interpreter.
2. Use a versioned, validated JSON project first. Preserve raw MIDI events and
   explicit tick/tempo information. Introduce richer asset/database storage through
   defined migrations rather than changing existing data silently.
3. Route every external hosted operation through FlowProviders. Adopt its 0.2.0
   universal interface; extend that repository for missing vendor behavior.
4. Use Stemlab for all musical/audio analysis. Keep source identity, timing,
   confidence and estimated-versus-authored provenance visible.
5. Reuse `react-timeline-sequence` for every timeline. Generic editor and native
   transport extensions belong in that repository; TuneMoves owns project
   semantics and commands.
6. Run Windows instruments natively. Use supervised local workers for plugin
   isolation and keep a future low-latency engine independent of UI/inference.
7. Distribute TuneMoves code under **GPL-3.0-only**, consistent with the selected
   RasterMoves/VibeFlow convention. The root LICENSE is authoritative. Optional
   dependencies, model weights, plugins and sample banks retain their own terms.
8. Carry forward repository hygiene and temporary-storage fixes learned in Potbot
   and the shared tools. Do not copy Potbot-specific operator/sandbox provisioning
   into an audio application without an actual architectural need.
9. Keep the three research reports unchanged, add dated implementation updates,
   and record their checksums. Research capabilities remain planned until tested.

## Consequences

The core and CLI can be developed without downloading model weights or installing
commercial instruments. Provider and analysis updates benefit existing DanceFlow
consumers. A shared timeline preview is possible before composition interactions
are complete, but it cannot be described as the finished editor.

GPL licensing does not make noncommercial model weights suitable for every use or
permit bundling proprietary sample libraries. JUCE, DawDreamer, Pedalboard and
other potential hosts still require an explicit dependency/distribution review at
the integration milestone. No particular native engine is bundled by this ADR.

## Sources

- [Full development plan](../planning/All-in-One-Music-Tool-Development-Plan-2026-12-19.md)
- [Dated implementation addendum](../planning/2026-12-19-implementation-addendum.md)
- [Repository conventions](../repository-conventions.md)
- [FlowProviders](https://github.com/kieransimkin/FlowProviders)
- [Stemlab](https://github.com/kieransimkin/Stemlab)
- [Shared timeline](https://github.com/kieransimkin/react-timeline-sequence)
