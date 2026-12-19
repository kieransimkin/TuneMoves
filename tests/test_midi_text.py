"""Text interchange keeps explicit codec choices separate from original bytes."""
import pytest

from tunemoves.core import MidiEvent, Track, new_project
from tunemoves.midi import export_midi, import_midi


def test_new_unicode_project_exports_with_utf8_and_preserves_import_provenance(tmp_path):
    project = new_project("Unicode score")
    track = Track("音楽 🎹", events=[MidiEvent(0, {"type": "track_name", "name": "音楽 🎹"}, True)])
    track.add_note(60, 0, 480)
    project.tracks.append(track)
    first = tmp_path / "unicode.mid"
    export_midi(project, first)
    imported = import_midi(first, text_encoding="utf-8")
    assert imported.tracks[0].name == "音楽 🎹"
    assert imported.metadata["midi_text_encoding"] == "utf-8"
    assert imported.source_midi.bytes() == first.read_bytes()
    second = tmp_path / "roundtrip.mid"
    export_midi(imported, second)
    assert import_midi(second, text_encoding="utf-8").tracks[0].name == "音楽 🎹"


def test_legacy_codec_error_does_not_replace_previous_output(tmp_path):
    project = new_project()
    project.metadata["midi_text_encoding"] = "latin1"
    project.tracks.append(Track(events=[MidiEvent(0, {"type": "track_name", "name": "🎹"}, True)]))
    destination = tmp_path / "existing.mid"
    destination.write_bytes(b"previous")
    with pytest.raises(ValueError, match="utf-8"):
        export_midi(project, destination, overwrite=True)
    assert destination.read_bytes() == b"previous"
    export_midi(project, destination, overwrite=True, text_encoding="utf-8")
    assert import_midi(destination, text_encoding="utf-8").tracks[0].name == "🎹"
