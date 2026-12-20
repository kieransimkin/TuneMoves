# Freeze and thaw an instrument track

Use **Audio > Freeze instrument track** on a MIDI track with an assigned
SoundFont or VST3 instrument. Choose the release tail and a **new WAV** in a
durable project media folder, then save the project normally. The render runs
in the background. Changing the score before it completes leaves the completed
WAV on disk without attaching it to an unrelated revision. Cancel uses the
normal audio job control.

The WAV starts at project tick zero, runs through this track's authored events
and chosen tail, and uses the project sample rate. It is a stereo PCM16 print
before the track fader, routing, spatial movement or master gain. Export uses
the verified WAV instead of opening the original instrument. Mute, solo, gain,
balance, bus routing and spatial settings still work; copying the project alone
does not copy its audio. A WAV with a longer frozen tail extends the offline
export to contain it, without adding a second tail to the print.

The original MIDI, assignment and preset remain in the project. **Audio > Thaw
instrument track**, or Undo, restores normal offline instrument rendering and
does not delete the print. Changing the track's MIDI, instrument, project tempo,
meter or sample rate makes the print stale; audible stale prints stop export
with a thaw/refreeze message rather than silently playing older notes. Frozen
prints must be rendered at their original sample rate. MIDI export and external
MIDI transport still use the original MIDI, not the WAV. Freeze is not plug-in
state recovery for live playback and does not capture mixer or master FX.

## CLI

Use a track UUID from `tunemoves show`. These commands create new project files
without overwriting the inputs.

```sh
tunemoves freeze-track song.tunemoves.json --track TRACK_ID --wav frozen.wav --tail 2 -o frozen.tunemoves.json
tunemoves render frozen.tunemoves.json master.wav --sample-rate 48000
tunemoves relink-frozen frozen.tunemoves.json --track TRACK_ID --wav relocated.wav -o relinked.tunemoves.json
tunemoves thaw-track frozen.tunemoves.json --track TRACK_ID -o thawed.tunemoves.json
```

Use `--fluidsynth` or `--vst-python` on the freeze command if your host requires
an explicit executable. Relinking verifies the exact WAV bytes and format; it
does not accept another print. Use assigned-track rendering, not the legacy
whole-file `--soundfont` shortcut.
