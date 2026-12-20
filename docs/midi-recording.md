# Record MIDI into a TuneMoves take

Install the desktop and native MIDI extras:

```powershell
uv sync --locked --python 3.12 --extra desktop --extra midi-devices
uv run --no-sync tunemoves midi-ports
```

The pinned Windows MIDI driver has a CPython 3.12 wheel. The reference driver
loaded and enumerated ports on Windows; no physical input was present.

In **Audio → Record MIDI take**, choose an input and press **Record**. Record starts
once the selected device opens. **Stop** gives you a draft. Choose the starting
tick in the score (480 ticks per quarter note by default) and **Insert take** for
one undoable edit on a new track. You can instead **Save MIDI file** without
inserting it. The app does not replace the saved project or an existing MIDI
file. Assign an instrument before using the offline renderer to audition the
inserted track.

The recorder timestamps note and channel-performance messages using a monotonic
host clock and maps them through the project's existing tempo changes at the
chosen starting tick. Note on/off velocities, expression, pitch bends, program
changes and pedals are retained. Clock, active sensing, SysEx and other system
messages are ignored. Held keys and sustain/sostenuto are released when stopping.
There is no quantization, device sync or latency compensation. The editor
keeps a bounded draft (30 minutes or 50,000 captured channel events); the limit
ends the draft and is shown before insertion.

The CLI records for a specified duration and writes a new project copy. It
never opens a MIDI output. Ctrl+C aborts the capture; it does not save a partial
project. Replace the port name with an exact input from `midi-ports`.

```powershell
uv run --no-sync tunemoves record-midi .\song.tunemoves.json --input "My MIDI input" --seconds 20 --start-tick 480 --output .\song-with-take.tunemoves.json
```

This recorder is MIDI input capture, not audio recording or MIDI thru.
For playback to an external device, see [MIDI playback](midi-playback.md). The recorder doesn't open input ports until you
start it explicitly. Physical device compatibility and round-trip latency still
need to be qualified on each supported host.
