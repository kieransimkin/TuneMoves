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
    parser = argparse.ArgumentParser(prog="tunemoves", description="TuneMoves · DanceFlow music and audio foundation")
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
    show = commands.add_parser("show", help="Inspect a saved project")
    show.add_argument("project", type=Path)
    timeline = commands.add_parser("timeline", help="Export a shared-timeline presentation snapshot")
    timeline.add_argument("project", type=Path)
    timeline.add_argument("--output", "-o", type=Path, required=True)
    timeline.add_argument("--force", action="store_true")
    render = commands.add_parser("render", help="Render MIDI through an installed FluidSynth and supplied SoundFont")
    render.add_argument("project", type=Path)
    render.add_argument("output", type=Path)
    render.add_argument("--soundfont", type=Path, required=True)
    render.add_argument("--fluidsynth", type=Path)
    render.add_argument("--sample-rate", type=int, choices=(44100, 48000, 88200, 96000), default=48000)
    render.add_argument("--timeout", type=float, default=300)
    render.add_argument("--force", action="store_true")
    stemlab = commands.add_parser("stemlab-command", help="Print the reviewed argv for a separate Stemlab worker")
    stemlab.add_argument("source", type=Path)
    stemlab.add_argument("output", type=Path)
    stemlab.add_argument("--python", type=Path)
    stemlab.add_argument("--profile", choices=("fast", "practical", "full"), default="fast")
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
            print(save_project(import_midi(args.source), args.destination, overwrite=args.force))
        elif args.command == "export-midi":
            print(export_midi(load_project(args.source), args.destination,
                              file_type=args.type, overwrite=args.force))
        elif args.command == "show":
            project = load_project(args.project)
            _output({"title": project.title, "id": project.id, "revision": project.revision,
                     "ticks_per_beat": project.ticks_per_beat, "duration_seconds": project.duration_seconds,
                     "tracks": [{"name": track.name, "events": len(track.events),
                                 "notes": len(track.notes())} for track in project.tracks],
                     "tempos": [change.to_dict() for change in project.tempo_changes]})
        elif args.command == "timeline":
            from .integrations.timeline import project_snapshot
            from .platform.files import write_json_atomic
            if args.output.exists() and not args.force:
                raise FileExistsError(args.output)
            print(write_json_atomic(args.output, project_snapshot(load_project(args.project))))
        elif args.command == "render":
            from .render.contracts import RenderRequest
            from .render.fluidsynth import FluidSynthRenderer
            request = RenderRequest(load_project(args.project), args.output, args.soundfont,
                                    args.sample_rate, args.timeout, args.force)
            result = FluidSynthRenderer(args.fluidsynth).render(request)
            _output({"path": str(result.path), "sample_rate": result.sample_rate,
                     "frames": result.frames, "channels": result.channels, "backend": result.backend})
        elif args.command == "stemlab-command":
            from .integrations.stemlab import StemlabBridge
            _output({"argv": StemlabBridge(args.python).analyze_command(
                args.source, args.output, profile=args.profile), "executed": False})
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
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(f"TuneMoves: {error}", file=sys.stderr)
        return 2
    return 0
