"""Verified empty-bar removal and byte-for-byte PCM boundary checks."""
from dataclasses import replace
import json

import pytest

from test_arrangement import read
from test_insert_bars import command as insert, pcm_score, score
from test_section_copy import sessions_equal
from tunemoves.cli import main as cli
from tunemoves.core import ProjectSession, TempoChange, load_project, save_project
from tunemoves.core.arrangement import SampleAnchor, track_clips
from tunemoves.core.insert_bars import plan_remove_bars
from tunemoves.core.project import MidiEvent
from tunemoves.core.sections import sections
from tunemoves.render import render_project


def remove(first_bar=2, bars=1):
    return {"type": "remove_empty_bars", "first_bar": first_bar, "bars": bars}


def expanded():
    s = score()
    return s.apply(insert(), s.revision)


def test_remove_roundtrips_tempo_sections_and_raw_midi_order():
    s = score()
    original = s.project
    inserted = s.apply(insert(), s.revision)
    plan = plan_remove_bars(inserted, 2, 1)
    assert (plan.first, plan.last, plan.samples) == (1920, 3840, 96000)
    assert s.project.to_dict() == inserted.to_dict()
    result = s.apply(remove(), s.revision)
    assert sessions_equal(original, result)
    assert sessions_equal(inserted, s.undo(s.revision))
    assert sessions_equal(result, s.redo(s.revision))


def test_opening_gap_makes_right_edge_tempo_initial():
    s = score()
    p = s.apply(insert(1, 1), s.revision)
    p.tempo_changes.insert(1, TempoChange(1920, 600000))
    s = ProjectSession(p)
    changed = s.apply(remove(1, 1), s.revision)
    assert changed.tempo_changes[:2] == [TempoChange(0, 600000), TempoChange(1920, 750000)]
    assert changed.tracks[0].events[0].tick == 1440


@pytest.mark.parametrize("anchor", [False, True])
def test_pcm_gap_roundtrip_matches_rendered_samples(tmp_path, anchor):
    s, source = pcm_score(tmp_path, 1920, anchor=anchor)
    before = s.project
    original = source.read_bytes()
    expected = render_project(before, tmp_path / "original.wav", sample_rate=8000, tail_seconds=0)
    inserted = s.apply(insert(), s.revision)
    result = s.apply(remove(), s.revision)
    actual = render_project(result, tmp_path / "closed.wav", sample_rate=8000, tail_seconds=0)
    assert read(expected.path) == read(actual.path)
    assert original == source.read_bytes()
    for key in ("id", "asset_id", "source_start", "source_end", "sample_anchor"):
        assert getattr(track_clips(before.tracks[0])[0], key) == getattr(track_clips(result.tracks[0])[0], key)
    assert sessions_equal(inserted, s.undo(s.revision))


@pytest.mark.parametrize("kind, error", [
    ("note", "MIDI events"), ("crossing", "note crosses"), ("control", "MIDI events"),
    ("left-meta", "MIDI events"), ("tempo", "tempo change"), ("section", "contain section"),
    ("overlap", "split section"),
])
def test_refuses_any_occupied_or_crossed_gap(kind, error):
    p = expanded()
    track = p.tracks[0]
    if kind == "note":
        track.add_note(60, 1920, 480)
    elif kind == "crossing":
        track.add_note(60, 1900, 50)
    elif kind == "control":
        track.events.insert(2, MidiEvent(1921, {"type": "pitchwheel", "pitch": 30}))
    elif kind == "left-meta":
        track.events.insert(2, MidiEvent(1920, {"type": "text", "text": "anchor"}, True))
    elif kind == "tempo":
        p.tempo_changes.insert(1, TempoChange(1920, 510000))
    elif kind == "section":
        p.metadata["arrangement_sections"][1]["start_tick"] = 1920
    else:
        p.metadata["arrangement_sections"][0]["end_tick"] = 1921
    s = ProjectSession(p)
    with pytest.raises(ValueError, match=error):
        plan_remove_bars(p, 2, 1)
    with pytest.raises(ValueError, match=error):
        s.apply(remove(), s.revision)
    assert s.project.to_dict() == p.to_dict()


def test_clip_inside_and_fractional_sample_refused(tmp_path):
    s, _ = pcm_score(tmp_path, 2100)
    p = s.project
    # Keep later authored duration even when the PCM starts within the range.
    p.tracks.append(expanded().tracks[0])
    with pytest.raises(ValueError, match="contain an audio clip"):
        plan_remove_bars(p, 2, 1)
    s.apply(insert(), s.revision)
    p = s.project
    p.tempo_changes = [TempoChange(0, 499999)]
    with pytest.raises(ValueError, match="project's audio sample clock"):
        plan_remove_bars(p, 2, 1)
    p.tempo_changes = [TempoChange(0, 500125)]
    clip, = track_clips(p.tracks[0])
    p.tracks[0].metadata["audio_clips"] = [replace(clip, sample_anchor=SampleAnchor(185000, 44100)).to_dict()]
    with pytest.raises(ValueError, match="saved sample clock"):
        plan_remove_bars(p, 2, 1)


def test_cli_preview_stale_confirmation_and_new_output(tmp_path, capsys):
    p = expanded()
    file = save_project(p, tmp_path / "inserted.json")
    expected = file.read_bytes()
    output = tmp_path / "closed.json"
    args = ["remove-empty-bars", str(file), "--first-bar", "2", "--bars", "1"]
    assert cli([*args, "--preview"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["first_bar"], summary["start_tick"], summary["end_tick"]) == (2, 1920, 3840)
    assert cli([*args, "-o", str(output), "--expected-revision", str(p.revision - 1)]) != 0
    assert not output.exists()
    assert cli([*args, "-o", str(output), "--expected-revision", str(p.revision)]) == 0
    assert cli([*args, "-o", str(output)]) != 0
    assert file.read_bytes() == expected
    assert sections(load_project(output))[1].start_tick == 1920


def test_windows_native_menu_cancel_apply_undo(monkeypatch, tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QInputDialog, QMainWindow, QMessageBox
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    p = expanded()
    original = save_project(p, tmp_path / "native.json")
    numbers = iter((2, 1, 2, 1))
    options = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (next(numbers), True))

    def review(box):
        assert "close ticks [1920, 3840)" in box.informativeText()
        return next(options)

    def run(dialog):
        dialog.remove_gap.click()
        assert dialog.current().revision == p.revision
        dialog.remove_gap.click()
        assert "Empty bars removed" in dialog.status.text()
        dialog.done(0)

    monkeypatch.setattr(QMessageBox, "exec", review)
    monkeypatch.setattr(SectionDialog, "exec", run)

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        actions = {a.text().replace("&", ""): a for a in window.findChildren(QAction)}
        try:
            actions["Arrangement sections..."].trigger()
            assert sections(window.controller.project)[1].start_tick == 1920
            actions["Undo"].trigger()
            assert sessions_equal(p, window.controller.project)
        finally:
            window.controller.open(original)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(original)]) == 0


def test_shared_channel_at_splice_refuses_cross_track_state_writes():
    from tunemoves.core import Track

    p = expanded()
    p.tracks.append(Track("Controller", events=[MidiEvent(3840, {"type": "program_change"})]))
    with pytest.raises(ValueError, match="Shared-channel MIDI state"):
        plan_remove_bars(p, 2, 1)
    p.tracks[-1].events[0].message["channel"] = 1
    assert plan_remove_bars(p, 2, 1).samples == 96000
