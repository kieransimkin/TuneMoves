"""Native StemLab candidate review, timing transfer and the desktop entry point."""
import hashlib
import json
import os
import time
import wave
from pathlib import Path

import mido
import pytest

from tunemoves.cli import main as cli
from tunemoves.core import TempoChange, load_project, new_project, save_project
from tunemoves.core.commands import ProjectSession
from tunemoves.integrations.stemlab_midi import ORIGIN, report_candidates, review


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def manifest(root, *paths):
    put(root / "manifest.json", {"files": [
        {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size,
         "sha256": digest(path)} for path in paths
    ]})


@pytest.fixture
def evidence(tmp_path):
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(32000))
    folder = tmp_path / "result"
    folder.mkdir()
    midi = folder / "transcription.mid"
    score = mido.MidiFile(type=1, ticks_per_beat=480)
    score.add_track().extend((mido.MetaMessage("set_tempo", tempo=500000),
                              mido.MetaMessage("set_tempo", tempo=1000000, time=480)))
    score.add_track("Estimated piano").extend((
        mido.Message("program_change", channel=2, program=0),
        mido.Message("note_on", note=60, velocity=70, channel=2, time=240),
        mido.Message("control_change", control=64, value=90, channel=2, time=240),
        mido.Message("pitchwheel", channel=2, pitch=42, time=240),
        mido.Message("note_off", note=60, velocity=12, channel=2, time=240),
        mido.Message("control_change", control=64, value=0, channel=2),
    ))
    score.save(midi)
    report = folder / "report.json"
    put(report, {"schema": "stemlab.midi-analysis.v1", "status": "completed_with_errors",
                 "analyses": [{"status": "failed"}, {"status": "completed", "note_count": 1,
                    "source_sha256": digest(source), "sample_rate": 8000, "source_frames": 16000,
                    "model": "piano_transcription", "source_stem": "keys",
                    "files": {"midi": midi.name}}]})
    manifest(folder, midi, report)
    return report, source, midi


def test_review_clock_provenance_edit_undo_and_export(evidence, tmp_path):
    from tunemoves.midi import export_midi

    report, source, midi = evidence
    sha, (candidate,) = report_candidates(report)
    assert (candidate.index, candidate.model, candidate.notes) == (1, "piano_transcription", 1)
    original = new_project("Destination", bpm=60)
    original.tempo_changes.append(TempoChange(480, 500000))
    session = ProjectSession(original)
    checked = review(report, source, 1, expected_report=sha)
    inserted = session.apply(checked.command(original, 360), expected_revision=original.revision)
    assert inserted.tempo_changes == original.tempo_changes
    track = inserted.tracks[-1]
    assert track.instrument is None
    note, = track.notes()
    assert (note.start_tick, note.end_tick, note.pitch, note.channel) == (480, 1680, 60, 2)
    assert [event.tick for event in track.events if event.message["type"] == "pitchwheel"] == [1200]
    assert track.metadata[ORIGIN]["source_sha256"] == digest(source)
    assert track.metadata[ORIGIN]["midi_sha256"] == digest(midi)
    save_project(inserted, tmp_path / "verified.tunemoves.json")
    assert load_project(tmp_path / "verified.tunemoves.json").tracks[-1].metadata == track.metadata
    export_midi(inserted, tmp_path / "export.mid")
    assert {msg.type for t in mido.MidiFile(tmp_path / "export.mid").tracks for msg in t} >= {
        "note_on", "note_off", "pitchwheel", "control_change", "set_tempo"}
    session.undo(expected_revision=inserted.revision)
    assert session.project.tracks == original.tracks


def test_review_requires_exact_candidate_source_and_manifest(evidence):
    report, source, midi = evidence
    sha, _ = report_candidates(report)
    with pytest.raises(ValueError, match="explicit completed"):
        review(report, source, 0)
    with pytest.raises(ValueError, match="report changed"):
        review(report, source, 1, expected_report="0" * 64)
    source.write_bytes(source.read_bytes() + b"not the same master")
    with pytest.raises(ValueError, match="not the exact source"):
        review(report, source, 1)
    midi.write_bytes(midi.read_bytes() + b"altered")
    with pytest.raises(ValueError, match="file manifest"):
        review(report, source, 1, expected_report=sha)
    data = json.loads(report.read_bytes())
    data["analyses"][1]["files"]["midi"] = "../source.wav"
    put(report, data)
    with pytest.raises(ValueError, match="inside the result"):
        review(report, source, 1)


