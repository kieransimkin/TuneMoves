"""Whole-bar ripple preflight, exact rendering, native and CLI exercise."""
from dataclasses import replace
import json

import pytest

from test_arrangement import read, wav
from test_section_copy import apply, mark, sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, TempoChange, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import SampleAnchor, import_command, track_clips
from tunemoves.core.commands import editable_notes
from tunemoves.core.insert_bars import plan_insert_bars
from tunemoves.core.project import MidiEvent
from tunemoves.core.sections import sections
from tunemoves.core.timing import MeterChange
from tunemoves.render import render_project


def command(before_bar=2, bars=1):
    return {"type": "insert_bars", "before_bar": before_bar, "bars": bars}


def score():
    project = new_project("Boundary")
    lead = Track("Lead")
    lead.add_note(63, 1440, 480)
    lead.add_note(63, 1920, 240)
    lead.events.append(MidiEvent(1920, {"type": "pitchwheel", "pitch": 64}))
    lead.events.sort(key=lambda event: event.tick)
    project.tracks = [lead]
    project.tempo_changes = [TempoChange(0, 500000), TempoChange(1920, 750000), TempoChange(2160, 1000000)]
    s = ProjectSession(project)
    mark(s, start=0, end=1920)
    apply(s, "set_section", name="Chorus", start_tick=1920, end_tick=2880)
    return s


def test_boundary_tempo_section_and_same_tick_events():
    s = score()
    before = s.project
    plan = plan_insert_bars(before, 2, 1).to_dict()
    assert plan == {"revision": before.revision, "before_bar": 2, "bars": 1, "start_tick": 1920,
                    "end_tick": 3840, "duration_samples": 96000, "sections": 1,
                    "tracks": [{"id": before.tracks[0].id, "name": "Lead", "midi_events": 3, "audio_clips": 0}]}
    assert sessions_equal(before, s.project)
    result = s.apply(command(), s.revision)
    assert [(n["start_tick"], n["end_tick"]) for n in editable_notes(result.tracks[0])] == [(1440, 1920), (3840, 4080)]
    assert [(e.tick, e.message["type"]) for e in result.tracks[0].events] == [
        (1440, "note_on"), (1920, "note_off"), (3840, "note_on"), (3840, "pitchwheel"), (4080, "note_off")]
    assert result.tempo_changes == [TempoChange(0, 500000), TempoChange(3840, 750000), TempoChange(4080, 1000000)]
    left, right = sections(result)
    assert left == sections(before)[0]
    assert (right.id, right.start_tick, right.end_tick) == (sections(before)[1].id, 3840, 4800)
    assert sessions_equal(before, s.undo(s.revision))
    assert sessions_equal(result, s.redo(s.revision))


def test_opening_gap_leaves_initial_tempo_and_headers():
    s = score()
    before = s.project
    before.tracks[0].events.insert(0, MidiEvent(0, {"type": "track_name", "name": "Lead"}, True))
    s = ProjectSession(before)
    changed = s.apply(command(1, 1), s.revision)
    assert changed.tracks[0].events[0].tick == 0
    assert changed.tracks[0].events[1].tick == 3360
    assert changed.tempo_changes[0] == before.tempo_changes[0]
    assert changed.tempo_changes[1].tick == 3840


def pcm_score(tmp_path, start, *, anchor=False):
    p = new_project("Clock")
    p.tracks = [Track("PCM")]
    p.sample_rate = 8000
    source = wav(tmp_path / "source.wav", [3000, -3000] * 64)
    s = ProjectSession(p)
    s.apply(import_command(source, p.tracks[0].id, start), s.revision)
    if anchor:
        p = s.project
        track = p.tracks[0]
        clip, = track_clips(track)
        track.metadata["audio_clips"] = [replace(clip, sample_anchor=SampleAnchor(88201, 44100)).to_dict()]
        return ProjectSession(p), source
    return s, source


@pytest.mark.parametrize("anchor", [False, True])
def test_identical_rendered_audio_samples_and_trim(tmp_path, anchor):
    s, source = pcm_score(tmp_path, 1920, anchor=anchor)
    before = s.project
    snapshot = source.read_bytes()
    src, = track_clips(before.tracks[0])
    original = render_project(before, tmp_path / "before.wav", sample_rate=8000, tail_seconds=0)
    changed = s.apply(command(), s.revision)
    dst, = track_clips(changed.tracks[0])
    assert dst.id == src.id and dst.source_start == src.source_start and dst.source_end == src.source_end
    if anchor:
        assert dst.sample_anchor == SampleAnchor(176401, 44100)
    else:
        assert dst.start_tick == 3840 and dst.sample_anchor is None
    moved = render_project(changed, tmp_path / "after.wav", sample_rate=8000, tail_seconds=0)
    assert read(moved.path) == [(0, 0)] * 16000 + read(original.path)
    assert before.assets == changed.assets and source.read_bytes() == snapshot


