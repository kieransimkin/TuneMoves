"""User-facing CLI acceptance: import, edit, assign, render, cache and reopen.

The native test uses an original synthetic test SoundFont and an explicitly
supplied FluidSynth executable. It makes no paid calls, accesses no MIDI/audio
devices and downloads no models or instrument assets.
"""

from array import array
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import wave

import mido
import pytest

from soundfont_factory import make_soundfont
from tunemoves.core import editable_notes, load_project


def cli(tmp_path, *arguments, expected_code=0):
    process = subprocess.run(
        [sys.executable, "-m", "tunemoves", *map(str, arguments)], cwd=tmp_path,
        capture_output=True, text=True, timeout=60,
    )
    assert process.returncode == expected_code, (process.stdout, process.stderr)
    return process


def json_command(tmp_path, name, command):
    path = tmp_path / name
    path.write_text(json.dumps(command, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def source_midi(tmp_path):
    """One Type 0 performance with two independent channels and a tempo change."""
    path = tmp_path / "original two channel performance.mid"
    midi = mido.MidiFile(type=0, ticks_per_beat=480)
    midi.tracks.append(mido.MidiTrack([
        mido.MetaMessage("track_name", name="Imported parts"),
        mido.MetaMessage("set_tempo", tempo=500000),
        mido.Message("program_change", channel=2, program=40),
        mido.Message("control_change", channel=2, control=7, value=100),
        mido.Message("note_on", channel=2, note=69, velocity=100),
        mido.Message("control_change", channel=2, control=64, value=127, time=120),
        mido.Message("note_off", channel=2, note=69, velocity=23, time=120),
        mido.MetaMessage("set_tempo", tempo=400000, time=240),
        mido.Message("program_change", channel=5, program=80),
        mido.Message("note_on", channel=5, note=76, velocity=90),
        mido.Message("control_change", channel=2, control=64, value=0, time=240),
        mido.Message("note_off", channel=5, note=76, velocity=31, time=240),
        mido.MetaMessage("end_of_track"),
    ]))
    midi.save(path)
    return path


def test_cli_rejected_batch_and_stale_revision_preserve_all_files(tmp_path):
    source = source_midi(tmp_path)
    project = tmp_path / "imported.tunemoves.json"
    cli(tmp_path, "import-midi", source, project)
    project_bytes, midi_bytes = project.read_bytes(), source.read_bytes()
    current = json.loads(cli(tmp_path, "notes", project).stdout)
    track_id = current["tracks"][0]["id"]
    output = tmp_path / "existing output.tunemoves.json"
    output.write_bytes(b"previous approved destination")
    commands = json_command(tmp_path, "invalid batch.json", [
        {"type": "rename_track", "track_id": track_id, "name": "Would be a partial edit"},
        {"type": "add_note", "track_id": track_id,
         "start_tick": 480, "end_tick": 470, "pitch": 60},
    ])
    failed = cli(tmp_path, "edit", project, "--commands", commands, "--output", output,
                 "--expected-revision", 0, "--force", expected_code=2)
    assert "end after its start" in failed.stderr
    assert project.read_bytes() == project_bytes
    assert source.read_bytes() == midi_bytes
    assert output.read_bytes() == b"previous approved destination"
    valid = json_command(tmp_path, "rename.json", {
        "type": "rename_track", "track_id": track_id, "name": "Renamed",
    })
    stale = cli(tmp_path, "edit", project, "--commands", valid, "--output", output,
                "--expected-revision", 1, "--force", expected_code=2)
    assert "revision changed" in stale.stderr
    assert output.read_bytes() == b"previous approved destination"
    assert project.read_bytes() == project_bytes


@pytest.mark.skipif(not os.environ.get("TUNEMOVES_TEST_FLUIDSYNTH"),
                    reason="Set TUNEMOVES_TEST_FLUIDSYNTH for the actual native production workflow.")
def test_cli_native_import_edit_split_assign_render_cache_export_reopen(tmp_path):
    executable = os.environ["TUNEMOVES_TEST_FLUIDSYNTH"]
    source = source_midi(tmp_path)
    source_bytes = source.read_bytes()
    imported = tmp_path / "imported.tunemoves.json"
    cli(tmp_path, "import-midi", source, imported)
    inspection = json.loads(cli(tmp_path, "notes", imported).stdout)
    assert inspection["revision"] == 0 and inspection["ticks_per_beat"] == 480
    track = inspection["tracks"][0]
    notes = track["content"]["items"]
    assert [(note["channel"], note["pitch"]) for note in notes] == [(2, 69), (5, 76)]
    edit = json_command(tmp_path, "musical edits.json", [
        {"type": "update_note", "track_id": track["id"], "note_id": notes[0]["id"],
         "changes": {"pitch": 72, "end_tick": 360, "release_velocity": 44}},
        {"type": "set_tempo", "tick": 480, "bpm": 100},
    ])
    edited = tmp_path / "edited.tunemoves.json"
    cli(tmp_path, "edit", imported, "--commands", edit, "--output", edited,
        "--expected-revision", inspection["revision"])
    assert load_project(edited).revision == 2
    split = json_command(tmp_path, "split channels.json", {
        "type": "split_track_channels", "track_id": track["id"],
    })
    split_project = tmp_path / "split.tunemoves.json"
    cli(tmp_path, "edit", edited, "--commands", split, "--output", split_project,
        "--expected-revision", 2)
    parts = json.loads(cli(tmp_path, "notes", split_project).stdout)["tracks"]
    assert len(parts) == 3 and parts[0]["content"]["items"] == []
    assert [part["content"]["items"][0]["channel"] for part in parts[1:]] == [2, 5]
    bank = make_soundfont(tmp_path / "original acceptance instrument.sf2")
    assigned_left = tmp_path / "left assigned.tunemoves.json"
    assigned = tmp_path / "both assigned.tunemoves.json"
    for input_file, output_file, part, channel, program in (
        (split_project, assigned_left, parts[1], 2, 0),
        (assigned_left, assigned, parts[2], 5, 1),
    ):
        cli(tmp_path, "assign-soundfont", input_file, "--track", part["id"],
            "--soundfont", bank, "--bank", 0, "--program", program,
            "--channel", channel, "--output", output_file)
    saved_bytes = assigned.read_bytes()
    reopened = load_project(assigned)
    show = json.loads(cli(tmp_path, "show", assigned).stdout)
    assert show["revision"] == reopened.revision == 5
    assert reopened.source_midi.bytes() == source_bytes
    assert reopened.source_midi.sha256 == hashlib.sha256(source_bytes).hexdigest()
    assert [(note["pitch"], note["end_tick"], note["release_velocity"])
            for part in reopened.tracks for note in editable_notes(part)] == [(72, 360, 44), (76, 960, 31)]
    cache = tmp_path / "render cache"
    outputs = [tmp_path / "first master.wav", tmp_path / "cached master.wav"]
    receipts = []
    for output in outputs:
        result = json.loads(cli(tmp_path, "render", assigned, output,
                            "--fluidsynth", executable, "--cache-dir", cache,
                            "--sample-rate", 44100, "--tail", 0.25, "--timeout", 30).stdout)
        receipts.append(result)
        with wave.open(str(output), "rb") as reader:
            assert reader.getnchannels() == 2 and reader.getsampwidth() == 2
            assert reader.getframerate() == 44100
            assert reader.getnframes() == reopened.tempo_map.to_samples(960, 44100) + round(0.25 * 44100)
            samples = array("h", reader.readframes(reader.getnframes()))
        if sys.byteorder != "little":
            samples.byteswap()
        assert max(abs(value) for value in samples[0::2]) > 100
        assert max(abs(value) for value in samples[1::2]) > 100
        receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
        assert receipt["project_id"] == reopened.id and receipt["project_revision"] == 5
        assert receipt["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert not receipts[0]["cache_hit"] and receipts[1]["cache_hit"]
    assert all(track_receipt["cache_hit"] for track_receipt in receipts[1]["track_receipts"])
    assert outputs[0].read_bytes() == outputs[1].read_bytes()
    assert assigned.read_bytes() == saved_bytes and source.read_bytes() == source_bytes
    exported = tmp_path / "edited performance.mid"
    cli(tmp_path, "export-midi", assigned, exported, "--type", 1, "--text-encoding", "utf-8")
    exported_midi = mido.MidiFile(exported, charset="utf-8")
    messages = [message for part in exported_midi.tracks for message in part]
    # Saved assignments affect the rendering projection; authored performance programs remain intact.
    assert {message.program for message in messages if message.type == "program_change"} == {40, 80}
    assert any(message.type == "note_on" and message.note == 72 and message.channel == 2 for message in messages)
    assert any(message.type == "control_change" and message.control == 64 and message.value == 127
               for message in messages)
    assert any(message.type == "set_tempo" and message.tempo == 600000 for message in messages)
    exported_project = tmp_path / "export reopened.tunemoves.json"
    cli(tmp_path, "import-midi", exported, exported_project, "--text-encoding", "utf-8")
    reimported = load_project(exported_project)
    assert reimported.tempo_changes == reopened.tempo_changes
    def notes_only(project):
        return [{key: value for key, value in note.items() if key != "id"}
                for part in project.tracks for note in editable_notes(part)]
    assert notes_only(reimported) == notes_only(reopened)
    assert load_project(assigned).to_dict() == reopened.to_dict()
