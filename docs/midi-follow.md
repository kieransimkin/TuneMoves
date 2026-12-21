# Follow an incoming MIDI clock

TuneMoves can play a score to an external instrument while a separate MIDI
device sets the tempo and transport. The incoming port is the clock source;
the output carries the score's channel messages only. Clock and transport
are not echoed, the project is not changed, and no audio is rendered.

## Desktop

1. Enable both the desktop and MIDI-device extras.
2. Open the project and choose **Audio → Follow MIDI Clock**.
3. Select a clock input and a distinct performance output. Turn off MIDI
   Thru routes that connect the two back together. Use instrument channels
   reserved for this session where possible.
4. Choose the full score or a named section and click **Arm**. Nothing opens
   before you arm. Start the external source; TuneMoves shows position,
   an estimated incoming BPM, and outgoing message count.
5. The source's **Stop** releases this session's notes and pedals and keeps
   the follower armed. **Stop** in the TuneMoves dialog closes the session.

## CLI

List exact names with `tunemoves midi-ports`. For example:

```powershell
tunemoves follow-midi .\score.tunemoves.json --input "Sequencer" --output "Synth" --section "Chorus"
```

Use a section name or ID, a bar range, or a tick range, not a combination.
The range is absolute: **Start** always starts at the beginning of the
song, even if you selected a section later in the score. To start there
directly, send a matching **Song Position Pointer** followed by **Continue**.
An explicit end is exclusive. Events rounded to its boundary are not sent.

The first **Clock** after **Start** is pulse zero. A Song Position Pointer
sets the position of the next pulse in units of six clocks (a sixteenth
note) and waits for Continue. Continue without a known position is ignored.
Off-grid notes and controls are dispatched at the next available incoming
pulse (24 pulses per quarter), so they can be delayed by up to one pulse.
Tempo changes in the source are followed pulse by pulse, ignoring the
score's authored BPM during this session. There is no audio clock lock,
lookahead, sub-pulse interpolation, or latency compensation.

By default, programs and selected common controls are restored when
entering the range, seeking or resuming. Held notes are not retriggered.
Disable this in the dialog or with `--no-chase`. Ctrl+C, clock loss
(default 1 second while running), or an overloaded input stops the session
and attempts scoped cleanup. The maximum armed time defaults to 300 seconds
(up to 1,800, including time spent waiting). CLI JSON reports the outcome,
position, estimated tempo and counts; clock loss, overload or the outbound
message limit exit with status 2. If a cable is unplugged, the instrument
may not accept final note-offs; use its own panic control if needed.

Windows desktop and CLI are tested with simulated ports. Physical-device
jitter, lock quality and long-running hardware sessions are not qualified.
