"""Project projection for the existing react-timeline-sequence component.

This is a view of authored MIDI events, not audio/music analysis. Waveforms,
beats, lyrics and transcription inferred from sound must come from Stemlab.
"""
from __future__ import annotations

from typing import Any

from tunemoves.core import Project


def project_snapshot(project: Project) -> dict[str, Any]:
    project.validate()
    clock = project.tempo_map
    lanes: list[dict[str, Any]] = []
    for track in project.tracks:
        notes = track.notes()
        lanes.append({
            "id": track.id, "title": track.name or "MIDI track", "kind": "midi",
            "meta": f"{len(notes)} notes · key-down preview",
            "content": {"type": "notes", "items": [
                {"start": clock.to_seconds(note.start_tick),
                 "end": clock.to_seconds(note.end_tick),
                 "value": note.pitch, "label": str(note.pitch)}
                for note in notes
            ]},
        })
    # Quarter-note reference grid only: no inference of meter or downbeats.
    # Bound the presentation; the complete MIDI event data remains in Project.
    count = min(project.duration_ticks // project.ticks_per_beat + 1, 2048)
    grid = [{"time": clock.to_seconds(index * project.ticks_per_beat), "label": str(index + 1)}
            for index in range(count)]
    return {
        "schema_version": 1, "project_id": project.id, "revision": project.revision,
        "title": project.title, "duration_seconds": max(project.duration_seconds, 1.0),
        "lanes": lanes, "grid": grid,
    }
