# TuneMoves workspace preview

This is the optional React/TypeScript workspace embedded by the PySide6 desktop
shell. It imports the **published `react-timeline-sequence` 0.8.1** package. The
source repository's later 0.8.2 version is not substituted for an unpublished npm
release.

```sh
npm ci
npm run dev
```

Use Node 24+. The development server binds to loopback. Build the packaged desktop
assets from the repository root with:

```sh
python scripts/build_ui.py
```

The build helper installs the exact lockfile, typechecks, builds and stages assets
and dependency licences in `src/tunemoves/web/`. The browser UI calls no hosted
service. Files selected for audition use temporary object URLs and are not
uploaded. Object URLs are revoked on replacement and unload.

## Scope

- Read-only MIDI note lanes, timeline grid and the shared component's zoom/pan.
- Validated version-1 display snapshots supplied through
  `window.tunemovesLoadProject(snapshot)` or opened as JSON.
- Original demo notes for standalone development; no third-party audio samples.
- Optional audition of an explicitly selected local audio file through the shared
  transport. Selection does not synchronize, synthesize or save that audio.

A timeline snapshot is not a complete saved musical project. Note editing,
instrument assignment, MIDI synthesis and a native live transport remain planned.
Desktop project saves and MIDI import/export use the Python core via native menu
actions. There is no second custom timeline implementation or provider API in the
frontend.
