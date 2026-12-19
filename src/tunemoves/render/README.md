# Initial instrument-rendering adapter

`FluidSynthRenderer` executes an **installed FluidSynth CLI** with a separately
selected SoundFont. It exports the complete canonical MIDI performance, including
tempo changes and controller events, then requests a stereo 16-bit PCM WAV. The
request freezes a detached project revision. Output is staged beside its intended
destination, checked for container completeness and published atomically only
after a successful process exit. No sample bank, native executable or model is
downloaded automatically.

The timeout supervisor retains at most 16 KiB of combined diagnostic output. It
starts an owned process group, stops the owned worker on timeout/interruption,
then cleans its temporary directory. This is process supervision, not a security
sandbox for untrusted plugin binaries.

## Verification status

The repository tests execute a synthetic Python process fixture through the same
supervisor. They check argument forwarding, real MIDI input, staged WAV output,
timeouts and preservation of existing destination files. **These tests do not
prove that a native FluidSynth installation and a particular SoundFont render
correctly.** Run the documented CLI with a real bank on the target machine to
qualify that combination. No native FluidSynth executable or bank was available
in the initial build environment.

This adapter uses FluidSynth's standard end-of-song/release handling. It does not
yet expose a configurable tail policy, mastering, FLAC, stems, live keyboard
performance, device audio, VST3/CLAP scanning or plugin state. Those remain in the
development plan. A SoundFont render is different from a VST host.

Official references checked on 19 December 2026:

- [FluidSynth user manual and CLI options](https://www.fluidsynth.org/wiki/UserManual/)
- [File output formats](https://www.fluidsynth.org/api/settings_audio.html)
- [Synthesizer and sample-rate settings](https://www.fluidsynth.org/api/settings_synth.html)
