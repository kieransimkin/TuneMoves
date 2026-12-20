# Arrangement sections and exact stereo exports

Open **Edit > Arrangement sections** to name ranges such as Verse, Chorus or
Bridge. Enter start and end ticks. The start is inclusive; the end is
exclusive. Adjacent sections are allowed; overlapping sections are not.
Section changes are undoable and do not move any notes or audio. Save the
project normally to retain the section list.

Sections follow the project's tempo map and appear in a dedicated lane on
the same timeline as the rest of the arrangement. They can extend beyond
the current material while planning the song, but cannot be auditioned or
exported until the entire range is within the authored project duration.

- **Audio > Render for playback** renders the whole current score. Choose a
  section in the timeline's loop control to audition it against that render.
  Sections do not loop against an unaligned local audio file or an old
  project revision. Browser audio loop timing is for audition; it is not
  guaranteed to be gapless.
- **Audio > Export section WAV** saves just the selected range as stereo
  PCM16. It uses the existing mix, buses, fades and frozen instruments.
  Instruments still render from project time zero so earlier held notes and
  tails can carry into the section. The mixer writes only the requested
  output window, without an extra fade, normalization, or trailing audio.
  The render receipt records exact ticks and start/end sample positions.
  Spatial/ADM exports remain whole-project.

## CLI

```sh
tunemoves section-set song.tunemoves.json --name Chorus --start-tick 1920 --end-tick 3840 -o arranged.tunemoves.json
tunemoves section-list arranged.tunemoves.json
tunemoves render arranged.tunemoves.json chorus.wav --section SECTION_UUID
tunemoves section-remove arranged.tunemoves.json --id SECTION_UUID -o without-section.tunemoves.json
```

Use the UUID shown by `section-list` with `section-set --id` to update
an existing section. CLI section edits save new project files; the source
project and audio assets are unchanged. The separate render command uses
normal render destination and overwrite rules.
