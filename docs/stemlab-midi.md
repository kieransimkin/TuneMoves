# Review a StemLab transcription

StemLab performs the analysis; TuneMoves does not install or run a model during
review. Record or select the exact source WAV (or another StemLab-supported
audio file). Run the native StemLab MIDI worker in its compatible environment,
targeting that file rather than a mix or a different stem. On Dragon, use the
qualified project launcher to select the installed Basic Pitch worker:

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

Native model execution is separate. This is not live conversion, audio/score
alignment, confidence-based correction, or a guarantee of transcription accuracy.
