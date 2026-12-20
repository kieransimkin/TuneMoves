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
This is not live input monitoring, latency-compensated overdubbing, or a
transport synced to project playback. Tests cover the Windows dialog with
synthetic PCM and native device enumeration; microphone capture and latency
remain device-qualification work.
