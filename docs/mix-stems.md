# Export aligned mix stems

Use **Audio > Export mix stems**. Pick the full mix or a named arrangement
section, choose an existing parent directory, and give the output folder a
new name. Or run:

    tunemoves export-stems score.tunemoves.json ./mix-stems
    tunemoves export-stems score.tunemoves.json ./chorus-stems --section SECTION_UUID

The folder contains:

- One stereo 32-bit float WAV per audible track routed directly to the
  master, and one per audible group or shared return bus. Tracks grouped
  into a bus are **not** duplicated as separate stems. Muted/unsoloed
  inputs follow the same rules as the stereo mix; independent sends can
  still feed an audible return when the main group is muted.
- A 16-bit stereo reference master from the same pass. The float files
  include inserts, balance, automation, sends, returns and master gain.
  They are not individually normalized or clipped. Import the stems at the
  same position and sum them at unity without the reference playing. Rounding
  in the float files can cause tiny differences; sum in float and clip only
  at the final PCM conversion if the reference clipped.
- A final mix-stems.json manifest with the shared sample clock, section
  start offset, routing identities, frame count, and SHA-256 of each WAV.

Full export includes the regular render tail (two seconds by default, or
configure --tail). Section export uses the exact authored sample range,
including earlier stateful effects that ring into it, but adds no tail
after the cut. The folder is never overwritten. If publication is interrupted
and the manifest is absent, the folder is incomplete; use a different folder
for a retry. The limit is 128 paths and standard RIFF WAV size per file.
For VibeFlow only the verified reference master is announced, not each stem.

Desktop stem exports use [band-limited conversion](audio-resampling.md) where
clip rates differ. The CLI retains linear unless given --resampler bandlimited.

This is a post-mixer stereo handoff, not dry multitrack export, a project
bundle or spatial/ADM interchange. No settings in the score are changed.
