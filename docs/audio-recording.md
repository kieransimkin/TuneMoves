# Record an audio take

In the desktop app, choose **Audio → Record audio take**. Select your microphone
or interface input and a new WAV path. TuneMoves checks space on that volume
before opening the input. Choose a time limit and press **Record**; access to the
input starts only at that point. Stop ends capture and closes the input.

The format is mono or stereo PCM16 at a rate actually supported by the input.
TuneMoves tries the project's sample rate first; the review shows the rate it
used. The recorder does not upsample or silently pick another device. The time
limit is at most ten minutes and prevents unbounded capture. If a device stops
or stops delivering samples, the app surfaces the interruption and offers the
aligned portion it captured, if any. It does not invent missing frames.

Use **Play review** to hear the stopped draft, then **Save WAV** to verify and
publish it. An existing destination is never overwritten; choose another WAV
name in the same folder if it becomes occupied. **Insert saved take** adds an
audio track at the selected project tick in one undoable edit. If the project
has changed, the WAV remains safe without being inserted. Undoing placement
never deletes the saved WAV.

The draft stays in a temporary folder beside the chosen destination; saving
publishes one finished WAV. Drafts are local and are not shared automatically.

## Review where a saved take lands

For a comparison with the project, render the current **stereo preview**
before opening the recorder. After saving the take, select a named section
or a manual score tick as the placement reference. Use **Backing only** and
**Backing + take** to compare the same window around that point, up to six
seconds. The backing stays at the same level in both previews. Changed or stale
backing renders are not used for comparison.

Enable **Keep take fixed in time when tempo changes** to switch from the
existing tick-based placement to sample-locked placement. A negative timing
offset moves the take earlier; a positive one moves it later. If an advance
would put only the lead-in before project zero, the clip skips those samples
without changing the WAV. The readout shows the exact resulting sample
position on the take's sample clock. Insert uses the same proposed placement
and can still be undone in one step.

## Record with headphones and backing playback

Render a current full stereo PCM16 preview and stop its normal timeline
playback. Open the recorder, select the starting tick or section, enable
**Play stereo backing while recording**, and choose a headphone output.
Choose a limit of up to 30 seconds. Record first prepares the exact slice
from the rendered mix, then opens the selected input and starts the backing
on the selected output. The saved WAV contains the input only. Stop and the
end of the backing close both devices; if output fails, the captured portion
is kept for review, if nonempty.

Backed takes default to sample-locked placement. TuneMoves starts with an
estimate based on the backing position and the elapsed host time between the
input and output start requests. Use the optional loopback measurement, the
**Timing offset**, and the same mix A/B comparison to correct it. The host
estimate alone does not measure either device's buffering or drift. Keep the backing in headphones: the app does not send your
live input to the output unless you separately enable monitoring. It does
not try to remove backing picked up by the mic.

### Punch into an arrangement section

With the backing enabled, choose a named section and select **Punch into
selected section**. Choose up to four seconds of pre-roll. Playback starts
before the section where possible and includes a short half-second tail.
The whole cue must fit within 30 seconds, and the stereo render must cover
the section.

The WAV keeps the entire captured input, including the pre-roll and tail.
**Insert only the punch window** limits the new clip to recorded samples
inside the section, after applying the timing offset. The review shows the
source trim and flags partial takes. Nothing outside the window plays from
that clip, and TuneMoves never deletes those samples from the WAV. Deselect
the trim to insert the longer capture instead. Punch inserts a new take; it
does not replace or mute material already in the section.

### Build a comp from recorded takes

Use **Audio → Build take comp** after recording alternate takes and
defining arrangement sections. Select one take per section, or skip the
section. Only recorded clips that cover a section appear, apart from
sub-sample edge rounding. **Audition** plays up to six seconds of the
selected dry slice while you compare choices.

**Create comp track** lays the chosen slices out as sample-locked clips on
one new track. It references the existing WAVs, retains clip gain, and adds
short adjustable edge fades. It does not copy the source track's mixer
routing, effects, automation, or existing fades. Mute the alternate tracks
or solo the comp in the mixer so the original takes do not double it.
One Undo removes the comp track without touching the original takes.
If you change the sections or source placement later, the comp does not
silently rebuild itself.

### Hear your input while recording

With stereo backing enabled, select headphones and turn on **Monitor live
input in headphones**. Confirm when pressing Record. Input and backing must
use the same sample rate. Start with the low default input level; **Mute
input** leaves the backing playing. Turn off any direct monitoring on the
interface if you hear a doubled signal.

Only the headphone mix includes the live input. The saved WAV is still dry
input, unaffected by the monitor level, mute or gaps in the monitor. TuneMoves
bounds its own queue and drops stale monitor samples if it falls behind rather
than delaying the backing. Device buffering can add delay. The loopback
calibrator uses the unmonitored output path, so its correction is cleared when
monitoring changes; use a manual timing offset for monitored takes.

## Measure a loopback correction

With backed recording enabled and the input/output selected, choose
**Measure loopback…**. Use a direct line-level return to the first input
channel, or your interface's digital loopback; turn speakers down before
confirming. Input and backing sample rates must match. The app plays three
quiet test pulses and measures the residual delay beyond the host start
estimate already used by the recorder. It does not save the test capture.

A consistent measurement fills **Timing offset** with the opposite sign
so a late return moves the take earlier. An unclear, clipped, ambiguous or
inconsistent return leaves the previous correction alone. The measurement
is for this dialog and audio route only. Changing input or output clears the
automatically filled value; a manually edited correction remains the user's
choice. Remove the loopback route before recording the performance and
check the result against the backing. Different drivers, routes, gains and
buffers can change the correction.

Windows tests use synthetic PCM and simulated devices. This does not provide
clock locking, drift correction, or qualification of a physical interface.
The monitor uses the [Qt push-output interface](https://doc.qt.io/qt-6/qaudiosink.html#start-1)
with a bounded application queue, not a hardware latency guarantee.
