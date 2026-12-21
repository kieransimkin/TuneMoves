"""TuneMoves's headless entry point; GUI and native runtimes are lazy imports."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import create_demo_project, load_project, new_project, save_project
from .midi import export_midi, import_midi


def _output(value) -> None:
    print(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tunemoves", description="TuneMoves · DanceFlow MIDI composition and rendering")
    parser.add_argument("--version", action="version", version=f"TuneMoves {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("doctor", help="Show installed capabilities without network/device access")
    for name in ("new", "demo"):
        command = commands.add_parser(name, help="Create a project" if name == "new" else "Create the original demonstration project")
        command.add_argument("destination", type=Path)
        command.add_argument("--force", action="store_true")
        if name == "new":
            command.add_argument("--title", default="Untitled")
            command.add_argument("--bpm", type=float, default=120.0)
    for name in ("import-midi", "export-midi"):
        command = commands.add_parser(name)
        command.add_argument("source", type=Path)
        command.add_argument("destination", type=Path)
        command.add_argument("--force", action="store_true")
        if name == "export-midi":
            command.add_argument("--type", type=int, choices=(0, 1), default=1)
        command.add_argument("--text-encoding", choices=("latin1", "utf-8"),
                             default="latin1" if name == "import-midi" else None)
    show = commands.add_parser("show", help="Inspect a saved project")
    show.add_argument("project", type=Path)
    notes = commands.add_parser("notes", help="List revision-scoped note IDs and editable values")
    notes.add_argument("project", type=Path)
    notes.add_argument("--track", help="Track UUID; omit to list every track")
    beats = commands.add_parser("beat-grid-analyze", help="Run local StemLab beat analysis for a locked WAV")
    beats.add_argument("project", type=Path)
    beats.add_argument("job_dir", type=Path, help="New folder for the report and receipt")
    beats.add_argument("--track", required=True)
    beats.add_argument("--clip", required=True)
    beats.add_argument("--min-bpm", type=int, default=60)
    beats.add_argument("--max-bpm", type=int, default=200)
    beats.add_argument("--detector", choices=("classical", "beat_this"), default="classical")
    beats.add_argument("--device", choices=("cuda", "cpu"), default="cuda", help="Beat This! device; no fallback")
    beats.add_argument("--timeout", type=int, default=300)
    beat_runtime = beats.add_mutually_exclusive_group()
    beat_runtime.add_argument("--python", type=Path)
    beat_runtime.add_argument("--launcher", type=Path)
    for name in ("beat-grid-candidates", "beat-grid-review", "beat-grid-apply"):
        grid = commands.add_parser(name, help="Review a source-bound StemLab beat grid")
        grid.add_argument("project", type=Path)
        grid.add_argument("report", type=Path)
        grid.add_argument("--track", required=True)
        grid.add_argument("--clip", required=True)
        if name != "beat-grid-candidates":
            grid.add_argument("--candidate", type=int, required=True, help="Zero-based candidate index")
            grid.add_argument("--start-index", type=int, required=True, help="Zero-based source event index")
            phase = grid.add_mutually_exclusive_group(required=True)
            phase.add_argument("--project-beat", type=int, help="Zero-based project quarter index")
            phase.add_argument("--project-bar", type=int, help="One-based authored bar for a reported downbeat")
            beat_unit = grid.add_mutually_exclusive_group()
            beat_unit.add_argument("--notated-beats", action="store_true",
                                   help="Fit authored beat units instead of quarters; requires --project-bar")
            beat_unit.add_argument("--grouped-beats", action="store_true",
                                   help="Fit authored beat group starts; requires --project-bar")
            grid.add_argument("--suggest-meter-unit", type=int, choices=(2, 4, 8, 16),
                              help="Review meter using this beat denominator; requires --project-bar")
            grid.add_argument("--allow-meter-changes", action="store_true",
                              help="Allow sustained meter changes; requires --suggest-meter-unit")
        if name == "beat-grid-apply":
            grid.add_argument("--expected-preview", required=True)
            grid.add_argument("--output", type=Path, required=True)
    edit = commands.add_parser("edit", help="Apply validated musical commands to a saved project")
    edit.add_argument("project", type=Path)
    edit.add_argument("--commands", type=Path, required=True, help="One JSON command or an ordered array")
    edit.add_argument("--output", "-o", type=Path, required=True)
    edit.add_argument("--expected-revision", type=int)
    edit.add_argument("--force", action="store_true")
    audio = commands.add_parser("import-audio", help="Add a non-destructive PCM WAV clip")
    audio.add_argument("project", type=Path)
    audio.add_argument("source", type=Path)
    audio.add_argument("--track", help="Existing empty/audio track UUID; omit to create a track")
    audio.add_argument("--start-tick", type=int, default=0)
    audio.add_argument("--output", "-o", type=Path, required=True)
    audio.add_argument("--force", action="store_true")
    take = commands.add_parser("import-take", help="Verify and place a generated take on a new track")
    take.add_argument("project", type=Path)
    take.add_argument("receipt", type=Path, help="Take directory or take.json")
    take.add_argument("--start-tick", type=int, default=0)
    take.add_argument("--name")
    take.add_argument("--output", "-o", type=Path, required=True)
    take.add_argument("--force", action="store_true")
    relink = commands.add_parser("relink-audio", help="Relink an unchanged source by asset UUID")
    relink.add_argument("project", type=Path)
    relink.add_argument("asset_id")
    relink.add_argument("source", type=Path)
    relink.add_argument("--output", "-o", type=Path, required=True)
    relink.add_argument("--force", action="store_true")
    assign = commands.add_parser("assign-soundfont", help="Save a verified SoundFont instrument assignment")
    assign.add_argument("project", type=Path)
    assign.add_argument("--track", required=True, help="Track UUID or all")
    assign.add_argument("--soundfont", type=Path, required=True)
    assign.add_argument("--bank", type=int, default=0, help="Zero-based MIDI bank")
    assign.add_argument("--program", type=int, default=0, help="Zero-based MIDI program")
    assign.add_argument("--channel", type=int, default=0, help="Zero-based MIDI channel")
    assign.add_argument("--output", "-o", type=Path, required=True)
    assign.add_argument("--force", action="store_true")
    scan = commands.add_parser("vst-scan", help="Enumerate local VST3 paths; optionally load names in workers")
    scan.add_argument("roots", nargs="*", type=Path)
    scan.add_argument("--probe", action="store_true", help="Explicitly load each discovered plugin")
    scan.add_argument("--python", type=Path)
    scan.add_argument("--timeout", type=float, default=60)
    status = commands.add_parser("vst-status", help="Check saved VST3 assignments without executing plugins")
    status.add_argument("project", type=Path)
    relink = commands.add_parser("relink-vst3", help="Relink a byte-identical VST3 while preserving state")
    relink.add_argument("project", type=Path)
    relink.add_argument("--track", required=True)
    relink.add_argument("--plugin", required=True, type=Path)
    relink.add_argument("--output", "-o", required=True, type=Path)
    relink.add_argument("--force", action="store_true")
    vst = commands.add_parser("assign-vst3", help="Capture instrument state into a saved project")
    vst.add_argument("project", type=Path)
    vst.add_argument("--track", required=True)
    vst.add_argument("--plugin", required=True, type=Path)
    vst.add_argument("--name", required=True)
    vst.add_argument("--preset", type=Path)
    vst.add_argument("--python", type=Path)
    vst.add_argument("--timeout", type=float, default=60)
    vst.add_argument("--output", "-o", required=True, type=Path)
    vst.add_argument("--force", action="store_true")
    timeline = commands.add_parser("timeline", help="Export a shared-timeline presentation snapshot")
    timeline.add_argument("project", type=Path)
    timeline.add_argument("--output", "-o", type=Path, required=True)
    timeline.add_argument("--force", action="store_true")
    render = commands.add_parser("render", help="Render assigned instruments with caching, or use a single SoundFont")
    render.add_argument("project", type=Path)
    render.add_argument("output", type=Path)
    render.add_argument("--soundfont", type=Path, help="Legacy full-MIDI SoundFont route; omit to use track assignments")
    render.add_argument("--fluidsynth", type=Path)
    render.add_argument("--vst-python", type=Path, help="Separate native Pedalboard interpreter")
    render.add_argument("--sample-rate", type=int, choices=(44100, 48000, 88200, 96000), default=48000)
    render.add_argument("--timeout", type=float, default=300)
    render.add_argument("--tail", type=float, default=2.0, help="Assigned-instrument release tail in seconds")
    render.add_argument("--cache-dir", type=Path, help="Assigned-instrument render cache directory")
    from .render.spatial import FORMATS
    render.add_argument("--spatial", choices=FORMATS, help="24-bit spatial PCM or experimental ADM object interchange")
    from .render.resample import RESAMPLERS
    from .render.stereo_wav import ENCODINGS
    render.add_argument("--encoding", choices=ENCODINGS, default="pcm16")
    render.add_argument("--resampler", choices=RESAMPLERS, default="linear")
    render.add_argument("--master-gain-db", type=float, default=0.0)
    render.add_argument("--force", action="store_true")
    render.add_argument("--section", help="Export this arrangement section UUID as exact stereo PCM")
    check = commands.add_parser("render-check", help="Check stereo render readiness without launching instruments")
    check.add_argument("project", type=Path)
    check.add_argument("--output", type=Path, help="Check this prospective WAV destination without writing it")
    check.add_argument("--force", action="store_true", help="Allow an existing non-source WAV in the check")
    check.add_argument("--sample-rate", type=int, choices=(44100, 48000, 88200, 96000), default=48000)
    check.add_argument("--tail", type=float, default=2.0)
    check.add_argument("--encoding", choices=ENCODINGS, default="pcm16")
    check.add_argument("--resampler", choices=RESAMPLERS, default="linear")
    check.add_argument("--section")
    check.add_argument("--cache-dir", type=Path)
    check.add_argument("--fluidsynth", type=Path)
    check.add_argument("--vst-python", type=Path)
    verify_stems = commands.add_parser("verify-stems", help="Check a full or section mix-stem folder or ZIP")
    verify_stems.add_argument("source", type=Path)
    pack_stems = commands.add_parser("pack-stems", help="Package a verified mix-stem folder as an ordinary ZIP")
    pack_stems.add_argument("directory", type=Path)
    pack_stems.add_argument("destination", type=Path, help="New .zip outside the source export folder")
    restore_stems = commands.add_parser("restore-stems", help="Restore a verified mix-stem ZIP to a fresh folder")
    restore_stems.add_argument("source", type=Path)
    restore_stems.add_argument("destination", type=Path, help="New folder in an existing directory")
    stem_project = commands.add_parser("stem-project", help="Preview or create a new editable session from a stem folder")
    stem_project.add_argument("directory", type=Path)
    stem_project.add_argument("--start-at-zero", action="store_true", help="Rebase an exported section to sample zero")
    stem_project_mode = stem_project.add_mutually_exclusive_group(required=True)
    stem_project_mode.add_argument("--preview", action="store_true")
    stem_project_mode.add_argument("--output", "-o", type=Path, help="New .json project outside the handoff folder")
    stems = commands.add_parser("export-stems", help="Print aligned direct tracks and buses with a reference master")
    stems.add_argument("project", type=Path)
    stems.add_argument("directory", type=Path, help="New folder in an existing directory")
    stems.add_argument("--section", help="Export just this arrangement section UUID")
    stems.add_argument("--sample-rate", type=int, choices=(44100, 48000, 88200, 96000))
    stems.add_argument("--tail", type=float, default=2.0)
    stems.add_argument("--master-gain-db", type=float, default=0.0)
    stems.add_argument("--cache-dir", type=Path)
    stems.add_argument("--fluidsynth", type=Path)
    stems.add_argument("--vst-python", type=Path)
    stems.add_argument("--timeout", type=float, default=300)
    stems.add_argument("--resampler", choices=RESAMPLERS, default="linear")
    commands.add_parser("recovery-list", help="List local unsaved project checkpoints")
    recovered = commands.add_parser("recovery-restore", help="Save a checkpoint as a new project file")
    recovered.add_argument("session")
    recovered.add_argument("--output", "-o", required=True, type=Path)
    bundle_pack = commands.add_parser("bundle-pack", help="Create a portable ZIP of the project and its media")
    bundle_pack.add_argument("project", type=Path)
    bundle_pack.add_argument("archive", type=Path)
    bundle_pack.add_argument("--soundfonts", action="store_true", help="Include locally assigned SoundFont files")
    bundle_check = commands.add_parser("bundle-verify", help="Verify a project bundle without extracting it")
    bundle_check.add_argument("archive", type=Path)
    bundle_restore = commands.add_parser("bundle-restore", help="Restore into a new project folder")
    bundle_restore.add_argument("archive", type=Path)
    bundle_restore.add_argument("destination", type=Path)
    automation_batch = commands.add_parser("automation-batch", help="Preview or apply a batch of mix automation points")
    automation_batch.add_argument("project", type=Path)
    automation_batch.add_argument("--command", dest="batch_command", type=Path, required=True,
                                  help="One batch_mix_automation JSON object")
    automation_batch.add_argument("--expected-revision", type=int, help="Optional revision returned by preview")
    batch_mode = automation_batch.add_mutually_exclusive_group(required=True)
    batch_mode.add_argument("--preview", action="store_true", help="Report the before/after changes without saving")
    batch_mode.add_argument("--output", "-o", type=Path, help="Save to a new project without replacing the input")
    section_list = commands.add_parser("section-list", help="List the named arrangement sections")
    section_list.add_argument("project", type=Path)
    section_set = commands.add_parser("section-set", help="Add or update a named arrangement section")
    section_remove = commands.add_parser("section-remove", help="Remove a section without changing notes or audio")
    section_copy = commands.add_parser("section-duplicate", help="Copy complete notes and clips to an empty section")
    section_move = commands.add_parser("section-move", help="Move a section and its notes and clips to a clear range")
    for section in (section_set, section_remove, section_copy, section_move):
        section.add_argument("project", type=Path)
        section.add_argument("--id", required=section is not section_set, help="Existing section UUID")
        section.add_argument("--output", "-o", required=True, type=Path, help="New project file")
    section_set.add_argument("--name", required=True)
    section_set.add_argument("--start-tick", type=int, required=True)
    section_set.add_argument("--end-tick", type=int, required=True)
    section_copy.add_argument("--name", required=True)
    section_copy.add_argument("--start-tick", type=int, required=True)
    section_move.add_argument("--start-tick", type=int, required=True)
    for operation in (section_copy, section_move):
        operation.add_argument("--include-controls", action="store_true",
                               help="Transfer closed MIDI controller gestures with matching explicit entry states")
    section_clear = commands.add_parser("section-clear", help="Preview or clear complete notes and clips in a section")
    section_clear.add_argument("project", type=Path)
    section_clear.add_argument("--id", required=True, help="Existing section UUID")
    section_clear.add_argument("--remove-marker", action="store_true")
    section_clear.add_argument("--expected-revision", type=int, help="Optional revision returned by preview")
    clear_mode = section_clear.add_mutually_exclusive_group(required=True)
    clear_mode.add_argument("--preview", action="store_true", help="Report track and content counts without saving")
    clear_mode.add_argument("--output", "-o", type=Path, help="Save to a new project without replacing the input")
    gap = commands.add_parser("insert-bars", help="Preview or ripple-insert empty bars before existing content")
    gap.add_argument("project", type=Path)
    gap.add_argument("--before-bar", type=int, required=True, help="One-based bar number")
    gap.add_argument("--bars", type=int, required=True, help="Number of whole bars to insert")
    gap.add_argument("--expected-revision", type=int, help="Optional revision returned by preview")
    gap_mode = gap.add_mutually_exclusive_group(required=True)
    gap_mode.add_argument("--preview", action="store_true", help="Review effects without saving")
    gap_mode.add_argument("--output", "-o", type=Path, help="Save to a new project without replacing input")
    remove_bars = commands.add_parser("remove-empty-bars", help="Preview or close a verified empty range")
    remove_bars.add_argument("project", type=Path)
    remove_bars.add_argument("--first-bar", type=int, required=True, help="One-based first empty bar")
    remove_bars.add_argument("--bars", type=int, required=True, help="Number of whole empty bars to remove")
    remove_bars.add_argument("--expected-revision", type=int, help="Optional revision returned by preview")
    for bars_editor in (gap, remove_bars):
        bars_editor.add_argument("--retime-automation", action="store_true",
                                 help="Opt in to retiming eligible mix and spatial curves with a hold")
    remove_mode = remove_bars.add_mutually_exclusive_group(required=True)
    remove_mode.add_argument("--preview", action="store_true", help="Review effects without saving")
    remove_mode.add_argument("--output", "-o", type=Path, help="Save to a new project without replacing input")
    freeze = commands.add_parser("freeze-track", help="Render a reversible pre-fader instrument print")
    thaw = commands.add_parser("thaw-track", help="Restore an instrument without deleting its print")
    relocate = commands.add_parser("relink-frozen", help="Relink a byte-identical frozen WAV")
    for operation in (freeze, thaw, relocate):
        operation.add_argument("project", type=Path)
        operation.add_argument("--track", required=True, help="Track UUID from show or timeline")
        operation.add_argument("--output", "-o", type=Path, required=True, help="New project file")
    freeze.add_argument("--wav", type=Path, required=True, help="New PCM WAV beside the project or in a media folder")
    freeze.add_argument("--tail", type=float, default=2.0)
    freeze.add_argument("--fluidsynth", type=Path)
    freeze.add_argument("--vst-python", type=Path)
    relocate.add_argument("--wav", type=Path, required=True)
    history = commands.add_parser("generation-history", help="List and recover local generation jobs")
    history.add_argument("--limit", type=int, default=50)
    history.add_argument("--offset", type=int, default=0)
    history.add_argument("--no-recover", action="store_true", help="List without checking interrupted jobs")
    probe = commands.add_parser("probe-local", help="Check local ACE-Step without loading weights")
    probe.add_argument("output", type=Path, help="Prospective new take directory")
    probe.add_argument("--python", type=Path, required=True)
    probe.add_argument("--ace-root", type=Path, required=True)
    probe.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    stable = commands.add_parser("generate-stable", help="Generate local Stable Audio 3 music or SFX")
    stable.add_argument("output", type=Path, help="New take directory")
    stable.add_argument("--python", type=Path, required=True, help="Stable Audio environment Python")
    stable.add_argument("--model-cache", type=Path, required=True, help="Existing Hugging Face Hub cache")
    stable.add_argument("--model", choices=("small-music", "small-sfx"), default="small-sfx")
    stable.add_argument("--prompt", required=True)
    stable.add_argument("--seconds", type=int, default=8)
    stable.add_argument("--steps", type=int, default=8)
    stable.add_argument("--seed", type=int, default=42)
    stable.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    stable.add_argument("--timeout", type=float, default=900)
    local = commands.add_parser("generate-local", help="Generate one local ACE-Step music take")
    local.add_argument("output", type=Path, help="New take directory")
    local.add_argument("--python", type=Path, required=True, help="ACE-Step environment Python")
    local.add_argument("--ace-root", type=Path, required=True, help="ACE-Step checkout and checkpoints")
    local.add_argument("--caption", required=True)
    local.add_argument("--lyrics-file", type=Path)
    local.add_argument("--seconds", type=int, default=15)
    local.add_argument("--seed", type=int, default=42)
    local.add_argument("--bpm", type=int)
    local.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    local.add_argument("--no-offload", action="store_true")
    local.add_argument("--offload-dit", action="store_true",
                       help="Load the diffusion model onto CUDA only for its generation stage")
    local.add_argument("--timeout", type=float, default=900)
    stemlab = commands.add_parser("stemlab-command", help="Print the reviewed argv for a separate Stemlab worker")
    stemlab.add_argument("source", type=Path)
    stemlab.add_argument("output", type=Path)
    stemlab.add_argument("--python", type=Path)
    stemlab.add_argument("--profile", choices=("fast", "practical", "full"), default="fast")
    context = commands.add_parser("note-context", help="Export only the selected MIDI note context")
    context.add_argument("project", type=Path)
    context.add_argument("--track", required=True)
    context.add_argument("--start-tick", required=True, type=int)
    context.add_argument("--end-tick", required=True, type=int)
    context.add_argument("--channel", required=True, type=int, help="MIDI channel 1-16")
    context.add_argument("--output", "-o", type=Path)
    for name, help_text in (("note-preview", "Show what a bounded note proposal would change"),
                            ("note-apply", "Apply an explicitly reviewed proposal to a new project")):
        notes = commands.add_parser(name, help=help_text)
        notes.add_argument("project", type=Path)
        notes.add_argument("context", type=Path)
        notes.add_argument("proposal", type=Path)
        if name == "note-apply":
            notes.add_argument("--review-sha", required=True)
            notes.add_argument("--output", "-o", required=True, type=Path)
    transcribe = commands.add_parser("stemlab-transcribe", help="Run an installed local StemLab MIDI model")
    transcribe.add_argument("source", type=Path)
    transcribe.add_argument("job_dir", type=Path, help="New output folder for evidence and diagnostics")
    runtime = transcribe.add_mutually_exclusive_group()
    runtime.add_argument("--python", type=Path)
    runtime.add_argument("--launcher", type=Path, help="Trusted local PowerShell StemLab launcher")
    transcribe.add_argument("--backend-python", type=Path)
    from .integrations.stemlab_job import MODELS
    transcribe.add_argument("--model", choices=MODELS, default="basic_pitch")
    transcribe.add_argument("--timeout", type=int, default=900)
    review = commands.add_parser("stemlab-midi-review", help="List completed candidates without changing a score")
    review.add_argument("report", type=Path)
    apply = commands.add_parser("stemlab-midi-import", help="Insert an explicitly reviewed MIDI candidate")
    apply.add_argument("project", type=Path)
    apply.add_argument("report", type=Path)
    apply.add_argument("--source", required=True, type=Path, help="Exact audio transcribed by StemLab")
    apply.add_argument("--candidate", required=True, type=int, help="Candidate index shown by stemlab-midi-review")
    apply.add_argument("--report-sha", required=True, help="Report SHA shown by stemlab-midi-review")
    apply.add_argument("--start-tick", required=True, type=int)
    apply.add_argument("--output", "-o", required=True, type=Path, help="New project file; never overwritten")
    play = commands.add_parser("play-midi", help="Send project MIDI to an explicitly selected output")
    play.add_argument("project", type=Path)
    play.add_argument("--output", required=True, help="Exact MIDI port name")
    play.add_argument("--start-tick", type=int)
    play.add_argument("--end-tick", type=int, help="Exclusive end; omit to play through the score end")
    play.add_argument("--start-bar", type=int, help="First authored bar, numbered from 1")
    play.add_argument("--end-bar", type=int, help="Stop before this authored bar")
    play.add_argument("--section", help="Exact arrangement section name or ID")
    play.add_argument("--passes", type=int, default=1, help="Total plays of this range, including the first")
    play.add_argument("--midi-clock", action="store_true", help="Send MIDI Clock; explicitly re-cue the receiving device before every pass")
    play.add_argument("--no-chase", action="store_true")
    follow = commands.add_parser("follow-midi", help="Play score MIDI from an external MIDI Clock")
    follow.add_argument("project", type=Path)
    follow.add_argument("--input", required=True, help="Exact MIDI clock input name")
    follow.add_argument("--output", required=True, help="Exact MIDI performance output name")
    follow.add_argument("--start-tick", type=int)
    follow.add_argument("--end-tick", type=int)
    follow.add_argument("--start-bar", type=int)
    follow.add_argument("--end-bar", type=int)
    follow.add_argument("--section", help="Exact arrangement section name or ID")
    follow.add_argument("--seconds", type=float, default=300, help="Maximum armed time in seconds")
    follow.add_argument("--clock-timeout", type=float, default=1, help="Stop when running clock is missing")
    follow.add_argument("--no-chase", action="store_true")
    record = commands.add_parser("record-midi", help="Record one selected MIDI input into a new project copy")
    record.add_argument("project", type=Path)
    record.add_argument("--input", required=True)
    record.add_argument("--seconds", type=float, required=True)
    record.add_argument("--start-tick", type=int, default=0)
    record.add_argument("--name", default="Recorded MIDI take")
    record.add_argument("--output", "-o", type=Path, required=True)
    loudness = commands.add_parser("check-loudness", help="Measure a local WAV without changing it")
    loudness.add_argument("wav", type=Path)
    loudness.add_argument("--ffmpeg", type=Path, help="Explicit path to a local FFmpeg executable")
    loudness.add_argument("--target-lufs", type=float, help="Compare against this integrated loudness")
    loudness.add_argument("--ceiling-dbtp", type=float, help="Compare against this estimated true-peak ceiling")
    loudness.add_argument("--output", "-o", type=Path, help="Optional new JSON report file")
    commands.add_parser("midi-ports", help="Enumerate native MIDI ports (optional midi-devices extra)")
    commands.add_parser("providers", help="List installed FlowProviders music/audio capability records")
    gui = commands.add_parser("gui", help="Open the optional desktop workspace")
    gui.add_argument("project", nargs="?", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            parser.print_help()
        elif args.command == "doctor":
            from .diagnostics import report
            _output(report())
        elif args.command in {"new", "demo"}:
            project = new_project(args.title, args.bpm) if args.command == "new" else create_demo_project()
            print(save_project(project, args.destination, overwrite=args.force))
        elif args.command == "import-midi":
            print(save_project(import_midi(args.source, text_encoding=args.text_encoding),
                               args.destination, overwrite=args.force))
        elif args.command == "export-midi":
            print(export_midi(load_project(args.source), args.destination,
                              file_type=args.type, overwrite=args.force, text_encoding=args.text_encoding))
        elif args.command == "show":
            project = load_project(args.project)
            _output({"title": project.title, "id": project.id, "revision": project.revision,
                     "ticks_per_beat": project.ticks_per_beat, "duration_seconds": project.duration_seconds,
                     "tracks": [{"id": track.id, "name": track.name, "events": len(track.events),
                                 "notes": len(track.notes()), "instrument": track.instrument,
                                 "mixer": track.metadata.get("mixer", {}),
                                 "spatial": track.metadata.get("spatial", {}),
                                 "audio_clips": track.metadata.get("audio_clips", []),
                                 "audio_crossfades": track.metadata.get("audio_crossfades", [])}
                                for track in project.tracks],
                     "audio_assets": [asset for asset in project.assets if asset.get("kind") == "audio_wav"],
                     "tempos": [change.to_dict() for change in project.tempo_changes]})
        elif args.command == "notes":
            from .integrations.timeline import project_snapshot
            project = load_project(args.project)
            lanes = project_snapshot(project)["lanes"]
            if args.track:
                lanes = [lane for lane in lanes if lane["id"] == args.track]
                if not lanes:
                    raise ValueError("Track ID was not found in the project.")
            _output({"project_id": project.id, "revision": project.revision,
                     "ticks_per_beat": project.ticks_per_beat, "tracks": lanes})
        elif args.command == "beat-grid-analyze":
            from .integrations.stemlab_beat_job import StemlabBeatJob

            job = StemlabBeatJob(load_project(args.project), args.track, args.clip, args.job_dir,
                                 python=args.python, launcher=args.launcher, min_bpm=args.min_bpm,
                                 max_bpm=args.max_bpm, timeout_seconds=args.timeout,
                                 detector=args.detector, device=args.device)
            _output(job.run().to_dict())
        elif args.command in {"beat-grid-candidates", "beat-grid-review", "beat-grid-apply"}:
            from .core.commands import ProjectSession
            from .core.beat_grid import locked_clip
            from .integrations.stemlab_beat_grid import candidate_anchors, preview_grid, read_evidence

            project = load_project(args.project)
            evidence = read_evidence(project, args.track, args.clip, args.report)
            if args.command == "beat-grid-candidates":
                clip, asset = locked_clip(project, args.track, args.clip)
                _output({"estimated": True, "candidates": [
                    {"index": index, "label": candidate.label, "source_samples": candidate.samples,
                     "downbeat_anchors": [{"event_index": beat, "downbeat_source_sample": estimate}
                                           for beat, estimate in candidate_anchors(clip, asset, candidate).items()]}
                    for index, candidate in enumerate(evidence.candidates)
                ]})
            else:
                result, command = preview_grid(project, args.track, args.clip, evidence,
                                               args.candidate, args.start_index, args.project_beat,
                                               project_bar=args.project_bar, notated_beats=args.notated_beats,
                                               grouped_beats=args.grouped_beats,
                                               suggest_meter_unit=args.suggest_meter_unit,
                                               allow_meter_changes=args.allow_meter_changes)
                if args.command == "beat-grid-review":
                    _output(result)
                else:
                    if args.expected_preview != result["preview_sha256"]:
                        raise ValueError("Preview no longer matches the project, report or phase. Review again.")
                    print(save_project(ProjectSession(project).apply(command, project.revision), args.output))
        elif args.command == "edit":
            from .core.commands import ProjectSession
            from .desktop.controller import MAX_COMMAND_BYTES, command_json
            if args.commands.stat().st_size > MAX_COMMAND_BYTES:
                raise ValueError("Command document exceeds the 128 KiB limit.")
            data = command_json(args.commands.read_text(encoding="utf-8"))
            edits = data if isinstance(data, list) else [data]
            if not 1 <= len(edits) <= 1000:
                raise ValueError("Provide between 1 and 1000 commands.")
            session = ProjectSession(load_project(args.project))
            if args.expected_revision is not None and args.expected_revision != session.revision:
                raise ValueError("Project revision changed; inspect the current project before editing.")
            # Work on a detached session; a later rejected command never writes a partial file.
            for index, command in enumerate(edits):
                if (index and isinstance(command, dict) and command.get("type")
                        in {"update_note", "delete_note", "transpose", "quantize"}):
                    raise ValueError("Run note-ID edits from a freshly inspected revision; "
                                     "they cannot follow another command in the same CLI file.")
                session.apply(command, expected_revision=session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "import-audio":
            from uuid import uuid4
            from .core.arrangement import import_command
            from .core.commands import ProjectSession
            session = ProjectSession(load_project(args.project))
            track_id = args.track or str(uuid4())
            command = import_command(args.source, track_id, args.start_tick)
            if args.track is None:
                session.apply({"type": "add_track", "name": args.source.stem, "track_id": track_id}, session.revision)
            session.apply(command, session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "import-take":
            from .core.commands import ProjectSession
            from .core.takes import inspect_take

            project = load_project(args.project)
            take = inspect_take(args.receipt)
            if args.output.resolve() == args.project.resolve():
                raise ValueError("Save a copy when importing a take; the source project is preserved.")
            receipt_path = args.receipt / "take.json" if args.receipt.is_dir() else args.receipt
            if args.output.resolve() == receipt_path.resolve():
                raise ValueError("Output must not replace the generated take receipt.")
            session = ProjectSession(project)
            updated = session.apply(take.import_command(args.start_tick, name=args.name), project.revision)
            print(save_project(updated, args.output, overwrite=args.force))
        elif args.command == "relink-audio":
            from .core.arrangement import audio_assets, inspect_audio
            from .core.commands import ProjectSession
            session = ProjectSession(load_project(args.project))
            original = audio_assets(session.project).get(args.asset_id)
            if original is None:
                raise ValueError("Unknown audio asset ID.")
            replacement = inspect_audio(args.source, asset_id=original.id)
            if replacement.sha256 != original.sha256:
                raise ValueError("Relinking requires identical audio source bytes.")
            session.apply({"type": "relink_audio", "asset_id": original.id, "path": replacement.path}, session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "vst-scan":
            from .instruments.vst3 import discover_plugins, inspect_plugin
            records = []
            for path in discover_plugins(args.roots or None):
                record = {"path": str(path)}
                if args.probe:
                    try:
                        record.update(inspect_plugin(path, python=args.python, timeout=args.timeout))
                    except (OSError, ValueError, RuntimeError) as error:
                        record["error"] = str(error)
                records.append(record)
            _output(records)
        elif args.command == "vst-status":
            from .instruments.vst3 import instrument_status

            _output(instrument_status(load_project(args.project)))
        elif args.command == "relink-vst3":
            from .core.commands import ProjectSession
            from .instruments.vst3 import relink_instrument

            output, candidate = args.output.resolve(), args.plugin.resolve()
            if output == args.project.resolve():
                raise ValueError("Write the relinked project to a separate file.")
            if output.is_relative_to(candidate):
                raise ValueError("The output project cannot overwrite or be written inside the plugin.")
            session = ProjectSession(load_project(args.project))
            track = next((row for row in session.project.tracks if row.id == args.track), None)
            if track is None:
                raise ValueError("Track ID was not found in the project.")
            replacement = relink_instrument(track.instrument, args.plugin)
            session.apply({"type": "assign_instrument", "track_id": track.id,
                           "instrument": replacement}, expected_revision=session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "assign-vst3":
            from .core.commands import ProjectSession
            from .instruments.vst3 import capture_instrument
            session = ProjectSession(load_project(args.project))
            instrument = capture_instrument(args.plugin, args.name, preset=args.preset,
                                            python=args.python, timeout=args.timeout)
            session.apply({"type": "assign_instrument", "track_id": args.track,
                           "instrument": instrument}, expected_revision=session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "assign-soundfont":
            from .core.commands import ProjectSession
            from .instruments import soundfont_instrument
            instrument = soundfont_instrument(args.soundfont, bank=args.bank,
                                               program=args.program, channel=args.channel)
            project = load_project(args.project)
            tracks = [track for track in project.tracks if args.track == "all" or track.id == args.track]
            if not tracks:
                raise ValueError("Track ID was not found in the project.")
            session = ProjectSession(project)
            for track in tracks:
                session.apply({"type": "assign_instrument", "track_id": track.id,
                               "instrument": instrument}, expected_revision=session.revision)
            print(save_project(session.project, args.output, overwrite=args.force))
        elif args.command == "timeline":
            from .integrations.timeline import project_snapshot
            from .platform.files import write_json_atomic
            if args.output.exists() and not args.force:
                raise FileExistsError(args.output)
            print(write_json_atomic(args.output, project_snapshot(load_project(args.project))))
        elif args.command in {"recovery-list", "recovery-restore"}:
            from .core.recovery import default_store

            store = default_store()
            if args.command == "recovery-list":
                items, invalid = store.list()
                _output({"checkpoints": [item.to_dict() for item in items], "unreadable": invalid})
            else:
                _output({"project": str(store.save_copy(args.session, args.output))})
        elif args.command in {"bundle-pack", "bundle-verify", "bundle-restore"}:
            from .core.bundle import pack_bundle, restore_bundle, verify_bundle

            if args.command == "bundle-pack":
                result = pack_bundle(load_project(args.project), args.archive, include_soundfonts=args.soundfonts)
            elif args.command == "bundle-verify":
                result = verify_bundle(args.archive)
            else:
                result = restore_bundle(args.archive, args.destination)
            _output(result.to_dict())
        elif args.command in {"section-list", "section-set", "section-remove", "section-duplicate", "section-move"}:
            from .core.commands import ProjectSession
            from .core.sections import sections

            project = load_project(args.project)
            result = {}
            if args.command == "section-set":
                command = {"type": "set_section", "name": args.name, "start_tick": args.start_tick,
                           "end_tick": args.end_tick, **({"section_id": args.id} if args.id else {})}
            elif args.command == "section-remove":
                command = {"type": "remove_section", "section_id": args.id}
            elif args.command == "section-duplicate":
                command = {"type": "duplicate_section", "section_id": args.id,
                           "name": args.name, "start_tick": args.start_tick, "include_controls": args.include_controls}
            elif args.command == "section-move":
                command = {"type": "move_section_contents", "section_id": args.id, "start_tick": args.start_tick,
                           "include_controls": args.include_controls}
            if args.command != "section-list":
                project = ProjectSession(project).apply(command, expected_revision=project.revision)
                result["project"] = str(save_project(project, args.output))
            _output({**result, "sections": [item.to_dict() for item in sections(project)]})
        elif args.command == "automation-batch":
            from .core.commands import ProjectSession
            from .core.mix_batch import plan_automation_batch
            from .desktop.controller import MAX_COMMAND_BYTES, command_json

            if args.batch_command.stat().st_size > MAX_COMMAND_BYTES:
                raise ValueError("Command document exceeds the 128 KiB limit.")
            batch = command_json(args.batch_command.read_text(encoding="utf-8"))
            project = load_project(args.project)
            if args.expected_revision is not None and args.expected_revision != project.revision:
                raise ValueError("Project revision changed; preview the current score again.")
            plan = plan_automation_batch(project, batch)
            result = plan.to_dict()
            if not args.preview:
                changed = ProjectSession(project).apply(batch, plan.revision)
                result["project"] = str(save_project(changed, args.output))
                result["result_revision"] = changed.revision
            _output(result)
        elif args.command in {"insert-bars", "remove-empty-bars"}:
            from .core.commands import ProjectSession
            from .core.insert_bars import plan_insert_bars, plan_remove_bars

            removing = args.command == "remove-empty-bars"
            bar = args.first_bar if removing else args.before_bar
            planner = plan_remove_bars if removing else plan_insert_bars

            project = load_project(args.project)
            if args.expected_revision is not None and args.expected_revision != project.revision:
                raise ValueError("Project revision changed; preview the current score again.")
            plan = planner(project, bar, args.bars, retime_automation=args.retime_automation)
            result = plan.to_dict()
            if not args.preview:
                command = {"type": "remove_empty_bars" if removing else "insert_bars",
                           "first_bar" if removing else "before_bar": bar, "bars": args.bars,
                           "retime_automation": args.retime_automation}
                changed = ProjectSession(project).apply(command, plan.revision)
                result["project"] = str(save_project(changed, args.output))
                result["result_revision"] = changed.revision
            _output(result)
        elif args.command == "section-clear":
            from .core.commands import ProjectSession
            from .core.section_clear import plan_section_clear

            project = load_project(args.project)
            if args.expected_revision is not None and args.expected_revision != project.revision:
                raise ValueError("Project revision changed; preview the current score again.")
            plan = plan_section_clear(project, args.id, remove_marker=args.remove_marker)
            result = plan.to_dict()
            if not args.preview:
                command = {"type": "clear_section_contents", "section_id": args.id, "remove_marker": args.remove_marker}
                changed = ProjectSession(project).apply(command, project.revision)
                result["project"] = str(save_project(changed, args.output))
                result["result_revision"] = changed.revision
            _output(result)
        elif args.command == "render-check":
            from .render.preflight import inspect_render

            result = inspect_render(
                load_project(args.project), sample_rate=args.sample_rate, tail_seconds=args.tail,
                section_id=args.section, destination=args.output, cache_dir=args.cache_dir,
                executable=args.fluidsynth, vst_python=args.vst_python, overwrite=args.force,
                encoding=args.encoding, resampler=args.resampler,
            )
            _output(result.to_dict())
            return 0 if result.ready else 2
        elif args.command == "verify-stems":
            from .render.stem_archive import verify_stem_archive
            from .render.stem_verify import verify_mix_stems

            if args.source.suffix.lower() == ".zip" and not args.source.is_dir():
                archive = verify_stem_archive(args.source)
                _output(archive.to_dict())
                return 0 if archive.verification.within_one_lsb else 2
            result = verify_mix_stems(args.source)
            _output(result.to_dict())
            return 0 if result.within_one_lsb else 2
        elif args.command == "pack-stems":
            from .render.stem_archive import pack_stem_archive

            _output(pack_stem_archive(args.directory, args.destination).to_dict())
        elif args.command == "restore-stems":
            from .render.stem_archive import restore_stem_archive

            _output(restore_stem_archive(args.source, args.destination).to_dict())
        elif args.command == "stem-project":
            from .render.stem_project import plan_stem_project, save_stem_project

            plan = plan_stem_project(args.directory, start_at_zero=args.start_at_zero)
            _output(plan.to_dict() if args.preview else save_stem_project(plan, args.output).to_dict())
        elif args.command == "export-stems":
            from .integrations.vibeflow import run_render
            from .render.stems import export_mix_stems

            project = load_project(args.project)
            result = run_render(
                export_mix_stems, project, args.directory, desktop=False,
                sample_rate=args.sample_rate or project.sample_rate, section_id=args.section,
                tail_seconds=args.tail, master_gain_db=args.master_gain_db, cache_dir=args.cache_dir,
                executable=args.fluidsynth, vst_python=args.vst_python, timeout_seconds=args.timeout,
                resampler=args.resampler,
            )
            _output(result.to_dict())
        elif args.command == "render":
            from .integrations.vibeflow import run_render

            project = load_project(args.project)
            if args.soundfont is not None:
                if args.resampler != "linear":
                    raise ValueError("Clip resampling needs assigned-track rendering; omit --soundfont.")
                if args.encoding != "pcm16":
                    raise ValueError("High-resolution export requires assigned tracks; omit --soundfont.")
                if args.section is not None:
                    raise ValueError("Section export requires assigned-track rendering; omit --soundfont.")
                from .core.freeze import FROZEN
                from .core.mix_routing import StereoStrip

                if any(FROZEN in track.metadata for track in project.tracks):
                    raise ValueError("Frozen tracks require assigned-track rendering; omit --soundfont.")

                if any(StereoStrip.from_track(track).active for track in project.tracks):
                    raise ValueError("Stereo mixer routing needs assigned tracks; omit --soundfont.")
                if any(track.metadata.get("audio_clips") for track in project.tracks):
                    raise ValueError("Legacy whole-file MIDI rendering excludes audio clips; omit --soundfont and assign instruments per track.")
                from .render.contracts import RenderRequest
                from .render.fluidsynth import FluidSynthRenderer
                if (args.cache_dir is not None or args.tail != 2.0 or args.vst_python is not None
                        or args.spatial is not None or args.master_gain_db != 0.0):
                    raise ValueError("Cache, explicit tail and VST interpreter settings require saved track assignments; omit --soundfont.")
                request = RenderRequest(project, args.output, args.soundfont,
                                        args.sample_rate, args.timeout, args.force)
                result = run_render(FluidSynthRenderer(args.fluidsynth).render, request, desktop=False)
                _output({"path": str(result.path), "sample_rate": result.sample_rate,
                         "frames": result.frames, "channels": result.channels, "backend": result.backend})
            else:
                from .render import render_project
                result = run_render(render_project, project, args.output, desktop=False, cache_dir=args.cache_dir,
                                        executable=args.fluidsynth, sample_rate=args.sample_rate,
                                        tail_seconds=args.tail, timeout_seconds=args.timeout,
                                        overwrite=args.force, vst_python=args.vst_python,
                                        spatial_format=args.spatial, master_gain_db=args.master_gain_db,
                                        encoding=args.encoding, resampler=args.resampler,
                                        **({"section_id": args.section} if args.section is not None else {}))
                _output(result.to_dict())
        elif args.command in {"freeze-track", "thaw-track", "relink-frozen"}:
            from .core.commands import ProjectSession
            from .core.freeze import FrozenTrack

            if args.output.exists() or args.output.is_symlink():
                raise FileExistsError("Choose a new project file; the original is not overwritten.")
            project = load_project(args.project)
            if args.command == "freeze-track":
                from .render.freeze import print_instrument

                if args.output.resolve() == args.wav.resolve():
                    raise ValueError("The WAV and project destinations must be different.")
                command = print_instrument(project, args.track, args.wav, tail_seconds=args.tail,
                                           executable=args.fluidsynth, vst_python=args.vst_python)
            elif args.command == "relink-frozen":
                from dataclasses import replace
                from .core.arrangement import inspect_audio

                track = next((row for row in project.tracks if row.id == args.track), None)
                freeze = FrozenTrack.from_track(track) if track else None
                if freeze is None:
                    raise ValueError("Choose an existing frozen track.")
                asset = inspect_audio(args.wav, asset_id=freeze.asset.id, expected_encoding="pcm16")
                command = {"type": "relink_frozen", "track_id": args.track,
                           "record": replace(freeze, asset=asset).to_dict()}
            else:
                command = {"type": "thaw_track", "track_id": args.track}
            result = ProjectSession(project).apply(command, expected_revision=project.revision)
            _output({"project": str(save_project(result, args.output)), "track_id": args.track,
                     **({"wav": command["record"]["asset"]["path"]} if "record" in command else {})})
        elif args.command == "generation-history":
            from .integrations.generation_history import default_history

            _output(default_history().recent(limit=args.limit, offset=args.offset,
                                             recover=not args.no_recover))
        elif args.command == "probe-local":
            from .integrations.local_music import probe_local_music

            result = probe_local_music(python=args.python, ace_root=args.ace_root,
                                       output=args.output, device=args.device)
            _output(result)
            return 0 if result["preflight_passed"] else 2
        elif args.command == "generate-stable":
            from .integrations.stable_music import StableAudioRequest, generate_stable_audio

            from .integrations.vibeflow import run_take

            request = StableAudioRequest(args.prompt, args.model, args.seconds, args.steps,
                                         args.seed, args.device)
            _output(run_take(generate_stable_audio, request, args.output, python=args.python,
                                          model_cache=args.model_cache, timeout=args.timeout))
        elif args.command == "generate-local":
            from .integrations.local_music import MusicRequest, generate_local_music

            from .integrations.vibeflow import run_take

            lyrics = ""
            if args.lyrics_file:
                with args.lyrics_file.open("rb") as source:
                    data = source.read(48001)
                if len(data) > 48000:
                    raise ValueError("Lyrics file must be at most 48000 bytes.")
                lyrics = data.decode("utf-8-sig")
            take = run_take(
                generate_local_music,
                MusicRequest(args.caption, lyrics, args.seconds, args.seed, args.bpm,
                             args.device, not args.no_offload, args.offload_dit),
                args.output, python=args.python, ace_root=args.ace_root, timeout=args.timeout,
            )
            _output(take)
        elif args.command == "stemlab-command":
            from .integrations.stemlab import StemlabBridge
            _output({"argv": StemlabBridge(args.python).analyze_command(
                args.source, args.output, profile=args.profile), "executed": False})
        elif args.command == "note-context":
            from .core.note_patch import make_context
            from .platform.files import write_json_atomic

            value = make_context(load_project(args.project), args.track, args.start_tick,
                                 args.end_tick, args.channel - 1)
            if args.output is None:
                _output(value)
            else:
                _output({"context": str(write_json_atomic(args.output, value, overwrite=False))})
        elif args.command in {"note-preview", "note-apply"}:
            from .core.note_patch import preview, read_json

            result = preview(load_project(args.project), read_json(args.context), read_json(args.proposal))
            if args.command == "note-preview":
                _output({"review_sha256": result.review_sha256, "changes": result.changes})
            else:
                if args.review_sha != result.review_sha256:
                    raise ValueError("This proposal changed after review. Preview it again before applying.")
                _output({"project": str(save_project(result.candidate, args.output)),
                         "changes": len(result.changes)})
        elif args.command == "stemlab-transcribe":
            from .integrations.stemlab_job import StemlabJob

            job = StemlabJob(args.source, args.job_dir, model=args.model, timeout_seconds=args.timeout,
                             python=args.python, launcher=args.launcher, backend_python=args.backend_python)
            _output(job.run().to_dict())
        elif args.command == "stemlab-midi-review":
            from dataclasses import asdict
            from .integrations.stemlab_midi import report_candidates

            sha, candidates = report_candidates(args.report)
            _output({"report_sha256": sha, "candidates": [asdict(candidate) for candidate in candidates]})
        elif args.command == "stemlab-midi-import":
            from .core.commands import ProjectSession
            from .integrations.stemlab_midi import review

            if (args.output.exists() or args.output.is_symlink()
                    or not args.output.name.lower().endswith(".tunemoves.json")):
                raise ValueError("Choose a new .tunemoves.json project for the reviewed transcription.")
            project = load_project(args.project)
            reviewed = review(args.report, args.source, args.candidate, expected_report=args.report_sha)
            command = reviewed.command(project, args.start_tick)
            result = ProjectSession(project).apply(command, expected_revision=project.revision)
            _output({"project": str(save_project(result, args.output)),
                     "notes": reviewed.note_count, "tracks": len(command["tracks"]),
                     "extends_source": reviewed.extends_source})
        elif args.command == "play-midi":
            from dataclasses import asdict
            from .midi.playback import plan_playback, planned_total_ns, play_live

            plan = plan_playback(load_project(args.project), start_tick=args.start_tick, end_tick=args.end_tick,
                                 start_bar=args.start_bar, end_bar=args.end_bar, section=args.section,
                                 chase=not args.no_chase, passes=args.passes, send_clock=args.midi_clock)
            _output({**asdict(play_live(args.output, plan, passes=args.passes)), "duration_ns": plan.duration_ns,
                     "passes_requested": args.passes, "planned_score_ns": plan.duration_ns * args.passes,
                     "planned_total_ns": planned_total_ns(plan, args.passes),
                     "shared_channels": [item + 1 for item in plan.shared_channels]})
        elif args.command == "follow-midi":
            from dataclasses import asdict
            from .midi.follow import follow_live, plan_follow

            plan = plan_follow(load_project(args.project), start_tick=args.start_tick, end_tick=args.end_tick,
                               start_bar=args.start_bar, end_bar=args.end_bar, section=args.section,
                               chase=not args.no_chase)
            result = follow_live(args.input, args.output, plan, seconds=args.seconds,
                                 clock_timeout=args.clock_timeout)
            _output(asdict(result))
            if result.phase in {"clock_lost", "input_overrun", "message_limit"}:
                return 2
        elif args.command == "record-midi":
            from .core.arrangement import protect_audio_source
            from .core.commands import ProjectSession
            from .core.timing import require_int
            from .midi.recording import CaptureBuffer, record_live, take_track

            if args.project.resolve() == args.output.resolve() or args.output.exists() or args.output.is_symlink():
                raise ValueError("Choose a new output project; recording does not overwrite files.")
            project = load_project(args.project)
            protect_audio_source(project, args.output)
            require_int(args.start_tick, "recording start tick", 0, 2**53 - 1)
            if not 1 <= len(args.name.strip()) <= 128:
                raise ValueError("Choose a take name of 1–128 characters.")
            take = record_live(args.input, CaptureBuffer(seconds=args.seconds))
            session = ProjectSession(project)
            track = take_track(project, take, name=args.name.strip(), start_tick=args.start_tick)
            result = session.apply({"type": "import_recorded_midi", "track": track.to_dict()},
                                   expected_revision=project.revision)
            _output({"project": str(save_project(result, args.output)),
                     "events": len(track.events), "stop_reason": take.reason})
        elif args.command == "check-loudness":
            from .platform.files import write_json_atomic
            from .render.loudness import analyze_loudness

            report = analyze_loudness(args.wav, ffmpeg=args.ffmpeg).to_dict(
                target_lufs=args.target_lufs, ceiling_dbtp=args.ceiling_dbtp
            )
            if args.output is not None:
                write_json_atomic(args.output, report, overwrite=False)
            _output(report)
        elif args.command == "midi-ports":
            from .midi.devices import list_ports
            _output(list_ports())
        elif args.command == "providers":
            from flowproviders import list_providers
            operations = {"music_generation", "audio_generation", "speech_synthesis"}
            _output([provider.to_dict() for provider in list_providers()
                     if operations.intersection(provider.operations)])
        elif args.command == "gui":
            from .desktop.app import main as desktop_main
            return desktop_main([str(args.project)] if args.project else [])
    except KeyboardInterrupt:
        print("TuneMoves: cancelled.", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(f"TuneMoves: {error}", file=sys.stderr)
        return 2
    return 0
