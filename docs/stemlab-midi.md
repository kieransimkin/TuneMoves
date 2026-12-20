# Review a StemLab transcription

StemLab performs the analysis; TuneMoves supervises the local worker and
doesn't install models or download weights. Record or select the actual
source WAV (or another StemLab-supported audio file).

## Start from TuneMoves

Open **Audio > Transcribe audio with StemLab**, choose the audio file, one installed
model and a results folder, then run. Basic Pitch runs on CPU; the piano models
use their installed runtime. Choose a trusted local Python or, on Dragon, the
existing `Z:\My Songs\Tools\StemLab.ps1` launcher. Set `STEMLAB_LAUNCHER` or
`STEMLAB_PYTHON` to avoid choosing it each time. With neither set, TuneMoves looks
for the installed `stemlab` command on PATH. Do not select a script you don't trust.

A fresh job folder contains native evidence under `midi/` and a local
`transcription-job.json` receipt. **Cancel audio job** stops the supervised
worker. Failure, timeout, and cancellation preserve diagnostics and never
modify the score. A successful note-free result is reported separately.
For a valid candidate the desktop opens review, but never inserts it
automatically. If the project changes meanwhile, reopen the saved report
when ready rather than applying it to a different score.

```sh
tunemoves stemlab-transcribe recording.wav take-job --model basic_pitch --timeout 900
```

Use `--launcher` or `--python` for a trusted installed runtime, and
`--backend-python` if the selected model is installed in a separate environment.
The wrapper caps input files at 512 MiB and the worker deadline at 30 minutes.
A forced app exit can leave a running-status receipt; partial jobs are not
automatically resumed or applied.

## Import an existing native report

You can still run the native StemLab worker directly, targeting the exact file
rather than a different stem. On Dragon, use the existing launcher:

```powershell
& 'Z:\My Songs\Tools\StemLab.ps1' midi recording.wav --output take-analysis --model basic_pitch --device cpu --no-plots --strict
```

Elsewhere use the installed `stemlab midi` CLI and its documented
`--backend-python` option if the selected model needs another environment.
Use a new output directory. No model download is needed for this review.
Keep `report.json`, `manifest.json`, and the candidate's native MIDI together.

1. Open **Audio > Review StemLab transcription**. Choose `report.json`, an
   individual completed candidate and the exact audio that candidate analyzed.
2. Click **Verify source and review notes**. The result shows detected pitches,
   velocities and source seconds for up to 200 notes. Candidates are estimates.
   If using a stem from a multi-model report, select that exact stem, not the mix.
3. Enter the project tick where the analyzed file starts. For a full-length
   recorded clip use its start tick. This does not compensate for recording
   latency or infer where trimmed audio belongs. Click **Insert reviewed MIDI**.
4. Audition and correct the new tracks in the score, assign an instrument, and
   export or render normally. A single Undo removes the whole insertion.

The importer checks the report and native MIDI bytes against the local StemLab
manifest and verifies the candidate's audio hash. The manifest is an integrity
check, not a signature or proof that a model is accurate. Preserve those files
if you want to revisit the reference. Inserted tracks retain candidate, audio,
report and MIDI fingerprints and the original audio clock. MIDI channel
performance (notes, programs, pitch bends, pedals and other channel controls)
is mapped by elapsed source time into the **existing** TuneMoves tempo map;
the generated MIDI's tempo is not treated as detected musical tempo. No global
time signature, source audio, project file, or analysis artifact is changed.
SysEx and non-channel metadata are not inserted. Placement rounds to the nearest
project tick with a minimum one-tick note. Short tails beyond the source are
flagged and retained; unsupported or inconsistent MIDI is rejected, not repaired.

The CLI first lists candidates and the report fingerprint, then creates a new
project only after explicit selection. Replace REPORT_SHA with the listed value:

```sh
tunemoves stemlab-midi-review take-analysis/report.json
tunemoves stemlab-midi-import song.tunemoves.json take-analysis/report.json --source recording.wav --candidate 0 --report-sha REPORT_SHA --start-tick 0 -o reviewed.tunemoves.json
```

Review is distinct from model execution. This is not live conversion, automatic
audio/score alignment, or a guarantee of transcription accuracy.
