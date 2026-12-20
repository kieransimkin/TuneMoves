# Play the score to a MIDI device

Install the [MIDI devices extra](midi-recording.md), then open **Audio → Play
to MIDI device**. Select an output explicitly before pressing **Play**. Choose
a start tick and optionally a range end. **Stop** releases the pressed notes
and pedals owned by this playback and closes the port. The score stays unchanged.
Use an output dedicated to this session; two applications sending to the same
physical device and channel can interfere with each other.

The MIDI output uses authored channels and channel messages from non-muted
tracks, respecting MIDI track solo. Audio clips, offline mixer settings other
than mute/solo, score-side SoundFonts/VST instruments, and SysEx are not sent.
If multiple tracks share a MIDI channel, their messages follow project track
order at equal times; channels are not silently remapped.

The default plays through the last MIDI event. A supplied end tick is exclusive.
An optional start chase restores the prior bank/program, common controls,
channel pressure and pitch bend on channels used in the range. It does not
retrigger notes already down or replay arbitrary RPN/NRPN transactions.
Scheduler deadlines use the stepped tempo map and an absolute host monotonic
clock. This is not an audio-synchronized, MIDI-clock or latency-compensated
transport. There is no simultaneous soundfont/VST or audio-clip playback.
Use passes of up to 30 minutes.

List ports with `tunemoves midi-ports`, then choose an exact output name:

```powershell
tunemoves play-midi .\score.tunemoves.json --output "External synth" --start-tick 480 --end-tick 3840
```

Omit the end tick to play to the score end, or pass `--no-chase` to disable
restoring prior controls. Ctrl+C stops and attempts the same scoped cleanup.
If a port disconnects, it may not accept release messages; use the instrument's
panic control if notes remain held.

Windows qualification includes native output enumeration and a simulated-port
Play/Stop test. Physical hardware timing and long-running device playback
remain separate qualification gates.
