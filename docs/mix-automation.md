# Mix automation

Open **Audio > Mix automation** and choose a curve:

| Target | Available curves |
| --- | --- |
| Audio or instrument track | Gain and stereo balance |
| Group or return bus | Gain and stereo balance |
| Existing pre/post send | Send gain |
| Stereo master | Gain before the master insert rack |

Enter a tick and value, or use **Add at section start** to place a point at a
named section. The third column shows its project time at the current tempo.
**Apply curve** replaces just that curve as one undoable edit. **Discard draft**
leaves the project unchanged. To clear a curve, remove its rows and apply.
Render for playback again to hear a new curve; this is offline automation,
not real-time fader recording.

## Inspect curves on the timeline

Choose an authored curve in **Mix automation** above the arrangement
timeline. The read-only lane uses the same time axis and zoom as notes and
clips. Use **Previous point** or **Next point** to inspect its exact tick,
project-sample time and authored value; Left/Right and Home/End work with
the point navigator focused. This changes the inspected point, not the
playhead or score.

In the Windows desktop, click **Edit selected point…** to open the native
editor on that curve and exact authored tick. If two points share the
same rendered sample, the selected tick still identifies which row opens.
Opening the editor, discarding its draft or closing without applying
does not change the project. **Apply curve** commits one undoable edit
and refreshes the timeline. A stale selection or removed route does not
open another curve by accident. If the score changes while a draft is
open, discard the draft to reload before applying. Saved browser
snapshots remain read-only and do not offer the native editing buttons.

### Add a point from the timeline

Choose a master, track, bus or existing send target, even if it has no
points yet. Enter an exact **Point tick** or click **Use playhead** to
convert the current timeline position to the nearest score tick at the
authored tempo. Unaligned local audition audio does not provide a score
playhead. Tick entry still works without audio, and out-of-range requests
are rejected.

Click **Draft point…** to open the native editor. If the exact tick is
already in the curve, the editor opens that row without duplicating it.
A new draft starts from the current curve's value on the project sample
clock (gain is evaluated in linear amplitude and shown in dB). On an empty
curve, gain starts at 0 dB offset and balance at its existing base.
This avoids a sudden default offset; differences in sampling and floating
point mean it does not promise bit-identical audio. The draft is not a
project edit until you click **Apply curve**. Cancel leaves the score
untouched, and one Undo removes the applied change.

For gain, the line connects relative **linear-amplitude** values while the
navigator shows the authored **dB offsets**. Balance is plotted directly
on its left-to-right scale. The vertical view fits each curve; compare
numeric values rather than heights across curves. The graph is a local
automation preview on the project sample clock, not an audible measurement,
a meter or the combined gain of sends, effects and buses. Muted or disabled
routes stay inspectable. Solo state and other routing can also affect what
you hear. The loaded audio sets its own playback extent; points beyond it
can still be inspected. An automation-only passage is not audible without
authored audio or notes.

The same metadata appears in JSON from
`tunemoves timeline score.json -o view.json`. It contains only authored
points, project sample positions and display labels. The view includes
whole curves up to 256 curves and 16,384 points within the seven-day
workspace; it reports omitted curves without dropping individual points
or editing the score.

Gain points are dB offsets from the strip or send fader, or from the export
trim on the master. Balance points are absolute values from left (-1) to
right (+1); centre is 0. Before the first point the curve ramps from the base
setting at tick zero, unless a point exists at zero. After the last point it
holds the last value. Gain interpolates linearly in amplitude and balance
linearly in balance units between output sample positions. When two ticks round
to the same sample, the later tick wins. Tempo edits change the time of the
points without rewriting their musical ticks.

Both sends tap after track inserts. Pre bypasses track gain and balance;
post follows both. A return's automation is applied once, after its insert
rack, to the combined signal. Master gain feeds the master rack and is baked
into each contribution stem before the rack. Add the separate master-rack
difference stem at the original balance to reconstruct the reference master
when the rack is active. Section exports retain earlier effect history and
evaluate automation on the full project clock.

Existing projects keep the same defaults. Automation does not modify source
clips or dry instrument freeze files. Stereo automation is not translated into
spatial or ADM output; clear the stereo curves and routes before spatial export.

## Command JSON

Use **tunemoves edit** with the project revision and a command like:

```json
{
  "type": "set_mix_automation",
  "target": "master",
  "parameter": "gain",
  "points": [{"tick": 0, "value": -6}, {"tick": 1920, "value": 0}]
}
```

Track targets require a track ID, bus targets a bus ID, and send targets both.
Use the fields `track_id` and `bus_id`; master takes neither. Use
`parameter: "balance"` for tracks and buses only. Points must have unique,
increasing ticks; an empty array removes that curve. This command does not
replace routing, mute/solo, faders, inserts, or other curves.
