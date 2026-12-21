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
Scheduler deadlines use the stepped tempo map and a monotonic host clock.
Unclocked repeats are contiguous on one absolute schedule. With Clock on,
each pass has its own origin after the device cue described below. The
output stays open between passes.
Owned notes and pedals are released before the next pass, then the optional
start chase runs again. Notes are not held across a loop boundary. Controllers
that are neither chased nor explicitly set in the range keep their device
state. This is not audio-synchronized or latency-compensated transport.
There is no simultaneous SoundFont/VST or audio-clip playback.

## Follow TuneMoves from external gear

Set your receiving sequencer or drum machine to follow external MIDI Clock.
Choose its output deliberately and enable **Send MIDI Clock and transport**
before pressing **Play**. Clock is off by default. Before **each** pass,
TuneMoves sends a six-pulse lead-in at the range's starting tempo. It then
sends Start at score zero, or Song Position Pointer followed by Continue for
a later start. Running pulses follow the same stepped score clock as notes,
at 24 pulses per quarter. At the range end it sends Stop and releases its
owned notes and pedals before the next cue. A manual Stop cancels the cue
or stops an already started pass. Nothing is sent while idle.

Clocked repeats have a deliberate gap for the receiver to re-cue. They are
not seamless loops and do not keep a receiving sequence moving across the
boundary. Use unclocked repeats for gapless note scheduling. The playback
readout distinguishes cueing from playing and does not advance the score bar
during a re-cue.

Later starts must land exactly on a sixteenth-note boundary within the
receiver's 14-bit song-position range. Check that your device responds to
Song Position Pointer and Continue; some gear only responds to Start.
For incoming sync, see [Follow an incoming MIDI clock](midi-follow.md).
Seamless clocked loops and clock-locked audio are not supported.
For clock without score notes, choose a range with an explicit end, such as
a named section or a first/end bar pair: a range with no channel events is
valid with Clock enabled.

The [MIDI Association message summary](https://midi.org/summary-of-midi-1-0-messages)
describes the transport and position messages. Device latency, jitter and
clock-lock behavior depend on the host, driver and receiver; fixture tests do
not certify a physical device.

List ports with `tunemoves midi-ports`, then choose an exact output name:

```powershell
tunemoves play-midi .\score.tunemoves.json --output "External synth" --start-bar 5 --end-bar 9 --passes 4
tunemoves play-midi .\score.tunemoves.json --output "External synth" --section "Chorus" --passes 3
tunemoves play-midi .\score.tunemoves.json --output "Drum machine" --start-bar 1 --end-bar 9 --passes 4 --midi-clock
```

Use one range mode per command. For tick ranges, use `--start-tick` and
`--end-tick` as before. Omit the range end in tick/bar modes to play through the
last MIDI event. If a section name is duplicated, pass its ID. The JSON result
reports requested and completed passes, score time, planned total time
including nominal cues, and separate running and cue pulse counts. The
30-minute limit includes nominal cue time, not driver overhead.
Pass `--no-chase` to disable
restoring prior controls. Ctrl+C stops and attempts the same scoped cleanup.
If a port disconnects, it may not accept release messages; use the instrument's
panic control if notes remain held.

Windows qualification includes native output enumeration and a simulated-port
Play/Stop test. Physical hardware timing and long-running device playback
remain separate qualification gates.
