# Check render readiness

Use **Audio > Check render readiness** to check the open TuneMoves project in
the background, without rendering or changing it. To check a proposed WAV path,
a different sample rate or a named section, use the CLI:

    tunemoves render-check score.tunemoves.json
    tunemoves render-check score.tunemoves.json --output renders/new.wav
    tunemoves render-check score.tunemoves.json --section SECTION_UUID --tail 0

The result describes one project revision and the assigned-track stereo WAV
workflow. It checks the clip sources and frozen prints the current mix actually
needs, their saved checksums and WAV format, frozen-print freshness and sample
rate, along with instrument assignments, local instrument files and known
render limits. A muted main bus does not hide an audible auxiliary send.
Muted, non-soloed and empty tracks are listed as skipped. A section uses the
same source requirements as a real section render, including effect pre-roll.

With an output path, the check catches existing files, protected input paths,
cache conflicts and insufficient free space for the staged WAV. The cache and
output directories are not created. A render may require additional space
for instrument work, and a read-only check cannot prove write permissions.
The desktop checks the project's own sample rate. The CLI defaults to 48 kHz
like the render command; use matching options for both.

The CLI emits JSON, with an exit code of 0 if no blocker was found, or 2 if
the check found a blocker or rejected the arguments. Reports may contain local
paths and project labels. Review before sharing. This is not a listening or
hardware test: FluidSynth, the VST3 worker and plug-ins are not launched; a
clear result means no known blocker was found, not that a render is guaranteed.
