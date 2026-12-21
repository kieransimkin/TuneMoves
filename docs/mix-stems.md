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


## Verify a handoff folder

Choose **Audio → Verify mix stem folder…** or run:

```
tunemoves verify-stems path/to/exported-folder
```

The check is read-only, runs in the background in the desktop, and does
not need the score, instruments, network or a DAW. Select the unmodified
TuneMoves export folder: it must contain its manifest, reference WAV and
only the listed stem WAVs. A missing file, unexpected entry, linked file,
wrong format or nonmatching SHA-256 causes verification to fail. A full
mix starts at sample zero; a section reports its original half-open sample
range. Each WAV must match the exact rate, stereo channels and length
described by that manifest.

The checker also sums the float stems at their original balance, including
the master-rack delta when present, then clips and rounds to PCM16 the
same way as the reference export. It reports the largest difference in
PCM16 steps and the number of differing channel samples, independently of
file integrity. Float precision may produce one-step differences. CLI
returns 0 for verified files and reconstruction within one step; it
returns 2 for a verification error or a larger measured difference. A
bundle can match its hashes yet fail the reconstruction check. Matching
hashes establish consistency with this manifest, not who created it.


## Pack a portable stem handoff

Use **Audio → Pack mix stem ZIP…**, or
`tunemoves pack-stems exported-folder /path/to/review.zip`. Choose a new
ZIP filename outside the source folder. TuneMoves checks the original
folder, copies the exact manifest, reference and listed stems into a
standard uncompressed ZIP, then checks that staged ZIP before publishing
it. It only packs when the reconstructed PCM16 mix is within one step of
the reference. Cancel or a failed check does not leave a partial output.
No source files are changed, and no package is uploaded.

Use **Audio → Verify mix stem ZIP…** or `tunemoves verify-stems review.zip`
to check the archive directly without extracting it. The members are flat
plain files: standard ZIP tools can extract them for DAW import. The export
supports ZIP64 and a 64 GiB payload limit; TuneMoves verification expects
the original uncompressed package, without added names, directories,
links or encryption. Results identify the exact manifest digest and measured
reconstruction difference; they do not establish authorship or authenticity.


## Restore a stem handoff to a new folder

Choose **Audio → Restore mix stem ZIP…**, or run:

```
tunemoves restore-stems review.zip /path/to/new-folder
```

TuneMoves checks the archive before copying any members, then checks the
staged folder's manifest, WAV bytes and PCM reconstruction again. Only the
listed plain files are written. The destination must be a new name under an
existing ordinary directory. The ZIP and the open score are unchanged.
Nothing is imported into the score automatically.

Windows hands over the checked folder with a same-filesystem,
no-overwrite rename. On POSIX the destination is reserved exclusively and
the manifest is published last, so the folder name can briefly be visible
before handoff is complete. Cancellation is accepted before this short
publication step; an interrupted write without a manifest is not a
verified folder. Existing files or folders are never overwritten.


## Create a separate editable stem project

From a verified handoff folder, choose **Audio → Create editable stem
project…**. For a ZIP, first use **Restore mix stem ZIP…**. Preview the
route labels and the placement, then save a new project outside the
handoff folder. The currently open score and the source audio are unchanged.

```
tunemoves stem-project restored-folder --preview
tunemoves stem-project restored-folder --output editable.tunemoves.json
```

Each direct track and bus contribution becomes one editable stereo audio
track, with one source-linked clip at unity gain and no added processing.
The source WAVs stay where they are; the new project links them by absolute
path and verified identity. The tracks share the original sample rate,
length, and sample-locked offset. To start a section at sample zero
instead, select that option in the desktop or add `--start-at-zero` to
both CLI commands. The original score's tempo map, instruments, routing
and automation aren't in the stem handoff and are not recreated.

The reference master is never imported. If the archive included a
master-rack delta, that delta is also excluded: editable tracks are
pre-rack contributions and are not expected to reproduce the reference
master until separately remastered. The verified handoff remains available
for comparison. No playback or automatic project switch occurs.
