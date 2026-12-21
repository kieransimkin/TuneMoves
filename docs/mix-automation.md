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
not real-time fader recording or an automation lane on the timeline.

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
