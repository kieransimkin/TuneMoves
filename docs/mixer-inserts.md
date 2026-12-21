# Stereo insert racks

Open **Audio > Track / bus inserts**. Choose a track or a group bus, then
add an effect or choose an existing row. Use **Add insert** or **Update
insert** to stage the settings. Use **Move up/down** to change the signal
order; untick **Enabled** to bypass an effect without losing its settings.
**Apply rack** makes one undoable project edit. Use **Render for playback**
or export stereo WAV to hear it; the rack is not live monitoring.

| Insert | Controls |
| --- | --- |
| Utility gain | -48 to +18 dB |
| Low-pass / high-pass | First-order filter, cutoff in Hz; must be below half the output sample rate |
| Stereo delay | 1-2,000 ms, -0.90 to +0.90 feedback, and a 0-1 wet proportion |
| Stereo compressor | Threshold, ratio, attack, release, soft knee and makeup gain |
| Sample-peak limiter | Ceiling and release, with instantaneous peak control |

The compressor and limiter derive a common gain from the louder stereo
channel, so they do not pull the stereo image around. The compressor's
attack can let the first transient through. The limiter has no look-ahead
and controls **sample peaks**, not intersample true peaks. The ceiling
applies at that rack stage; downstream faders, inserts and summing can raise
the level again. Leave headroom rather than treating it as a guarantee about
the delivery master.

A render receipt lists peak gain reduction per active dynamics stage, before
makeup gain, using zero-based rack indexes. For a section render the figures
include any preceding signal processed to establish effect state. Audio in the
exported section matches the same slice of a full render.

A track is processed before its track gain, balance and group assignment.
A group bus sums its tracks, processes its inserts, then applies its bus gain.
The master receives those results in floating point; only the final WAV clips
and quantizes to PCM. The delay channels do not cross-feed. Available release
tail is bounded by the existing render tail setting; longer echoes may need a
longer full-render tail. Section export processes earlier effect history
before the cut, but writes only the selected samples and adds no tail.

Racks apply to audio clips, live-rendered instruments and dry frozen
instrument prints during offline export. Freeze and thaw do not bake in or
remove the effects. Original WAVs and instrument caches stay dry. Disabled
effects do not process samples. This does not add external VST effects, sends,
effect-parameter automation, realtime FX, or spatial/ADM processing of active
insert racks.

## Master rack

Open **Audio > Master inserts** to process the full stereo mix. The render's
master gain is an input trim to the rack. The final rack output goes straight
to the WAV encoder, so a limiter placed last controls the finished sample
peaks. It still does not measure intersample true peaks. Master inserts apply
to stereo preview and export, including section exports. Bypass them before
using spatial or ADM output.

A mix-stem export with an active master rack preserves the separate track and
bus contributions before that rack, after its input trim. It also exports
**Master rack difference**, the signed difference between the processed and
unprocessed sum. Add it to the stems at their original balance to reconstruct
the reference master before PCM clipping (subject to float precision). Do
not use the difference stem when rebalancing. A compressor or limiter reacts
to the combined signal, so the old difference no longer applies.

## Command JSON

Use `tunemoves edit` with a command JSON file. The insert list is ordered:

```json
{"type":"set_track_strip","track_id":"TRACK_UUID","strip":{"inserts":[
  {"kind":"highpass","hz":120},
  {"kind":"delay","ms":250,"feedback":0.25,"wet":0.2}
]}}
```

Include the existing track routing, balance and automation when replacing a
strip. Older strip edits that omit `inserts` retain the rack; send
`"inserts":[]` to clear it. To edit a bus, use
`{"type":"set_mix_bus","bus_id":"BUS_UUID","changes":{"inserts":[]}}`.
To replace the master rack, use `{"type":"set_master_inserts","inserts":[]}`
with an ordered list of effects. An empty list clears the rack.
