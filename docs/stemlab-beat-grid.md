# Reviewed StemLab beat grids

Use a reference WAV to build a TuneMoves tempo map while keeping the reference
audio stationary. Analysis and review do not change your project until you
choose **Apply tempo map** or explicitly apply a meter suggestion.

## Analyze a reference in TuneMoves

Import the reference WAV and set the clip’s timebase to **Absolute samples**.
Choose **Audio > Analyze beats with StemLab**, select the locked clip, and
choose where to save the report. Use your configured local StemLab launcher,
an installed StemLab Python, or StemLab on PATH. The job uses StemLab’s
classical `compare-beats` methods by default, with a selectable BPM search
range. You can instead choose **Beat This!** for estimated beats and downbeats.
That option requires a StemLab runtime exposing `compare-beats --beat-this`,
plus an already-installed detector and its pinned checkpoint. CUDA is the
neural default; choose the separate CPU option if desired. There is no
automatic device fallback or checkpoint download. Both routes analyze the
original 3–900 second WAV and open review against the selected trim without
writing a new WAV.

Use **Cancel audio job** to stop analysis. The job folder retains
`rhythm-comparison.json` when available and `beat-analysis-job.json` for
diagnostics. A completed result is verified against the WAV before review.
If the project changed during analysis, reopen the saved comparison through
**Review StemLab beat grid**. Analysis can return no usable grid; that does
not alter tempo. The Beat This! route verifies the source and reported
device before review. The saved neural estimate can be reviewed for downbeat
placement or tested for meter suggestions; it is not accepted as timing
ground truth. Older StemLab runtimes can still run classical analysis and
review previously saved source-bound comparisons.

## Review an existing comparison

1. In StemLab, produce a rhythm comparison for the exact imported file:
   `stemlab compare-beats --input "audio:reference=reference.wav" --output rhythm.json --no-plp`.
2. Import the WAV in TuneMoves and set the reference clip's timebase to
   **Absolute samples** in the clip inspector. Trimming is supported. Beat
   events outside the selected trim are never mapped.
3. Choose **Audio > Review StemLab beat grid**, then the locked clip and report.
   TuneMoves verifies the WAV against its saved fingerprint and checks the
   report's source fields. Select one candidate and choose its first usable
   source event and the project quarter note it belongs to. Both indices start
   at zero. Quarter zero can only coincide with project time zero.
4. Use **Source only**, **Current grid** and **Proposed grid** to compare the same
   reference window around the selected event. All start at the same sample,
   up to two seconds before the event, and play up to six seconds after it,
   limited by the clip trim. The source is played at reduced level for click
   headroom, before clip/mixer effects. Quarter clicks are the default; enable
   **Follow time signatures and accent bar starts** to hear notated beats and
   authored bar starts. The score-position readout shows the chosen quarter's
   bar and beat. Neither option infers downbeats. Stop, changing the selection or closing the dialog
   ends audition. Playback uses the default audio output; review and Apply
   still work without an output device.
5. Apply once satisfied. Undo reverses the entire change, and Save is separate.

The stepped map fits the chosen timestamps on the WAV sample clock, rounded to
MIDI's microsecond resolution rather than fitted from the report's scalar BPM.
A nonzero quarter index distributes the required time across the lead-in
quarters; after the final event, the previous interval's tempo continues.
Applying replaces the previous tempo map. MIDI event ticks and sample-locked
positions stay unchanged. Beat-locked material retimes. Meter changes only
when you explicitly apply a meter suggestion.
Candidates need at least three consecutive events in the trim; implausible
intervals (outside 20–360 BPM) are rejected rather than snapped or filled in.

The supported formats are StemLab schema 1 rhythm evidence and comparison JSON.
Raw model outputs are not imported. A saved-model entry in a comparison needs
a source digest declared by the detector; this is a match to the retained WAV,
not an independent guarantee that the detector output is correct. Cross-source
comparison shifts are ignored. No report-supplied path is opened.

## Review a reported downbeat

If your saved StemLab BeatResult is already bound to the reference WAV by its
detector, include it in the comparison with
`stemlab compare-beats --model-result "model=beat-result.json" --output rhythm.json`.
A classical audio-only report normally has no downbeat estimates and retains
the manual quarter workflow.

