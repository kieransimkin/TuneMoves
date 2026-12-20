# Audio sample-rate conversion

Clips keep their authored positions and end frames when they are mixed at a
different sample rate. TuneMoves offers two conversions:

- **Band-limited:** a centered, windowed-sinc offline filter. It suppresses
  frequencies that would fold back into the audible range during downsampling.
  It preserves source timing and does not read outside a clip's trim. It costs
  more CPU than linear interpolation. The desktop uses it for **Export
  high-resolution WAV** and **Export mix stems**.
- **Linear:** the original fast interpolation used by normal desktop playback
  and retained as the CLI default for compatibility with existing renders.

When a clip already matches the render rate, both settings bypass conversion.
This does not stretch audio or retune it, change the project sample rate, or
rewrite source WAVs. A section export uses the same absolute phase relative to
each clip as a full render. The selected method and profile appear in the
render receipt and mix stem manifest.

    tunemoves render score.tunemoves.json master.wav --encoding pcm24 --resampler bandlimited
    tunemoves render score.tunemoves.json chorus.wav --section SECTION_UUID --resampler bandlimited
    tunemoves export-stems score.tunemoves.json stems --resampler bandlimited
    tunemoves render-check score.tunemoves.json --resampler bandlimited

Filtering uses a bounded Blackman-windowed sinc, with bandwidth adapted to
the source and output rates. At the clip boundary it extends the closest
retained sample, never neighbouring samples outside the trim. It is an
offline clip feature, not a device-rate or time-stretch engine. Instrument
workers already produce PCM at the render rate and are unchanged.
