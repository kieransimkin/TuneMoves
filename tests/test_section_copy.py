"""Restoring/duplicating authored arrangements without changing source files."""
import json
from pathlib import Path
from uuid import uuid4
import wave

from jsonschema import Draft202012Validator
import pytest

from test_arrangement import wav
from test_track_freeze import printed as frozen_fixture
from tunemoves.cli import main as cli
from tunemoves.core import MidiEvent, ProjectSession, TempoChange, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import AudioClip, SampleAnchor, audio_assets, import_command, track_clips
from tunemoves.core.commands import editable_notes
from tunemoves.core.crossfades import track_crossfades
from tunemoves.core.sections import sections
from tunemoves.render import render_project

printed = frozen_fixture


def apply(session, kind, **data):
    return session.apply({"type": kind, **data}, session.revision)


def mark(session, start=0, end=120, name="Chorus"):
    return apply(session, "set_section", start_tick=start, end_tick=end, name=name)


def request(session, start=240):
    project = session.project
    return {"type": "duplicate_section", "section_id": sections(project)[0].id,
            "start_tick": start, "name": "Repeat", "new_section_id": str(uuid4())}


def midi_score():
    project = new_project("MIDI sections")
    lead, bass = Track("Lead"), Track("Bass")
    lead.add_note(62, 0, 120, channel=2)
    lead.add_note(62, 360, 40, channel=2)
    lead.events.insert(1, MidiEvent(0, dict(type="control_change", channel=2, control=7, value=30)))
    bass.add_note(48, 35, 20, channel=1)
    project.tracks.extend((lead, bass))
    return project


def audio_score(tmp_path, *, midi=False):
    project = midi_score() if midi else new_project("Audio sections")
    track = Track("Two crossfaded clips")
    project.tracks.append(track)
    source = wav(tmp_path / "source.wav", [i % 1001 - 900 for i in range(8000)], rate=48000)
    session = ProjectSession(project)
    session.apply(import_command(source, track.id), session.revision)
    first, = track_clips(session.project.tracks[-1])
    apply(session, "update_audio_clip", track_id=track.id, clip_id=first.id, changes={"source_end": 4000})
    second = AudioClip(str(uuid4()), first.asset_id, 40, 3000, 7000, sample_anchor=SampleAnchor(2000, 48000))
    apply(session, "add_audio_clip", track_id=track.id, clip=second.to_dict())
    apply(session, "set_audio_crossfade", track_id=track.id, outgoing_id=first.id, incoming_id=second.id,
          curve="equal-power")
    mark(session)
    return session, source


def test_copies_both_tracks_supports_adjacent_release_and_undo_redo():
    project = midi_score()
    project.tempo_changes.append(TempoChange(240, 700000))  # MIDI-only sections follow destination tempo.
    session = ProjectSession(project)
    original = mark(session)
    command = request(session)
    assert session.revision == 1
    result = session.apply(command, session.revision)
    assert result.revision == 2 and result.tempo_changes == project.tempo_changes
    lead, bass = result.tracks
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(lead)] == [(0, 120), (240, 360), (360, 400)]
    assert [e.message["type"] for e in lead.events if e.tick == 360] == ["note_off", "note_on"]
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(bass)] == [(35, 55), (275, 295)]
    assert [e.tick for e in lead.events if e.message["type"] == "control_change"] == [0]
    assert sessions_equal(session.undo(session.revision), original)
    redo = session.redo(session.revision)
    assert sessions_equal(redo, result) and sections(redo)[1].id == command["new_section_id"]


def sessions_equal(first, second):
    def payload(project):
        return {k: v for k, v in project.to_dict().items() if k != "revision"}
    return payload(first) == payload(second)


def test_mixed_multi_track_duplicate_keeps_bindings_and_addresses_fresh_clips(tmp_path):
    session, source = audio_score(tmp_path, midi=True)
    original = session.project
    old_source = source.read_bytes()
    result = session.apply(request(session), session.revision)
    old, locked, new, new_locked = track_clips(result.tracks[-1])
    assert old.start_tick == 0 and new.start_tick == 240 and new.sample_anchor is None
    assert locked.sample_anchor == SampleAnchor(2000, 48000)
    assert new_locked.sample_anchor == SampleAnchor(14000, 48000)
    assert new_locked.start_tick == 280
    assert {new.id, new_locked.id}.isdisjoint({old.id, locked.id})
    assert len(audio_assets(result)) == 1 and result.assets == original.assets
    _, repeated = track_crossfades(result.tracks[-1])
    assert (repeated.outgoing_id, repeated.incoming_id, repeated.curve) == (new.id, new_locked.id, "equal-power")
    assert len(editable_notes(result.tracks[0])) == 3
    saved = load_project(save_project(result, tmp_path / "combined.json"))
    assert sessions_equal(result, saved) and old_source == source.read_bytes()
    assert sessions_equal(session.undo(session.revision), original)


def test_matching_mixed_tempo_retains_sample_exact_rendered_audio(tmp_path):
    session, source = audio_score(tmp_path)
    project = session.project
    # Identical two-tempo profiles: change at offset 80 on both sections.
    project.tempo_changes.extend((TempoChange(80, 650000), TempoChange(240, 500000),
                                  TempoChange(320, 650000)))
    session = ProjectSession(project)
    track = project.tracks[-1]
    last, = list(audio_assets(project).values())
    after = AudioClip(str(uuid4()), last.id, 360, 1000, 1001)
    apply(session, "add_audio_clip", track_id=track.id, clip=after.to_dict())
    session.apply(request(session), session.revision)
    result = render_project(session.project, tmp_path / "copies.wav", cache_dir=tmp_path / "cache",
                            tail_seconds=0)
    ranges = [row.sample_range(session.project, 48000) for row in sections(session.project)]
    length = ranges[0][1] - ranges[0][0]
    with wave.open(str(result.path), "rb") as audio:
        a = audio.readframes(length)
        audio.setpos(ranges[1][0])
        b = audio.readframes(length)
    assert len(a) == len(b) == length * 4 and a == b and any(b)
    assert source.is_file()


