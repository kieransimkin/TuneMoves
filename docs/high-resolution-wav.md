# High-resolution stereo WAV

Use **Audio > Export high-resolution WAV** to export the full mix or a named
section. Choose **24-bit PCM** for compatible mastering and delivery, or
**32-bit float** to keep peaks above 0 dBFS for later gain adjustment.
The ordinary playback preview still uses 16-bit PCM.

CLI examples:

    tunemoves render score.tunemoves.json master-24.wav --encoding pcm24
    tunemoves render score.tunemoves.json chorus-float.wav --encoding float32 --section SECTION_UUID
    tunemoves render-check score.tunemoves.json --encoding float32 --output master-float.wav

This writes the chosen format directly from the floating-point mixer, after
clip gains, fades, track and bus processing, and master gain. It does not
up-convert a previously quantized 16-bit master. However, it cannot restore
information lost in 16-bit source files or dry instrument prints. No dither,
normalization, limiting, or sample-rate change is applied by choosing a format.
An export still uses the selected render sample rate and the project's render clock.
Desktop high-resolution exports use [band-limited conversion](audio-resampling.md)
for clips at a different rate. Use --resampler bandlimited on the CLI.

Integer output clips at its representable limits. Float output retains
finite over-range samples, which can still clip in a player, device or
subsequent integer export; lower the gain before converting. The receipt
records the encoding, pre-quantization sample peak, number of samples above
full scale and count of actually clipped samples. This is not true-peak
or loudness measurement. Silence records no dBFS peak.

Each section uses the same range and prior effect state as the ordinary WAV
export. Output is standard RIFF WAV, subject to its size limit. Spatial/ADM
output keeps its own encoding; the mix-stem bundle retains its PCM16
reference master. You can reimport these exports or stems as ordinary
[audio clips](arrangement.md#import-and-render) without converting to PCM16.
Imported float peaks above 0 dBFS are retained through the mixer. An integer
preview or export can clip them, so reduce the level if needed.
