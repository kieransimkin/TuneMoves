# Beat-based and sample-locked audio clips

Select an audio clip in the desktop inspector and choose **Clip timebase**:

- **Beats (follow tempo)** keeps the existing behaviour. The start follows the
  score's tempo map and the clip does not stretch.
- **Absolute samples (fixed time)** holds the start at a specific sample on
  the displayed clock. Tempo edits move the beat grid under that audio
  without moving the clip. Use it for dialogue, ambience or an external cue.

Enter the start sample (zero is the start of the project) and click **Apply
clip**. The position uses the displayed reference sample rate, not the clip
source's sample rate. Changing the output rate converts that fixed time to
the nearest output sample. Switching back to beats uses the displayed tick;
a sample-locked position between ticks may move slightly when it snaps to
the score. Switching and repositioning are undoable.

Timeline dragging, trimming, splitting, and moving across tracks preserve
the timebase. Left-edge trim uses the source and placement sample grids;
they can round differently if the rates differ. A split is still chosen
at a project tick; both pieces of a locked clip stay locked. A linked
crossfade follows the actual overlap after a tempo edit and becomes inactive
if the required overlap disappears. A source file is never rewritten or
time-stretched.

For scripted edits, use the existing `tunemoves edit` workflow with the clip
and track IDs from `tunemoves show`:

```json
{
  "type": "update_audio_clip",
  "track_id": "11111111-1111-4111-8111-111111111111",
  "clip_id": "22222222-2222-4222-8222-222222222222",
  "changes": {
    "sample_anchor": {"sample": 24001, "sample_rate": 48000}
  }
}
```

Set `sample_anchor` to `null` to use the nearest current score tick, or
include an explicit `start_tick` with `null`. A concrete sample anchor
and an explicit tick cannot both be supplied as a positioning edit.
Use an updated TuneMoves build to open projects with sample locks.
