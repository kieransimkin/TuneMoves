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

This is manual, after-capture alignment. The comparison does not play the mix
during recording, measure device latency, monitor the input live, or
synchronize hardware. Windows tests use synthetic PCM; microphone capture
and physical timing still need device qualification.
