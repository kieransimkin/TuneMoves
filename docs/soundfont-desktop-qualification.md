# Desktop SoundFont qualification

The desktop smoke test now covers more than a short preview. On Dragon it was
run on Windows x64 with PySide6 6.12.1 and the official FluidSynth 2.6.4
executable and runtime. The test uses an original synthetic MIDI file and
SoundFont, and does not open an audio device.

- File > Import MIDI reads a two-minute score. Instruments > Assign SoundFont
  selects the second preset from the bank. Saving and reopening preserves the
  entire project, including the instrument assignment.
- Audio > Render for playback decodes a 122-second, stereo 48 kHz PCM16 preview:
  two minutes of notes plus two seconds of tail. The rendered signal confirms
  the selected right-panned preset. Source MIDI and bank bytes remain unchanged.
- Audio > Cancel audio job is exercised after the cold FluidSynth process
  starts. No WAV or receipt is published; the previous preview stays available.
- The short preview still verifies the packaged timeline, edit/undo bridge,
  audio metadata decoding and invalidation after a score edit.

The harness supplies file-dialog and preset-dialog selections, but uses the real
Qt actions, save/reopen, process runner, renderer and packaged WebEngine player.
It does not verify native file picker interaction, audible hardware output,
third-party SoundFonts, or macOS. Those remain separate qualification gates.

## Repeat

From a development checkout with desktop dependencies and the packaged web
bundle, point to a working FluidSynth 2.4.4+ executable with its matching libraries:

```powershell
uv run --no-sync python scripts/check_desktop.py --fluidsynth C:/path/to/fluidsynth.exe
```

On Windows the default test scratch is local even if the checkout is on a
network drive. Override it with `--temp-root` if needed. The harness generates
its fixtures and removes its working files. It installs neither FluidSynth
nor any bank. The tested binary comes from the
[official FluidSynth 2.6.4 release](https://github.com/FluidSynth/fluidsynth/releases/tag/v2.6.4).
