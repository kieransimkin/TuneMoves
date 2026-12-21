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
input and output start requests. Use the **Timing offset** and the same mix A/B
comparison to correct it. This estimate does not measure either device's
buffering or drift. Keep the backing in headphones: the app does not send your
live input to the speakers or try to remove backing picked up by the mic.

Windows tests use synthetic PCM and simulated input/output devices.
Physical device timing and automatic latency calibration remain unverified.
