# Time signatures

Open **Edit > Time signatures** to stage meter changes. Select a row to edit it
or choose **New change**. Enter its absolute score tick and time signature,
choose **Stage change**, then **Apply meter map** to commit all staged changes
as one undoable edit. Cancel discards staged changes. The first signature must
stay at tick zero, and no two changes can share a tick.

A change starts a new bar. If it lands in the middle of an existing bar, the
short previous bar still counts once. For example, at 480 PPQ, a 7/8 change at
tick 720 starts bar 2 after a shortened first bar. Meter does not change quarter
tempo, MIDI note ticks, section ticks, or WAV placement. MIDI export writes the
edited signatures; imported source MIDI and unaffected events are retained.

StemLab beat-grid review displays the bar and beat of the chosen project
quarter. Its optional meter audition plays the notated beat unit and accents
authored bar starts, including starts between quarter notes. In 6/8 it clicks
each eighth, not a guessed dotted-quarter grouping. It uses the same reference
WAV in both modes and does not assign a signature or detect a downbeat.

## CLI

Use the ordinary revision-checked edit workflow with a **set_meter_map**
command. Supply an ordered, complete list of signatures. For example, the
command object inside the edit request can be:

```json
{
  "type": "set_meter_map",
  "changes": [
    {"tick": 0, "numerator": 4, "denominator": 4},
    {"tick": 720, "numerator": 7, "denominator": 8}
  ]
}
```

The optional MIDI fields **clocks_per_click** and **notated_32nd_notes_per_beat**
default to 24 and 8. The desktop preserves these fields when editing existing
signatures. They are MIDI interchange metadata, not inputs to the meter audition.
