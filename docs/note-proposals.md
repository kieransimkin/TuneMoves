# Review MIDI note proposals

Open **Generate > Review MIDI note proposal**. Choose one non-frozen MIDI
track, one channel, a start tick and an end tick. Use the score's PPQ to convert
quarter notes to ticks (480 ticks per quarter note in a typical project).
The selection includes notes that start before the end and finish at or
before it. Notes that cross either boundary cannot be edited by the proposal.

## Work locally or bring your own model

- Enter a transpose, velocity offset, or quantize grid and click **Preview
  local changes**. Quantization moves starts to the nearest grid relative to
  the selection start, keeping note durations. No model is called.
- To work with a model, click **Copy model prompt**, add your musical
  direction, and submit it yourself to a model you trust. Or export the
  context JSON. The context contains selected notes, channel, clock
  resolution, and an opaque revision pin, not lyrics, file paths, media,
  plug-in state, or the rest of the score. TuneMoves does not send it anywhere.
- Save the answer as raw JSON and use **Open proposal JSON** while the
  same track, channel and tick range are selected. A proposal can add,
  change, or remove notes, but it cannot change tempo, tracks, instruments,
  controllers or files. The limits are 256 context notes and 64 operations.
- Check the before/after list, including pitch, timing and velocities.
  **Save audition project** saves a new, separate score you can open and
  render for playback without touching the original. **Apply reviewed
  notes** makes one undoable edit in the original score. A score change
  invalidates an older context even if the proposed notes seem unchanged.

A proposal has exactly three top-level fields. Copy the pin from the exported
context. Replace the note ID, pitch, and tick values with values valid for
the chosen region:

```json
{
  "schema": "tunemoves.note-proposal.v1",
  "pin": "COPY_THE_CONTEXT_PIN",
  "operations": [
    {"op": "change", "id": "note:0:1", "set": {"pitch": 62}},
    {"op": "add", "note": {"pitch": 67, "start_tick": 480, "end_tick": 720, "velocity": 85}}
  ]
}
```

Use `{"op":"remove","id":"note:0:1"}` to remove one existing note.
The channel stays fixed. Changes that would re-pair existing MIDI note
releases are rejected instead of being silently rewritten. Ambiguous
same-pitch nesting is not supported. Invalid plans do not apply partially.
The preview describes the resulting MIDI, not predicted synth output.

## CLI

Use track UUIDs from `tunemoves show`. The CLI uses one-based MIDI channels.
Preview first and pass the exact review fingerprint when saving the edited
copy. Never overwrite the original project.

```sh
tunemoves note-context song.tunemoves.json --track TRACK_ID --channel 1 --start-tick 0 --end-tick 1920 -o context.json
tunemoves note-preview song.tunemoves.json context.json proposal.json
tunemoves note-apply song.tunemoves.json context.json proposal.json --review-sha REVIEW_SHA -o edited.tunemoves.json
```
