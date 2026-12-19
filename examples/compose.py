"""Compose a small MIDI phrase without an AI model or audio analysis."""
from __future__ import annotations

import argparse
from pathlib import Path

from tunemoves.core import MidiEvent, Track, new_project, save_project


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    project = new_project("An original phrase", bpm=138)
    track = Track("Synth bass")
    track.events.append(MidiEvent(0, {"type": "program_change", "channel": 0, "program": 38}))
    for beat, pitch in enumerate((36, 36, 43, 39, 36, 46, 43, 39)):
        track.add_note(pitch, beat * project.ticks_per_beat,
                       project.ticks_per_beat // 2, velocity=96)
    project.tracks.append(track)
    save_project(project, args.output)
    print(args.output)


if __name__ == "__main__":
    main()
