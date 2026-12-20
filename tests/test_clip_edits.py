"""Offline PCM proof and native entry point for clip edits."""
from copy import deepcopy
import json
from math import cos, pi, sin
from pathlib import Path
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import read, session_with_clip, update, wav
from tunemoves.cli import main
from tunemoves.core import TempoChange, load_project, save_project
from tunemoves.core.arrangement import import_command, track_clips
from tunemoves.core.crossfades import track_crossfades
from tunemoves.core.sections import sections
from tunemoves.render import render_project


def fixture(tmp_path):
    a = wav(tmp_path / "outgoing.wav", [1600, 0] * 10000, rate=8000, channels=2)
    b = wav(tmp_path / "incoming.wav", [0, 2000] * 10000, rate=16000, channels=2)
    session, track = session_with_clip(a)
    session.apply({"type": "set_tempo", "tick": 480, "bpm": 100}, session.revision)
    session.apply(import_command(b, track, 890), session.revision)
    one, two = track_clips(session.project.tracks[0])
    return session, track, one, two, a, b


def crossfade(track, left, right, curve="linear"):
    return {"type": "set_audio_crossfade", "track_id": track, "outgoing_id": left.id,
            "incoming_id": right.id, "curve": curve}


def render(project, name, **kwargs):
    return render_project(project, name, cache_dir=name.parent / "cache", sample_rate=8000,
                          tail_seconds=0, **kwargs)


