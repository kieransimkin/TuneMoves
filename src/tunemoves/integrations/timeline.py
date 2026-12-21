"""Project projection for the existing react-timeline-sequence component.

This is a view of authored MIDI events, not audio/music analysis. Waveforms,
beats, lyrics and transcription inferred from sound must come from Stemlab.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from tunemoves.core import Project, editable_notes, mixer_settings
from tunemoves.core.arrangement import CLIPS, audio_assets, track_clips
from tunemoves.core.spatial import SpatialSettings
from tunemoves.core.sections import sections
from .mix_timeline import MAX_TARGETS, mix_automation_entries, mix_automation_snapshot


def project_snapshot(project: Project, *, editable: bool = False, can_undo: bool = False,
                     can_redo: bool = False) -> dict[str, Any]:
    """Project the shared timeline and revision-scoped musical edit references.

    Read-only exports retain their default. The native session host explicitly
    enables editing and supplies history availability; the browser never treats
    this snapshot as an executable project or loads its instrument paths.
    """
    if any(type(value) is not bool for value in (editable, can_undo, can_redo)):
        raise ValueError("Timeline editing and history flags must be booleans.")
    project.validate()
    clock = project.tempo_map
    lanes: list[dict[str, Any]] = []
    assets = audio_assets(project)
    for track in project.tracks:
        notes = editable_notes(track)
        clips = track_clips(track)
        # Additive projection: existing note-only consumers ignore this field.
        # Do not expose native source paths or let a browser load media directly.
        clip_blocks = [{**{key: value for key, value in clip.to_dict().items()
                           if key != "generated_take"}, "start_tick": clip.display_tick(clock),
                        "start": float(clip.start_seconds(clock)),
                        "project_sample": clip.start_sample_at(clock, project.sample_rate),
                        "end": float(clip.end_seconds(clock, assets[clip.asset_id])),
                        "sample_rate": assets[clip.asset_id].sample_rate,
                        "source_frames": assets[clip.asset_id].frames}
                       for clip in clips]
        instrument = deepcopy(track.instrument)
        if instrument and instrument.get("kind") == "vst3":
            instrument.pop("state_b64", None)  # Opaque native state stays out of the web view.
        lanes.append({
            "id": track.id, "title": track.name or "MIDI track", "kind": "midi",
            "meta": f"{len(notes)} notes · key-down preview",
            "instrument": instrument, "mixer": mixer_settings(track),
            "spatial": SpatialSettings.from_track(track).to_dict(),
            **({"audio_track": True, "audio_clips": clip_blocks} if CLIPS in track.metadata else {}),
            "content": {"type": "notes", "items": [
                {**note, "start": clock.to_seconds(note["start_tick"]),
                 "end": clock.to_seconds(note["end_tick"]),
                 "value": note["pitch"], "label": str(note["pitch"])}
                for note in notes
            ]},
        })
    # Quarter-note reference grid only: no inference of meter or downbeats.
    # Bound the presentation; the complete MIDI event data remains in Project.
    count = min(project.duration_ticks // project.ticks_per_beat + 1, 2048)
    grid = [{"time": clock.to_seconds(index * project.ticks_per_beat), "label": str(index + 1)}
            for index in range(count)]
    section_items = []
    ranges = sections(project)
    section_rate = project.sample_rate
    material_end = project.duration_samples(section_rate) if ranges and 8000 <= section_rate <= 96000 else 0
    for section in ranges:
        first, last = section.sample_range(project, section_rate)
        section_items.append({**section.to_dict(), "start": clock.to_seconds(section.start_tick),
                              "end": clock.to_seconds(section.end_tick), "start_sample": first,
                              "end_sample": last, "sample_rate": section_rate,
                              "playable": 0 <= first < last <= material_end})
    automation_entries = tuple(mix_automation_entries(project))
    automation = mix_automation_snapshot(project, clock, entries=automation_entries)
    return {
        "schema_version": 1, "project_id": project.id, "revision": project.revision,
        "title": project.title, "duration_seconds": max(project.duration_seconds, 1.0),
        "ticks_per_beat": project.ticks_per_beat, "sample_rate": project.sample_rate,
        "tempo_changes": [change.to_dict() for change in project.tempo_changes],
        "editing": {"enabled": editable, "can_undo": can_undo, "can_redo": can_redo},
        "lanes": lanes, "grid": grid,
        **({"sections": section_items} if section_items else {}),
        **({"automation": automation} if automation["curves"] or automation["omitted"] else {}),
        **({"automation_targets": [item.target() for item in automation_entries[:MAX_TARGETS]]} if editable else {}),
    }
