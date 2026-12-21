# Play the score to a MIDI device

Install the [MIDI devices extra](midi-recording.md), then open **Audio → Play
to MIDI device**. Select an output explicitly before pressing **Play**. Choose
a range by **Ticks**, **Score bars**, or **Arrangement section**. Bar numbers
follow the authored time signatures; a bar or tick end is exclusive. Named
sections use their stored boundaries. Set **Total passes** to repeat the same
range (1–64 passes, at most 30 minutes total). The readout shows the current
pass and score position. **Stop** releases the pressed notes and pedals owned
by this playback and closes the port. The score stays unchanged.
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
Scheduler deadlines use the stepped tempo map and one absolute host
monotonic clock across all passes. The output stays open between passes.
Owned notes and pedals are released before the next pass, then the optional
start chase runs again. Notes are not held across a loop boundary. Controllers
that are neither chased nor explicitly set in the range keep their device
state. This is not an audio-synchronized, MIDI-clock or latency-compensated
transport. There is no simultaneous SoundFont/VST or audio-clip playback.

List ports with `tunemoves midi-ports`, then choose an exact output name:

```powershell
tunemoves play-midi .\score.tunemoves.json --output "External synth" --start-bar 5 --end-bar 9 --passes 4
tunemoves play-midi .\score.tunemoves.json --output "External synth" --section "Chorus" --passes 3
```

Use one range mode per command. For tick ranges, use `--start-tick` and
`--end-tick` as before. Omit the range end in tick/bar modes to play through the
last MIDI event. If a section name is duplicated, pass its ID. The JSON result
reports requested and completed passes, with per-pass and total planned duration.
Pass `--no-chase` to disable
restoring prior controls. Ctrl+C stops and attempts the same scoped cleanup.
If a port disconnects, it may not accept release messages; use the instrument's
panic control if notes remain held.

Windows qualification includes native output enumeration and a simulated-port
Play/Stop test. Physical hardware timing and long-running device playback
remain separate qualification gates.