@pytest.mark.parametrize("curve", ["linear", "equal-power"])
def test_real_mixed_rate_crossfade_and_section_samples(tmp_path, curve):
    session, track, left, right, a, b = fixture(tmp_path)
    original = a.read_bytes(), b.read_bytes()
    project = session.apply(crossfade(track, left, right, curve), session.revision)
    result = render(project, tmp_path / "mixed.wav")
    samples = read(result.path)
    start, end = 8100, 10000
    assert samples[start - 1:start + 1] == [(1600, 0)] * 2
    assert samples[end - 1:end + 1] == [(0, 2000)] * 2
    for i in (start + 1, 8191, 8192, (start + end) // 2, end - 2):
        phase = (i - start) / (end - start - 1)
        a_gain, b_gain = (1 - phase, phase) if curve == "linear" else (cos(phase * pi / 2), sin(phase * pi / 2))
        assert samples[i] == (round(1600 * a_gain), round(2000 * b_gain))
    first, second = json.loads(result.receipt_path.read_bytes())["audio_clips"]
    assert first["crossfades"] == [{"start_sample": start, "end_sample": end, "rising": False,
                                   "curve": curve, "partner_id": right.id}]
    assert second["crossfades"][0]["rising"] is True
    marked = session.apply({"type": "set_section", "name": "Transition", "start_tick": 900, "end_tick": 1100},
                           session.revision)
    section, = sections(marked)
    subset = render(marked, tmp_path / "section.wav", section_id=section.id)
    lo, hi = section.sample_range(marked, 8000)
    assert read(subset.path) == samples[lo:hi]
    assert (a.read_bytes(), b.read_bytes()) == original


def test_inactive_links_reactivate_and_undo_restores_removed_pair(tmp_path):
    session, track, left, right, _, _ = fixture(tmp_path)
    command = crossfade(track, left, right)
    initial = session.apply(command, session.revision)
    initial_render = render(initial, tmp_path / "initial.wav").path.read_bytes()
    moved = update(session, track, {"start_tick": 1200}, index=1)
    assert track_crossfades(moved.tracks[0])
    inactive = render(moved, tmp_path / "inactive.wav")
    assert not any("crossfades" in row for row in inactive.audio_clips)
    again = update(session, track, {"start_tick": right.start_tick}, index=1)
    assert render(again, tmp_path / "again.wav").path.read_bytes() == initial_render
    session.apply({"type": "remove_audio_clip", "track_id": track, "clip_id": right.id}, session.revision)
    assert not track_crossfades(session.project.tracks[0])
    session.apply({"type": "undo"}, session.revision)
    assert track_crossfades(session.project.tracks[0])[0].incoming_id == right.id
    session.apply({"type": "add_audio_track", "name": "New"}, session.revision)
    target = session.project.tracks[-1].id
    session.apply({"type": "move_audio_clip", "track_id": track, "clip_id": right.id,
                   "target_track_id": target}, session.revision)
    assert not track_crossfades(session.project.tracks[0])
    assert not track_crossfades(session.project.tracks[-1])


def test_split_one_edit_byte_exact_at_matched_rate_and_cli_schema(tmp_path):
    source = wav(tmp_path / "original.wav", [i * 13 - 6500 for i in range(1000)], rate=8000)
    original = source.read_bytes()
    session, track = session_with_clip(source, 8)
    session.project.sample_rate = 8000
    session.project.tempo_changes.append(TempoChange(16, 550000))
    update(session, track, {"source_start": 10, "source_end": 990, "fade_in": 19, "fade_out": 33, "gain_db": -1})
    before = session.project
    clip, = track_clips(before.tracks[0])
    right_id = str(uuid4())
    cmd = {"type": "split_audio_clip", "track_id": track, "clip_id": clip.id, "split_tick": 48,
           "right_id": right_id}
    schema = json.loads((Path(__file__).parents[1] / "schemas/command.schema.json").read_bytes())
    Draft202012Validator(schema).validate(cmd)
    split = session.apply(cmd, session.revision)
    left, right = track_clips(split.tracks[0])
    assert left.id == clip.id and right.id == right_id
    assert left.source_end == right.source_start and left.asset_id == right.asset_id
    assert left.fade_in == 19 and left.fade_out == right.fade_in == 0 and right.fade_out == 33
    assert render(before, tmp_path / "before.wav").path.read_bytes() == render(split, tmp_path / "after.wav").path.read_bytes()
    undone = session.apply({"type": "undo"}, session.revision)
    assert track_clips(undone.tracks[0]) == [clip]
    score = save_project(before, tmp_path / "before.tunemoves.json")
    patch = tmp_path / "commands.json"
    patch.write_text(json.dumps(cmd), encoding="utf-8")
    edited = tmp_path / "after.tunemoves.json"
    assert main(["edit", str(score), "--commands", str(patch), "--output", str(edited),
                 "--expected-revision", str(before.revision)]) == 0
    assert track_clips(load_project(edited).tracks[0]) == [left, right]
    assert source.read_bytes() == original


def test_invalid_edits_are_transactional(tmp_path):
    session, track, left, right, _, _ = fixture(tmp_path)
    before = session.project.to_dict()
    for bad in (crossfade(track, right, left), crossfade(track, left, right, "quadratic"),
                crossfade(track, left, left), {"type": "split_audio_clip", "track_id": track,
                                              "clip_id": left.id, "split_tick": 0}):
        with pytest.raises(ValueError):
            session.apply(bad, session.revision)
        assert session.project.to_dict() == before
    project = session.apply(crossfade(track, left, right), session.revision)
    with pytest.raises(ValueError, match="linked crossfade"):
        session.apply({"type": "split_audio_clip", "track_id": track, "clip_id": left.id, "split_tick": 2},
                      session.revision)
    corrupt = deepcopy(project.to_dict())
    corrupt["tracks"][0]["metadata"]["audio_crossfades"][0]["incoming_id"] = str(uuid4())
    with pytest.raises(ValueError, match="own track"):
        type(project).from_dict(corrupt)


def test_native_clip_editor_crossfade_and_split(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main as desktop
    from tunemoves.desktop.clip_edits import ClipEditDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["clip editing"])
    session, _, left, right, _, _ = fixture(tmp_path)
    saved = save_project(session.project, tmp_path / "session.tunemoves.json")
    original = saved.read_bytes()
    errors = []

    def edit_dialog(window):
        dialog, = [d for d in app.topLevelWidgets() if isinstance(d, ClipEditDialog) and d.isVisible()]
        try:
            assert dialog.outgoing.currentData() == left.id and dialog.incoming.currentData() == right.id
            dialog.crossfade_button.click()
            assert track_crossfades(window.controller.project.tracks[0])[0].curve == "equal-power"
            assert not dialog.split_button.isEnabled()
            dialog.remove_button.click()
            assert dialog.split_button.isEnabled()
            dialog.tick.setText("50")
            dialog.split_button.click()
            assert len(track_clips(window.controller.project.tracks[0])) == 3
        except Exception as error:
            errors.append(error)
        finally:
            dialog.accept()

    def native_loop(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Clip splits" in a.text()]
            QTimer.singleShot(15, lambda: edit_dialog(window))
            action.trigger()
            if errors:
                raise errors[0]
            assert window.controller.session.can_undo and saved.read_bytes() == original
        finally:
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", native_loop)
    assert desktop([str(saved)]) == 0
