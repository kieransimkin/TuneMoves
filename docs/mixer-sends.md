# Auxiliary sends and shared stereo returns

1. Open **Audio > Stereo mixer** and add a bus, for example **Shared delay**.
   Leave each track routed to the stereo master or its normal group.
2. Open **Audio > Track / bus inserts**, choose the return bus and add a
   delay. Try a wet proportion of **1.0**: the tracks already have a dry
   path, so a fully wet return will not duplicate their dry signal.
3. Open **Audio > Track sends**, pick a track, add a send to the bus, and set
   its tap and level. Repeat on any other track sharing that effect.
   **Apply sends** commits one undoable edit. Render for playback or export
   the stereo WAV.

Both taps are after the track's inserts. **Pre** bypasses the main track's
fader and balance; **Post** follows both, including their automation curves.
See [Mix automation](mix-automation.md) for editing all send and bus curves.
You can also automate each send's level with tick-anchored dB offsets.
Mute and solo act on the track before either tap. Muting a bus silences only
that bus; a muted main bus does not cut a track's send to a different,
unmuted return. An unused or muted return has no dry path by itself.

The return sums its incoming signals, runs its bus rack once, then applies
its own return level and automation before sending to the master. There
are no bus-to-bus sends or feedback loops. Each track can have up to eight
sends, with distinct destinations other than its main output bus. Disable
a send to keep the settings; remove it before deleting the destination.

Effects and sends stay out of frozen instrument WAVs. Section exports
include earlier echo history without adding an extra tail to the selection.
The normal full-render tail setting controls how much decay is kept at the
end. Sends are offline stereo only: active sends cannot be exported through
the spatial/ADM or legacy single-SoundFont render paths.

## Command JSON

Use `tunemoves edit` with the existing track UUID and a return bus UUID:

```json
{
  "type": "set_track_strip",
  "track_id": "TRACK_UUID",
  "strip": {
    "bus_id": null,
    "balance": 0,
    "keyframes": [],
    "sends": [{
      "bus_id": "RETURN_UUID",
      "gain_db": -12,
      "tap": "post",
      "enabled": true,
      "keyframes": [{"tick": 960, "gain_db": 3}]
    }]
  }
}
```

Include the desired main routing, balance and track automation when replacing
a strip. A strip edit that omits `sends` retains the previous sends;
`"sends":[]` removes them all. If changing an output bus to a current send
destination, remove that send or change both settings in the same edit.
