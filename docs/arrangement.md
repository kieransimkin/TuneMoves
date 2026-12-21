# Offline audio arrangement (development increment)

TuneMoves now mixes authored audio clips with assigned MIDI instruments in the
same offline master. Audio clips appear in the shared desktop timeline; the
Audio clip panel edits positions and source ranges without exposing source
paths in the timeline snapshot.

## Import and render

Use **File > Import audio WAV** in the desktop, or the CLI below. Import adds
one undoable audio track at project start. Sources can be mono or stereo
**16-bit PCM, 24-bit PCM or 32-bit float WAV**. The importer reads the
source header and verifies its content SHA-256; the saved project references an
absolute path rather than copying or embedding the recording. Keep the source
files alongside your project and back them up independently. Relink when moving
between machines. This is not a Stemlab analysis operation: there is no inferred
tempo, beat, waveform or pitch data. All source files remain read-only to this
workflow, and project saves, MIDI export and WAV export reject source destinations.

```powershell
uv run --no-sync tunemoves new song.tunemoves.json
uv run --no-sync tunemoves import-audio song.tunemoves.json drums.wav --output arranged.tunemoves.json
uv run --no-sync tunemoves show arranged.tunemoves.json
uv run --no-sync tunemoves render arranged.tunemoves.json master.wav --tail 0
```

Omit `--track` to create an audio track. Use `--track TRACK_UUID` to add a clip to
an existing empty/audio track. `--start-tick 480` places its start at quarter-note
beat 1 (when PPQ is 480); zero is the project origin. A track is either MIDI or
an audio clip track; add a separate track rather than overwriting an instrument
or MIDI performance. `show` reports asset/clip UUIDs, source-frame intervals and
track settings. Clips follow the tempo map by default or can be
[locked to an absolute sample](clip-timebases.md). A recording's source
length remains in seconds and **does not time-stretch** on
tempo changes. A sample-rate conversion changes playback sampling, not pitch or
musical tempo.

### Edit a take in the desktop timeline

Choose its **Active track**, then select the take in the **Audio clip** panel.
Set its start in quarter-note beats; the source in/out and fades use sample
frames at the rate shown. The source-out position is exclusive. Changing the
trim never moves the start or rewrites the WAV. **Apply clip** makes one
undoable edit; **Remove clip** removes only the timeline reference. Render for
playback again after editing. On the timeline, drag the clip body to move it or
drag either edge to trim or restore source samples. The left edge also moves
the start so the far edge stays in place to within score-tick precision.
Trims that would overlap the fades shorten them proportionally. Use arrow keys
on a focused body or edge for small moves (Shift for fine moves), or press
Escape while dragging to discard the preview. A drag commits one undo step
on release. Use **Add audio track** to make a destination, then drag the clip
body onto the highlighted audio lane. Dragging horizontally in the same gesture
also updates the start. MIDI lanes are not valid destinations. To move without
changing start time, use **Destination audio track** and **Move clip to track**
in the inspector. The original clip identity, source WAV and generated-take
provenance travel with the clip. Track-level mixer settings belong to the
destination; clip gain, trim and fades stay with the clip.

### Duplicate a section across tracks

Choose **Edit > Arrangement sections**, select a saved section, and click
**Duplicate contents…**. Enter an empty destination start tick and a new
section name. The default is at the end of the arrangement. Complete MIDI
notes and audio clips are copied onto their existing tracks; the new section
is the same length in ticks. The source, WAVs, and all project tempo,
meter, routing, and automation remain unchanged. Undo removes the copied
events, clips and section together.

The start is inclusive and the end exclusive. A complete MIDI note may
release on the end boundary. Notes that cross either source boundary,
unpaired MIDI that would make the edit ambiguous, audio that straddles
a source boundary, or a crossfade linking to a clip outside the source
are rejected. The destination must not overlap any named section or
contain notes, MIDI channel messages or audio clips, even on muted tracks.
Existing section metadata and content are not shifted or overwritten.
Thaw an instrument track before duplicating any of its MIDI notes.