Choose that candidate and enable **Place a reported downbeat at a score bar**.
Choose the reported event and an existing one-based score bar. An anchor
must match a unique candidate beat within 60 ms (the beat timestamp, not the
separate downbeat timestamp, is fitted). The target bar must start at a whole
quarter, because this workflow interprets the candidate beat spacing as
quarters. The earlier lead-in is not fitted to earlier detections.

The preview counts agreeing, off-bar and unmatched estimates, and authored
bar starts in the fitted interval lacking a reported match. Compare the two
auditions and listen for phrasing before committing. Normal downbeat placement
does not change meter. Applied review counts are historical if you edit the
meter afterward.

## Fit changing beat units

When anchoring a reported downbeat to a bar, enable **Fit the score’s notated
beat units instead of quarters** if the events correspond to the written beat
units. For example, in a passage from 7/8 to 4/4, the selected events map to
consecutive eighth notes in the 7/8 bar and quarter notes in 4/4. TuneMoves
shows quarter-note BPM in the preview, and switches audition to meter clicks
so you can check which interpretation fits.

This option also allows a bar start between quarter notes if it is still on
a MIDI tick. A beat falling between MIDI ticks is rejected rather than moved.
Each authored meter change begins a new bar, so a short preceding beat may
be truncated by the meter change. Implausible fitted quarter tempos still
fail review. TuneMoves does not infer compound grouping: in 6/8, this mode
fits written eighth notes, not dotted quarters. Use the manual mode or adjust
the authored meter if that is not how the detector counted.

## Suggest time signatures

In bar placement mode, turn on **Suggest time signatures from downbeats**
and explicitly choose what written note one detector beat represents.
Six reported beats per bar could mean 6/8 or 6/4; their timestamps alone do
not tell TuneMoves what to write. The preview needs at least four matched
downbeats, giving three complete and equal groups of 2–16 beats. Unmatched, duplicated or irregular groups block a constant suggestion.

For mixed meter, turn on **Allow sustained time-signature changes**. A run of
each suggested signature must have at least three consecutive complete bars.
A one-off or unsupported final change is not smoothed away or guessed; author
the changes manually if the report cannot support them. The preview lists
every proposed run and its first score bar.

The first suggested signature extends backward to the start of the score
when the anchor is later than bar one. The last suggested signature continues
after the fitted passage. Current audition still uses the current meter;
proposed audition accents the suggested bars. Applying explicitly replaces
the entire meter map and refits tempo in the same undoable edit, without
moving the reference WAV. **Cancel** leaves both maps alone.

## CLI

Use a project with an already sample-locked clip. Substitute the track and clip
IDs in each command. The first command uses your configured local StemLab and
writes a new job folder. Add `--launcher` or `--python` to select a trusted
local runtime explicitly. Add `--detector beat_this --device cuda` (or
explicit `--device cpu`) for locally installed neural downbeat analysis.

```text
tunemoves beat-grid-analyze project.json new-beat-job --track TRACK --clip CLIP
tunemoves beat-grid-candidates project.json rhythm.json --track TRACK --clip CLIP
tunemoves beat-grid-review project.json rhythm.json --track TRACK --clip CLIP --candidate 0 --start-index 0 --project-beat 1
tunemoves beat-grid-apply project.json rhythm.json --track TRACK --clip CLIP --candidate 0 --start-index 0 --project-beat 1 --expected-preview SHA --output reviewed.json
```

For reported-downbeat placement, pick an `event_index` from the candidate's
`downbeat_anchors` and pass it as `--start-index`. Replace `--project-beat`
with `--project-bar BAR` in both review and apply. Add `--notated-beats` to
both commands for written-unit fitting, or `--grouped-beats` to fit the
[authored group starts](time-signatures.md#compound-and-additive-grouping).
Group fitting requires explicit groups on the anchor bar and does not infer or
replace meter. Alternatively, give both commands
`--suggest-meter-unit 8` to review a constant signature where each detector
beat is interpreted as an eighth note. Supported denominators are 2, 4, 8 and
16; no meter is applied unless the exact suggestion is reviewed first. Add
`--allow-meter-changes` to both commands to permit sustained mixed-meter
suggestions.

Use the returned `preview_sha256` as `SHA`. A changed project, report, candidate
or phase requires a new preview. Apply writes only a new project file.