def test_cli_review_and_import_never_overwrites(evidence, tmp_path, capsys):
    report, source, _ = evidence
    src = save_project(new_project("Unchanged"), tmp_path / "original.tunemoves.json")
    before = src.read_bytes()
    assert cli(["stemlab-midi-review", str(report)]) == 0
    preview = json.loads(capsys.readouterr().out)
    output = tmp_path / "placed.tunemoves.json"
    argv = ["stemlab-midi-import", str(src), str(report), "--source", str(source),
            "--candidate", "1", "--report-sha", preview["report_sha256"],
            "--start-tick", "480", "-o", str(output)]
    assert cli(argv) == 0
    assert len(load_project(output).tracks[-1].notes()) == 1
    after = output.read_bytes()
    assert cli(argv) == 2
    assert src.read_bytes() == before and output.read_bytes() == after


def test_desktop_menu_verifies_candidate_and_inserts_undoably(evidence, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.stemlab_review import StemlabReviewDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["stemlab-review"])
    report, source, _ = evidence
    path = save_project(new_project("Review"), tmp_path / "review.tunemoves.json")
    answers = iter((str(report), str(source)))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (next(answers), ""))
    errors = []

    def interact():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, StemlabReviewDialog) and w.isVisible()]
        try:
            assert not dialog.insert.isEnabled()
            dialog.choice.setCurrentIndex(1)
            dialog.audio.click()
            dialog.verify.click()
            deadline = time.monotonic() + 6
            while not dialog.insert.isEnabled():
                assert time.monotonic() < deadline, dialog.summary.text()
                QTest.qWait(25)
            assert "MIDI note" in dialog.preview.toPlainText()
            assert "Verified 1 notes" in dialog.summary.text()
            dialog.start.setText("480")
            dialog.insert.click()
        except Exception as error:
            errors.append(error)
            dialog.reject()

    def run(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "StemLab transcription" in a.text()]
            QTimer.singleShot(25, interact)
            action.trigger()
            if errors:
                raise errors[0]
            assert window.controller.project.tracks[-1].notes()[0].start_tick == 720
            assert window.controller.session.can_undo
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", run)
    assert main([str(path)]) == 0


def test_optional_real_stemlab_report(tmp_path):
    folder = os.environ.get("TUNEMOVES_TEST_STEMLAB")
    if not folder:
        pytest.skip("Set TUNEMOVES_TEST_STEMLAB to a native Basic Pitch fixture directory")
    root = Path(folder)
    report = root / "native-stemlab" / "report.json"
    sha, (entry,) = report_candidates(report)
    checked = review(report, root / "synthetic-notes.wav", entry.index, expected_report=sha)
    from tunemoves.core import editable_notes
    from tunemoves.midi import export_midi

    project = new_project("Real Basic Pitch")
    session = ProjectSession(project)
    result = session.apply(checked.command(project, 1920), expected_revision=0)
    track, = result.tracks
    assert [note.pitch for note in track.notes()] == [60, 64, 67, 60, 64, 67]
    first = editable_notes(track)[0]
    corrected = session.apply({"type": "update_note", "track_id": track.id, "note_id": first["id"],
                               "changes": {"pitch": 62}}, expected_revision=result.revision)
    export_midi(corrected, tmp_path / "corrected.mid")
    assert corrected.tracks[0].notes()[0].pitch == 62
    assert corrected.tracks[0].metadata == track.metadata
    plugin = os.environ.get("TUNEMOVES_TEST_VST3")
    if plugin:
        from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin
        from tunemoves.render.project import render_project

        python = os.environ.get("TUNEMOVES_VST_PYTHON")
        name = inspect_plugin(Path(plugin), python=python)["names"][0]
        instrument = capture_instrument(Path(plugin), name, python=python)
        assigned = session.apply({"type": "assign_instrument", "track_id": track.id,
                                  "instrument": instrument}, expected_revision=corrected.revision)
        saved = save_project(assigned, tmp_path / "corrected.tunemoves.json")
        reopened = load_project(saved)
        assert reopened.tracks[0].metadata == track.metadata
        result = render_project(reopened, tmp_path / "corrected.wav", cache_dir=tmp_path / "cache",
                                vst_python=python, tail_seconds=0.3)
        with wave.open(str(result.path), "rb") as audio:
            assert audio.getnchannels() == 2
            assert audio.getnframes() == result.frames
            audio.setpos(100_000)
            assert any(audio.readframes(12000))