@pytest.mark.parametrize("kind,reason", [
    ("source-note", "crosses a source boundary"),
    ("destination-note", "Destination contains MIDI notes"),
    ("destination-event", "Destination contains MIDI messages"),
    ("unpaired", "Unpaired MIDI"),
    ("section-overlap", "sections cannot overlap"),
    ("tempo", "matching tempo maps"),
    ("source-clip", "audio clip crosses"),
    ("destination-clip", "Destination contains audio clips"),
])
def test_rejects_unsafe_edits_without_partial_changes(tmp_path, kind, reason):
    session, _ = audio_score(tmp_path, midi=True)
    project = session.project
    index = 240
    if kind == "source-note":
        project.tracks[1].add_note(74, 110, 15)
    elif kind == "destination-note":
        project.tracks[1].add_note(74, 230, 15)
    elif kind == "destination-event":
        project.tracks[1].events.append(MidiEvent(242, dict(type="pitchwheel", channel=1, pitch=64)))
    elif kind == "unpaired":
        project.tracks[1].events.append(MidiEvent(65, dict(type="note_on", channel=1, note=87, velocity=99)))
    elif kind == "section-overlap":
        index = 100
    elif kind == "tempo":
        project.tempo_changes.append(TempoChange(240, 700000))
    elif kind == "source-clip":
        project.tracks[0].events = []
        project.tracks[-1].metadata["audio_clips"][1]["source_end"] = 7100
    elif kind == "destination-clip":
        first = track_clips(project.tracks[-1])[0]
        new = AudioClip(str(uuid4()), first.asset_id, 245, 0, 10)
        project.tracks[-1].metadata["audio_clips"].append(new.to_dict())
    session = ProjectSession(project)
    revision = session.revision
    with pytest.raises(ValueError, match=reason):
        session.apply(request(session, index), revision)
    assert session.revision == revision and sessions_equal(project, session.project)


def test_rejects_crossfade_link_outside_source_even_if_it_is_dormant(tmp_path):
    session, _ = audio_score(tmp_path)
    track = session.project.tracks[-1]
    _, second = track_clips(track)
    apply(session, "update_audio_clip", track_id=track.id, clip_id=second.id,
          changes={"start_tick": 150, "sample_anchor": None})
    before = session.project
    with pytest.raises(ValueError, match="crossfade links outside"):
        session.apply(request(session), session.revision)
    assert sessions_equal(session.project, before)


def test_requires_thaw_before_copying_notes_on_frozen_track(printed):
    project, _, output, freeze = printed
    session = ProjectSession(project)
    session.apply(freeze, session.revision)
    mark(session, start=480, end=960)
    frozen = session.project
    pcm = output.read_bytes()
    with pytest.raises(ValueError, match="Thaw"):
        session.apply(request(session, start=960), session.revision)
    assert sessions_equal(session.project, frozen) and output.read_bytes() == pcm


def test_beat_locked_sample_rounding_mismatch_is_rejected(tmp_path):
    project = new_project("Fractional sample at the section boundary")
    project.sample_rate = 44100
    track = Track("Off-grid audio")
    project.tracks.append(track)
    src = wav(tmp_path / "wave.wav", [100] * 20, rate=44100)
    session = ProjectSession(project)
    session.apply(import_command(src, track.id, start_tick=8), session.revision)
    mark(session, end=16)
    before = session.project
    with pytest.raises(ValueError, match="shift a beat-locked clip by a sample"):
        session.apply(request(session, start=16), session.revision)
    assert sessions_equal(session.project, before)


def test_dedicated_cli_validates_schema_and_cannot_overwrite_project(tmp_path):
    session = ProjectSession(midi_score())
    mark(session)
    command = request(session)
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(command)
    source = save_project(session.project, tmp_path / "original.json")
    dest = tmp_path / "repeat.json"
    original_bytes = source.read_bytes()
    args = ["section-duplicate", str(source), "--id", command["section_id"], "--start-tick", "240",
            "--name", "Another chorus", "-o"]
    assert cli([*args, str(dest)]) == 0
    assert sections(load_project(dest))[1].name == "Another chorus"
    before = dest.read_bytes()
    assert cli([*args, str(dest)]) != 0
    assert before == dest.read_bytes() and original_bytes == source.read_bytes()


def test_windows_arrangement_menu_creates_media_copy_and_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    session, _ = audio_score(tmp_path, midi=True)
    original = save_project(session.project, tmp_path / "temp.json")

    def run_dialog(dialog):
        assert not dialog.copy.isEnabled()
        dialog.list.setCurrentRow(0)
        assert dialog.copy.isEnabled()
        dialog.copy.click()
        assert "Copied notes and audio clips" in dialog.status.text()
        assert dialog.list.count() == 2 and dialog.list.currentRow() == 1
        dialog.done(0)

    monkeypatch.setattr(SectionDialog, "exec", run_dialog)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (240, True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Qt repeat", True))

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            updated = window.controller.project
            assert sections(updated)[-1].name == "Qt repeat"
            assert len(track_clips(updated.tracks[-1])) == 4
            assert updated.revision == session.revision + 1
            actions["Undo"].trigger()
            assert sessions_equal(window.controller.project, session.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0
