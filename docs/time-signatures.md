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
authored bar starts, including starts between quarter notes. It uses the same
reference WAV in both modes and does not assign a signature or detect a downbeat.

## Compound and additive grouping

In **Edit > Time signatures**, enter optional **Beat grouping** such as
`3+3` for two dotted-quarter beats in 6/8, or `2+2+3` for 7/8. Counts
are in written units and must add up to the numerator. Leave it blank to count
each written unit. A grouping can change at a new bar even if the signature
itself stays the same.

In **Review StemLab beat grid**, enable time-signature clicks and then
**Click authored groups instead of every written unit** to compare the feel over
the same WAV. Only bar starts get the stronger accent. To fit estimates to
group starts, choose an estimated downbeat and score bar, enable written-beat
fitting, then select **Use authored beat groups**. The anchor bar must already
have groups; following ungrouped bars count their written units. Only use this
fit if the estimated events represent the group pulse, not every subdivision.
Fitting does not infer grouping, change the authored meter, or move locked audio.

Grouping lives in the TuneMoves project. Standard MIDI time signatures do not
store arbitrary group patterns; MIDI export keeps the numeric signatures and
original MIDI click metadata, not the authored grouping. Keep the JSON for
a faithful round trip.

## CLI

Use the ordinary revision-checked edit workflow with a **set_meter_map**
command. Supply an ordered, complete list of signatures. For example, the
command object inside the edit request can be:

```json
{
  "type": "set_meter_map",
  "changes": [
    {"tick": 0, "numerator": 4, "denominator": 4},
    {"tick": 720, "numerator": 7, "denominator": 8, "groups": [2, 2, 3]}
  ]
}
```

The optional MIDI fields **clocks_per_click** and **notated_32nd_notes_per_beat**
default to 24 and 8. The desktop preserves these fields when editing existing
signatures. They are MIDI interchange metadata, not inputs to the meter audition.
