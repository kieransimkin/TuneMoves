"""Roundtrip tests cover musical events which a note-only importer would lose."""

import mido
from mido.midifiles.meta import UnknownMetaMessage
import pytest

from tunemoves.core import TempoChange, load_project, save_project
from tunemoves.midi import UnsupportedMidiError, export_midi, import_midi


def _fixture(path):
    midi = mido.MidiFile(type=1, ticks_per_beat=960)
    conductor = mido.MidiTrack([
        mido.MetaMessage("set_tempo", tempo=500_000),
        mido.MetaMessage("time_signature", numerator=7, denominator=8),
        mido.MetaMessage("marker", text="Opening"),
        mido.MetaMessage("set_tempo", tempo=750_000, time=1920),
    ])
    part = mido.MidiTrack([
        mido.MetaMessage("track_name", name="Keys"),
        mido.Message("program_change", channel=2, program=9),
        mido.Message("control_change", channel=2, control=64, value=127),
        mido.Message("note_on", channel=2, note=64, velocity=80),
        mido.Message("pitchwheel", channel=2, pitch=-512, time=480),
        mido.Message("aftertouch", channel=2, value=32),
        mido.Message("polytouch", channel=2, note=64, value=22),
        mido.Message("note_off", channel=2, note=64, velocity=51, time=480),
        mido.Message("control_change", channel=2, control=64, value=0),
        mido.Message("sysex", data=(0x7D, 1, 2)),
        UnknownMetaMessage(0x70, data=(1, 128, 255)),
        mido.MetaMessage("lyrics", text="Hello", time=960),
        mido.MetaMessage("end_of_track", time=960),
    ])
    midi.tracks.extend((conductor, part))
    midi.save(path)


def _non_timing_events(project):
    return [[event.to_dict() for event in track.events
             if event.message["type"] not in {"set_tempo", "time_signature", "end_of_track"}]
            for track in project.tracks]


def test_midi_json_midi_roundtrip_preserves_performance_and_original_bytes(tmp_path):
    source = tmp_path / "source.mid"
    _fixture(source)
    project = import_midi(source)
    assert project.source_midi.bytes() == source.read_bytes()
    assert project.tracks[1].notes()[0].release_velocity == 51
    save_project(project, tmp_path / "project.tunemoves.json")
    restored = load_project(tmp_path / "project.tunemoves.json")
    output = tmp_path / "export.mid"
    export_midi(restored, output)
    roundtrip = import_midi(output)
    assert _non_timing_events(roundtrip) == _non_timing_events(project)
    assert roundtrip.tempo_changes == project.tempo_changes
    assert roundtrip.meter_changes == project.meter_changes
    assert roundtrip.duration_ticks == 2880
    with pytest.raises(FileExistsError):
        export_midi(project, output)


def test_tempo_edits_export_authoritative_map_without_stale_raw_tempos(tmp_path):
    source = tmp_path / "source.mid"
    _fixture(source)
    project = import_midi(source)
    project.tempo_changes = [TempoChange(0, 1_000_000), TempoChange(960, 500_000)]
    output = tmp_path / "type0.mid"
    export_midi(project, output, file_type=0)
    midi = mido.MidiFile(output)
    assert midi.type == 0 and len(midi.tracks) == 1
    assert import_midi(output).tempo_changes == project.tempo_changes
    assert len([msg for msg in midi.tracks[0] if msg.type == "end_of_track"]) == 1


def test_type2_smpte_and_corrupt_source_hash_are_explicit_failures(tmp_path):
    path = tmp_path / "source.mid"
    _fixture(path)
    original = path.read_bytes()
    path.write_bytes(original[:8] + b"\x00\x02" + original[10:])
    with pytest.raises(UnsupportedMidiError, match="Type 2"):
        import_midi(path)
    path.write_bytes(original[:12] + b"\xe7\x28" + original[14:])
    with pytest.raises(UnsupportedMidiError, match="SMPTE"):
        import_midi(path)
    path.write_bytes(original)
    project = import_midi(path)
    project.source_midi.sha256 = "0" * 64
    with pytest.raises(ValueError, match="hash"):
        project.validate()
