"""Durability and timing acceptance checks for the initial project format."""

from fractions import Fraction

import pytest

from tunemoves.core import (
    MeterChange, MidiEvent, Project, TempoChange, TempoMap, Track, create_demo_project,
    load_project, new_project, save_project,
)


def test_tempo_changes_keep_tick_seconds_samples_aligned():
    timing = TempoMap([TempoChange(0, 500_000), TempoChange(960, 1_000_000)], 480)
    assert timing.to_seconds(960) == 1
    assert timing.to_seconds(1440) == 2
    assert timing.to_samples(1440, 48_000) == 96_000
    assert timing.ticks_to_beats(160) == Fraction(1, 3)
    assert timing.from_beats(Fraction(1, 3)) == 160
    for tick in (0, 1, 479, 960, 961, 1440, 50_001):
        assert timing.to_tick(timing.seconds_fraction(tick)) == tick


def test_demo_project_reopens_without_losing_identity_or_timing(tmp_path):
    project = create_demo_project()
    project.revision = 7
    project.meter_changes.append(MeterChange(16 * 480, 3, 4))
    path = tmp_path / "composition with spaces.tunemoves.json"
    save_project(project, path)
    restored = load_project(path)
    assert restored.to_dict() == project.to_dict()
    assert len(restored.tracks[0].notes()) == 32
    assert restored.duration_seconds == 17.6
    with pytest.raises(FileExistsError):
        save_project(project, path)


def test_native_project_rejects_unsupported_schema_and_invalid_notes():
    project = new_project("Test")
    data = project.to_dict()
    data["schema_version"] = 999
    with pytest.raises(ValueError, match="schema"):
        Project.from_dict(data)
    track = Track()
    with pytest.raises(ValueError):
        track.add_note(200, 0, 480)
    assert not track.events


def test_repeated_same_pitch_notes_pair_without_erasing_raw_events():
    track = Track()
    track.add_note(60, 0, 960, velocity=64)
    track.add_note(60, 480, 960, velocity=100)
    assert [(n.start_tick, n.end_tick, n.velocity) for n in track.notes()] == [
        (0, 960, 64), (480, 1440, 100)
    ]
    assert len(track.events) == 4


def test_note_view_uses_valid_mido_defaults_without_rewriting_raw_events():
    track = Track(events=[MidiEvent(10, {"type": "note_on"}),
                          MidiEvent(20, {"type": "note_off"})])
    track.validate()
    raw = track.to_dict()
    note, = track.notes()
    assert (note.start_tick, note.end_tick, note.pitch, note.channel) == (10, 20, 0, 0)
    assert (note.velocity, note.release_velocity) == (64, 64)
    assert track.to_dict() == raw


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True])
def test_invalid_tempo_numbers_are_rejected(bad):
    with pytest.raises(ValueError):
        new_project("Test", bpm=bad)


def test_non_finite_json_and_ambiguous_tempo_maps_are_rejected(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text('{"schema_version": 1, "sample_rate": NaN}', encoding="utf-8")
    with pytest.raises(ValueError, match="Non-finite"):
        load_project(path)
    with pytest.raises(ValueError, match="increasing"):
        TempoMap([TempoChange(0), TempoChange(0, 1_000_000)])