@pytest.mark.parametrize("kind, reason", [
    ("note", "note crosses"), ("stray", "Unpaired"), ("pedal", "Pedals"),
    ("automation", "automation"), ("meter", "single time signature"), ("section", "split section"),
])
def test_refusal_is_transactional(kind, reason):
    p = score().project
    if kind == "note":
        p.tracks[0].add_note(60, 1900, 50)
    elif kind == "stray":
        p.tracks[0].events.append(MidiEvent(2900, {"type": "note_on", "note": 60}))
    elif kind == "pedal":
        p.tracks[0].events.append(MidiEvent(2900, {"type": "control_change", "control": 64, "value": 95}))
    elif kind == "automation":
        p.metadata["master_gain_keyframes"] = [{"tick": 0, "gain_db": -2}]
    elif kind == "meter":
        p.meter_changes.append(MeterChange(tick=1920, numerator=3))
    else:
        p.metadata["arrangement_sections"][0]["end_tick"] = 1921
        p.metadata["arrangement_sections"][1]["start_tick"] = 1921
    s = ProjectSession(p)
    with pytest.raises(ValueError, match=reason):
        plan_insert_bars(p, 2, 1)
    with pytest.raises(ValueError, match=reason):
        s.apply(command(), s.revision)
    assert s.project.to_dict() == p.to_dict()


def test_crossing_audio_and_fractional_gap_refused(tmp_path):
    s, _ = pcm_score(tmp_path, 1919)
    with pytest.raises(ValueError, match="audio clip crosses"):
        plan_insert_bars(s.project, 2, 1)
    s, _ = pcm_score(tmp_path, 1920, anchor=True)
    p = s.project
    p.tempo_changes = [TempoChange(0, 499999)]
    with pytest.raises(ValueError, match="project's audio sample clock"):
        plan_insert_bars(p, 2, 1)
    p.tempo_changes = [TempoChange(0, 500125)]
    track = p.tracks[0]
    clip, = track_clips(track)
    track.metadata["audio_clips"] = [replace(clip, sample_anchor=SampleAnchor(88400, 44100)).to_dict()]
    with pytest.raises(ValueError, match="saved sample clock"):
        plan_insert_bars(p, 2, 1)


def test_cli_preview_revision_and_non_overwrite(tmp_path, capsys):
    p = score().project
    source = save_project(p, tmp_path / "score.json")
    destination = tmp_path / "inserted.json"
    baseline = source.read_bytes()
    argv = ["insert-bars", str(source), "--before-bar", "2", "--bars", "1"]
    assert cli([*argv, "--preview"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["duration_samples"] == 96000
    assert cli([*argv, "--expected-revision", str(p.revision - 1), "-o", str(destination)]) != 0
    assert not destination.exists()
    assert cli([*argv, "--expected-revision", str(p.revision), "-o", str(destination)]) == 0
    assert load_project(destination).revision == p.revision + 1
    assert cli([*argv, "-o", str(destination)]) != 0
    assert source.read_bytes() == baseline


def test_native_preview_cancel_accept_and_one_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p = score().project
    original = save_project(p, tmp_path / "native.json")
    inputs = iter((2, 1, 2, 1))
    choices = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (next(inputs), True))

    def review(box):
        assert "[1920, 3840)" in box.informativeText() and "Lead" in box.detailedText()
        return next(choices)

    def dialog_run(dialog):
        dialog.gap.click()
        assert dialog.current().revision == p.revision
        dialog.gap.click()
        assert "Undo is available" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(QMessageBox, "exec", review)
    monkeypatch.setattr(SectionDialog, "exec", dialog_run)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            assert sections(window.controller.project)[1].start_tick == 3840
            actions["Undo"].trigger()
            assert sessions_equal(p, window.controller.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0


def test_non_four_four_bar_grid_and_shared_boundary_voice():
    p = new_project("Six eight")
    p.meter_changes = [MeterChange(numerator=6, denominator=8)]
    left, right = Track("Verse"), Track("Chorus")
    left.add_note(60, 960, 480)
    right.add_note(60, 1440, 480)
    p.tracks = [left, right]
    with pytest.raises(ValueError, match="Shared-channel"):
        plan_insert_bars(p, 2, 1)
    right.events[0].message["channel"] = 1
    right.events[1].message["channel"] = 1
    plan = plan_insert_bars(p, 2, 2)
    assert (plan.first, plan.last) == (1440, 4320)
    s = ProjectSession(p)
    changed = s.apply(command(2, 2), s.revision)
    assert changed.tracks[0].events[1].tick == 1440
    assert changed.tracks[1].events[0].tick == 4320
