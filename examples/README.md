# Original examples

- `first-sketch.tunemoves.json` is an original eight-bar MIDI composition with
  two tracks and a tempo change. It contains no external audio or model output.
- `first-sketch.mid` is its Type 1 MIDI export.
- `first-sketch.timeline.json` is the display snapshot consumed by the shared UI.
- `compose.py` shows the small authored-note API. Run
  `uv run --locked python examples/compose.py projects/my-phrase.tunemoves.json`.

The project JSON is the editable source; the timeline JSON is a read-only view.
Key-down note durations do not include pedal sustain or pitch modulation. Render
the full project MIDI through an actual instrument for those performance controls.

Example identities are stable so source archives remain reproducible. Newly
created user projects receive their own UUIDs.