A MIDI-only passage retains offsets in ticks and takes on the destination's
tempo. Audio copies require the same local stepped tempo pattern (in ticks)
over both ranges. Beat-locked clips retain their tick offsets; sample-locked
clips retain their offsets from the section start on the project sample
clock, with anchors stored at the project sample rate. If a beat-locked
copy would round to a different relative sample or cross a rendered
boundary, the edit is rejected rather than shifting the clip. Audio is not
stretched, resampled, or copied on disk. Linked crossfades inside the range
are remapped to the new clip IDs. MIDI controls are left behind by default;
see [Transfer MIDI controller gestures](#transfer-midi-controller-gestures)
for the opt-in. MIDI program changes and mixer automation are not copied.
Audio renders can differ at the destination because
surrounding musical context, global automation and effect tails stay put.

To make a separate edited project from the CLI, run:

```powershell
tunemoves section-duplicate score.json --id SECTION_UUID --start-tick 7680 --name "Chorus repeat" -o repeated.json
```

For a command file with more edits, use
`tunemoves edit score.json --commands duplicate.json --output repeated.json`:

```json
{
  "type": "duplicate_section",
  "section_id": "11111111-1111-4111-8111-111111111111",
  "start_tick": 7680,
  "name": "Chorus repeat"
}
```

Use the section ID from `tunemoves show`; the example ID is a placeholder.
An optional fresh `new_section_id` UUID makes the new section addressable
from subsequent commands in the same file.

### Move a section across tracks

Choose **Edit > Arrangement sections**, select a named section, and click
**Move contents…**. Enter the start tick of a clear, non-overlapping range.
The named section, complete MIDI notes, and audio clips move as one undoable
edit. The section keeps its ID, name and tick length; clips keep their IDs,
source references, trim, fades, and crossfade links. The source range is
vacated, not replaced with duplicates. This is not a ripple edit: no other
notes, clips or section markers are moved, and nothing on disk is rewritten.

The same boundary and clear destination checks as duplication apply.
The end is exclusive, but a note can release on the end boundary. A move
also rejects non-note MIDI messages in the source range rather than
stranding them. To move eligible MIDI controls as part of the same edit,
use [Transfer MIDI controller gestures](#transfer-midi-controller-gestures).
Program changes and SysEx are never transferred. A containing or straddling audio clip, or a link
to a clip outside the section, is not moved. Use the marker editor if you
only want to change the section range without moving contents.

MIDI notes keep their tick offsets and follow the destination tempo.
For audio, the two ranges must have matching local tempo patterns.
Beat-locked clips keep their tick offsets. Sample-locked clips keep their
original clock rate, translating the anchor by the exact elapsed time
between section starts. If that translation is not a whole number of
samples on the original anchor clock, or would change rendered offsets
on the project's sample clock, the move is rejected. Trim and clip fades
travel with the clip. Track, send, bus, master and spatial automation
are authored at absolute score ticks and stay where they are. TuneMoves
does not currently store section-relative automation. Tempo and meter are
not moved, and effect tails still depend on surrounding material.

To save the edit to a new project:

```powershell
tunemoves section-move score.json --id SECTION_UUID --start-tick 7680 -o moved.json
```

For an edit command file, use
`{"type":"move_section_contents","section_id":"...","start_tick":7680}`.
Get the section UUID from `tunemoves section-list score.json`.

### Transfer MIDI controller gestures

Enable **Transfer MIDI controller gestures when copying or moving** in
**Edit > Arrangement sections**, then use **Duplicate contents…** or
**Move contents…**. This includes closed MIDI gestures alongside notes and
clips, preserving their original order where a control and a note share
the same tick. One Undo restores the entire edit. The option defaults off.

Supported messages are pitch bend, channel pressure, and common 7-bit
CCs: 1, 2, 4, 7, 8, 10, 11, 12, 13, 70–79 and 91–95. Pedals, bank/program,
SysEx, high-resolution companions, RPN/NRPN and channel-mode messages are
not transferred. An unsupported message inside the source rejects the
entire opted-in transfer, rather than moving only part of the MIDI.

For each transferred channel/control on its track, explicitly author
the same starting value **before** both sections. The last in-range
message must restore that value before the source's exclusive end. For
example, a pitch rise can transfer if bend is explicitly neutral before
both sections and returns to neutral inside the source before it ends.
No default instrument state is guessed, and a reset or program change can
invalidate earlier values until they are explicitly set again. Shared
controller writes or conflicting channel-state resets on other tracks
make the edit unsafe. Another track's notes alone do not make a control
ambiguous. The destination must still be clear. Transfer is limited to
16,384 controller messages per section.

For CLI section copies or moves, add `--include-controls` and save to a new
project. For command JSON, add `"include_controls": true` to the
`duplicate_section` or `move_section_contents` command. Clearing a section
still leaves controllers in place. Automation, tempo, meter and source
media are not altered. The boundary checks preserve authored channel state,
not an identical sounding render on every instrument.

### Clear a section across tracks

Choose **Edit > Arrangement sections**, select a named section, and click
**Clear contents…**. Review the note and clip counts, with per-track details
including crossfades. Choose **Clear, keep marker** or **Clear and remove
marker**. Undo restores the contents, links and marker together. Cancel
makes no project change. **Remove section** remains the separate
marker-only action.

Clear removes complete MIDI notes and audio clips on every track,
including muted tracks. The start is inclusive and the end exclusive:
a note started inside may release exactly at the end; a note beginning
there stays put. A straddling note or clip, a crossfade linked outside the
section, or an unsafe unpaired MIDI message blocks the entire edit.
If affected notes belong to a frozen instrument, thaw it first. This tool
does not split notes or clips.

WAV files and their project asset registrations are kept, even when the
last clip using a WAV is cleared. No timeline ripple occurs. MIDI program
changes, controller events, and absolute automation stay where they are,
so effect tails or other tracks can still be heard in the range.

Get the section ID with `tunemoves section-list score.json`, then preview
without writing anything and save to a new project when ready:

```powershell
tunemoves section-clear score.json --id SECTION_UUID --preview
tunemoves section-clear score.json --id SECTION_UUID -o cleared.json
```

Use `--remove-marker` in both calls if you want the marker removed, and
optionally pass the preview's revision as `--expected-revision` to reject
a changed project. For a command file used with `tunemoves edit`, use
`{"type":"clear_section_contents","section_id":"...","remove_marker":false}`.

### Duplicate and reorder tracks

Open **Edit > Duplicate track**, choose any MIDI or audio track, and give
the copy a name. The copy sits immediately below the original. It starts
muted and not soloed so the audible stereo mix and live MIDI playback do
not change. Unmute it in the mixer when you're ready; if the original is
soloed, adjust solo as well. TuneMoves' MIDI file export is score export,
not a mixer bounce: it can include MIDI from muted tracks.

The copy has independent note events and new clip IDs, with the original
mixer settings (except mute and solo), automation, inserts, sends, and
instrument assignment. Audio trims, fades and crossfade pairs are copied;
both tracks refer to the same registered WAV sources, without copying or
rewriting files. Relinking a shared source affects both tracks. A frozen
instrument's print stays on the source track only. The duplicate uses the
original instrument assignment when unmuted; freeze it separately if needed.

Use **Edit > Move track** and enter its final one-based position to
reorder the lanes without moving notes or clips in time or changing their
routing. For MIDI tracks sharing one channel, order at the same tick can
change with track order. Either edit is one undo step.

For automation, use `tunemoves edit score.json --commands edits.json --output variation.json`.
Commands are `{"type":"duplicate_track","track_id":"...","name":"Alternate"}`
and `{"type":"move_track","track_id":"...","index":0}`. CLI indices count
from zero. Supply a new `new_track_id` UUID when another command needs to
refer to the copy in the same command file.

### Split clips and crossfade an overlap

Use **Edit > Clip splits and crossfades**. To split, select the clip and
enter a project tick strictly inside it. Its two pieces share the original
WAV, retain gain and provenance, and keep the outer fades. A split cannot
cut through an existing fade or a clip with a linked crossfade. It is
sample-exact at the project render rate when source and project rates match;
with resampling, the source cut rounds to the nearest source frame.

To crossfade, first move clips onto the same track with a top-to-tail
overlap. The incoming clip should start after the outgoing clip starts and end
after it ends. Select the two clips and a curve: choose **Linear** for material
that is similar or in phase, or try **Equal power** for unrelated material.
The dialog shows the duration of the overlap at the project sample rate.

Fades are calculated across the actual overlap on the output clock, including
during section exports and stem renders. A link follows changes to clip timing.
If the overlap disappears or reverses, the link is kept but does not affect the
mix until a valid overlap returns. Deleting or moving either clip to another
track removes its link. A clip has at most one link per edge. Existing clip
fades multiply with the linked curve, as do intersecting fade edges in a chain.
Nothing moves or rewrites either recording, and each edit is one undo step.
Older builds that do not support crossfades can open the project but will
not apply the linked fades. Share a stereo render or mix stems if needed.

### Non-destructive CLI edits

Create `edit.json` with the actual IDs returned by `show` (example values only):

```json
{
  "type": "update_audio_clip",
  "track_id": "11111111-1111-4111-8111-111111111111",
  "clip_id": "22222222-2222-4222-8222-222222222222",
  "changes": {
    "start_tick": 960,
    "source_start": 4800,
    "source_end": 48000,
    "fade_in": 2400,
    "fade_out": 2400,
    "gain_db": -3
  }
}
```

```powershell
uv run --no-sync tunemoves edit arranged.tunemoves.json --commands edit.json --output arranged.tunemoves.json --force
```

`source_start`/`source_end` are source sample frames; end is exclusive. Trim edits
change source selection, not the musical start, unless `start_tick` is also
provided. Fades are linear in source-frame time, from zero to unity for fade-in
and unity to zero for fade-out. Fade lengths must fit inside the trimmed range.
`gain_db` is per
clip in addition to track and master gain. Remove a clip with `remove_audio_clip`
(track/clip UUID); duplicate via `add_audio_clip` (a fresh clip UUID, existing asset
UUID and desired source range). Empty audio tracks remain audio tracks.
Use `split_audio_clip` with `track_id`, `clip_id`, `split_tick` and optional
`right_id`. Use `set_audio_crossfade` with `track_id`, `outgoing_id`,
`incoming_id` and `curve` (`linear` or `equal-power`).
`remove_audio_crossfade` takes the same IDs without a curve.

The same commands work with `ProjectSession` revision guards, undo/redo and
transactional validation. The CLI accepts `--expected-revision`; its ordered
command array applies to a detached session before saving. History remains
in-memory for a session, not an on-disk persistent journal.

### Relink and recovery

```powershell
uv run --no-sync tunemoves relink-audio arranged.tunemoves.json ASSET_UUID D:\Music\drums.wav --output arranged.tunemoves.json --force
```

The CLI requires the new file to contain identical bytes. The underlying relink
command only changes the path; the stored digest and source format remain
unchanged and must verify when rendering. A changed or missing source blocks an
audible clip, never silently substitutes another recording. Project reopening does
not touch the referenced media. Muted and non-soloed clips are skipped for
rendering; the arrangement duration still includes the authored clip ends.

## Mixdown semantics

- Sources are read in bounded blocks at their original sample rate. Matching rates
  preserve source samples. Differing rates can use the original linear path or
  [band-limited offline resampling](audio-resampling.md) to reduce aliasing.
  Compressed input formats and time-stretching are separate work.
- Mono sources duplicate into both stereo channels. Stereo sources retain their
  channels. Clip fades/gain, track gain and master gain are applied in the mixer.
  Overlapping clips sum before final int16 clipping; the receipt counts clipped
  samples. SoundFont track cache reuse is unchanged when only audio levels change.
- The master length is the maximum MIDI or clip end plus the requested tail
  (`--tail 0` for a no-tail audio edit). MIDI release events remain anchored to
  MIDI duration, not a later audio-only clip end. All selected sources are hashed
  before and after mixdown. Audio clips render fresh; their positions, source
  hashes, trim/fade settings and gains are in the master receipt.
- PCM output is prepared in owned scratch storage before publication. Errors,
  cancellation or altered sources before publication preserve an existing master.
  Audio-only rendering does not require FluidSynth, Pedalboard or AI services.
- The legacy `render --soundfont` route deliberately rejects arrangements with
  audio clips; use assigned tracks and the project renderer. MIDI export contains
  the MIDI performance and tempo/meter metadata, not embedded audio.

## Offline stereo mixer

Open **Audio → Stereo mixer**. Add a bus, then select a track and choose that bus
as its output. Tracks without a bus go straight to the stereo master. There is
one group layer: no bus-to-bus routes or sends. Track mute/solo runs before
routing; muted buses silence even soloed inputs and do not open those sources.
A bus cannot be removed until its tracks are routed elsewhere.

Set each track's base gain and left/right balance, and each bus's base gain
and mute. Add optional gain automation by entering one `tick dB-offset` per
line with strictly increasing ticks. For example, `0 -12` followed by `480 0`
ramps from −12 dB relative to the fader back to its normal level over the first
quarter note at 480 PPQ. The tempo map locates points in output samples and
the curve interpolates amplitude linearly. Without a point at tick zero, the
curve starts at the base gain. The final point holds. Balance attenuates the
opposite channel without multiplying the selected side. Use **Apply mixer edit**
and render again. Mixer changes are undoable and do not touch source media.

Bus and master sums use floating-point PCM, with int16 clipping only at the
final master. Receipts record active strip routing and bus settings. The same
commands are available via `tunemoves edit`: `add_mix_bus`, `set_mix_bus`,
`remove_mix_bus`, and `set_track_strip`. Spatial/ADM rendering is separate
and rejects active stereo strips rather than ignoring them.

## Remaining gates

Additional audio track menus,
waveform display from Stemlab and real-time recording qualification,
production resampling, insert effects, sends, nested buses, automation lanes, freeze, persistent
history and native Windows/macOS interactive qualification remain open. Native
VST3 instrument qualification is still outstanding from the previous increment.

Validation for the arrangement increment uses original synthetic PCM WAV fixtures
with exact sample assertions for trim, fades, complementary overlap, mono/stereo,
variable-tempo starts, resampling across block boundaries, clipping, mix with the
existing instrument fixtures, cache reuse, solo/mute, undo/reopen, relink, source
protection and cancellation. No hosted calls or physical devices are used.


### Insert empty bars

In **Edit → Arrangement sections → Insert empty bars…**, choose a 1-based bar
and a count (1–256). Review the tick range and the affected tracks and
markers. Confirming is one Undo. This inserts space before existing material;
it is not an append, split, time-stretch or silence-generating render.

- The new bars use the preceding time signature and tempo (opening values
  at bar 1), even when the cut is exactly at a meter or tempo change. Later
  authored changes move with the material; beat groups and MIDI signature
  settings are preserved. A cut after a truncated bar or with fractional
  bar ticks is refused.
- A note or clip ending at the cut stays on the left; an item beginning
  there moves right. The operation rejects crossing notes, clips, sections,
  crossfades, unpaired MIDI, sustain/sostenuto/hold pedals, channel-mode
  commands and SysEx. Later eligible MIDI events keep their order.
- MIDI, beat-locked audio and later section markers keep their tick offsets
  and IDs. Sample-locked audio keeps its exact original sample clock and is
  translated by the new gap's duration. When moved audio can't align to
  whole samples at the project rate and any saved anchor rate, the edit
  refuses rather than rounding the shift. Clip trims, fades, crossfades and
  WAVs aren't rewritten.
- Thaw instrument prints before the operation. Projects with time-varying
  automation require explicit opt-in to the hold-only policy below. A synth
  release or effect tail can continue into the inserted space.

CLI: `tunemoves insert-bars score.json --before-bar 5 --bars 2 --preview`.
Use `--output expanded.json --expected-revision N` instead of `--preview` to
write a separate score using the reported revision.


### Remove empty bars

Choose **Edit → Arrangement sections → Remove empty bars…**, the first
empty bar and the count. The selected interval includes its start but
not its end. A left-hand note release, clip end or section end exactly at
the start is kept; material at the far boundary moves left. The preview
refuses content within the removed bars (including markers, authored tempo
changes and MIDI performance events) and any overlap or crossing. An
opening gap keeps the initial tempo unless a tempo change at the far
boundary becomes the new initial tempo. Later tempo changes move with the
material.

All selected bars must be complete bars in one signature. A signature at
the far boundary can move to the splice; when removing an opening region
it becomes the new initial signature. A non-opening signature marker at
the first boundary stays there if part of its region survives; removing an
entire non-opening meter region is refused rather than deleting its marker.
The same supported MIDI, automation and exact PCM alignment rules apply. It never deletes authored media, stretches
clips or changes source files. A previously sounding effect tail can
change when a gap is closed. One Undo restores the gap.

CLI: `tunemoves remove-empty-bars score.json --first-bar 5 --bars 2 --preview`.
Use `--output closed.json --expected-revision N` to save a separate score.


### Retime automation with an inserted or removed gap

Enable **Retime mix and spatial automation…** in Arrangement sections
or add `--retime-automation` to either whole-bar CLI command. The preview
names the changed curves and whether it will insert a hold or close a flat
span. Cancel leaves the score untouched.

- Insert at an authored keyframe or within a flat segment. The curve holds
  that exact value through the new bars, then resumes unchanged. Remove a
  span only if its value is flat from the start through the far boundary;
  equivalent internal points may be replaced by the boundary hold point.
- Track and bus gain and balance, send and master gain, and spatial
  position are supported. Gain interpolation remains linear in amplitude,
  not in displayed dB. A cut through an interpolating segment without an
  exact boundary point is refused rather than approximated. Spatial
  segments must have identical authored position parameters to count as flat.
- Curves must align without sample collisions or rounding changes at the
  project's sample rate. This does not guarantee the same rounding if you
  export at a different rate; it also does not promise unchanged effect or
  synth state during the gap. No WAV data is changed.

The whole edit, including inserted hold points, is one Undo.
