"""Headless CLI workflow acceptance without devices, native plugins or providers."""

import json

import mido

from tunemoves import __version__
from tunemoves.cli import main
from tunemoves.core import load_project


def test_cli_demo_midi_roundtrip_show_and_timeline(tmp_path, capsys):
    project = tmp_path / "first sketch.tunemoves.json"
    midi = tmp_path / "first sketch.mid"
    restored = tmp_path / "imported.tunemoves.json"
    timeline = tmp_path / "timeline.json"
    assert main(["demo", str(project)]) == 0
    capsys.readouterr()
    assert main(["export-midi", str(project), str(midi), "--type", "0"]) == 0
    assert mido.MidiFile(midi).type == 0
    capsys.readouterr()
    assert main(["import-midi", str(midi), str(restored)]) == 0
    capsys.readouterr()
    assert main(["show", str(restored)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["duration_seconds"] == 17.6
    assert sum(track["notes"] for track in summary["tracks"]) == 48
    assert len(summary["tempos"]) == 2
    assert main(["timeline", str(restored), "--output", str(timeline)]) == 0
    snapshot = json.loads(timeline.read_text(encoding="utf-8"))
    assert snapshot["project_id"] == load_project(restored).id
    assert snapshot["duration_seconds"] == summary["duration_seconds"]


def test_cli_reports_actionable_failures_and_keeps_existing_project(tmp_path, capsys):
    path = tmp_path / "song.tunemoves.json"
    assert main(["new", str(path), "--title", "Keep this", "--bpm", "90"]) == 0
    before = path.read_bytes()
    capsys.readouterr()
    assert main(["demo", str(path)]) == 2
    error = capsys.readouterr().err
    assert "TuneMoves:" in error and "already exists" in error and "Traceback" not in error
    assert path.read_bytes() == before
    assert main(["show", str(tmp_path / "missing.json")]) == 2
    assert "TuneMoves:" in capsys.readouterr().err
    assert main(["new", str(tmp_path / "bad.json"), "--bpm", "nan"]) == 2
    assert "finite" in capsys.readouterr().err
    assert not (tmp_path / "bad.json").exists()


def test_cli_doctor_reports_boundaries_without_enumerating_devices(capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Doctor must not enumerate MIDI hardware")
    monkeypatch.setattr(mido, "get_input_names", forbidden)
    monkeypatch.setattr(mido, "get_output_names", forbidden)
    assert main(["doctor"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["application"] == "TuneMoves" and report["version"] == __version__
    assert report["stage"] == "midi-production-alpha"
    assert report["boundaries"] == {
        "hosted_services": "FlowProviders", "music_analysis": "Stemlab", "timeline": "react-timeline-sequence",
    }
