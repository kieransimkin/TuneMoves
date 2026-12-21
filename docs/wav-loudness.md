# Check a WAV before delivery

Open **Audio > Check WAV loudness** and choose a local mono or stereo
PCM16, PCM24 or float32 WAV. Install FFmpeg locally and put it on PATH.
TuneMoves does not install it, upload the WAV, or normalize the file.
If the current stereo preview is selected, its hash must still match
its render receipt.

The report includes integrated loudness (LUFS), estimated true peak (dBTP),
loudness range (LU), the gate threshold, sample peak (dBFS), and the number
of samples at or beyond the digital rail. Rail samples are not proof that
an upstream stage clipped. The report identifies the WAV by SHA-256 and
records the FFmpeg version. Mono is measured as one channel rather than
as two duplicated channels.

True peak estimates between-sample levels; it can exceed zero even if the
stored PCM samples do not. A silent or gated signal can have no finite
integrated loudness, and a short file's loudness range may be uninformative.
The app shows a missing value rather than assigning a loudness to silence.

Enable the target and ceiling comparisons only for a delivery specification
you want to check. Gain-to-target and projected peak are estimates for
linear gain alone. This does not apply gain, limiting, loudness normalization
or codec preview. Save a named JSON report if you need to keep the result.

## CLI

```powershell
tunemoves check-loudness .\master.wav
tunemoves check-loudness .\master.wav --target-lufs -14 --ceiling-dbtp -1 -o .\check.json
```

The targets in this example are configurable, not a recommendation for every
destination. Use `--ffmpeg` to select a local executable explicitly. An existing
report is not overwritten. The scan is bounded to 2 GiB or one hour.

TuneMoves uses the input values from FFmpeg's
[loudnorm filter](https://ffmpeg.org/ffmpeg-filters.html#loudnorm);
the filter output is discarded. The report describes the WAV you chose,
not a compressed delivery file or what a platform may do after upload.
