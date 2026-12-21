"""Recorded-take comp, sample windows, and desktop selection."""
from io import BytesIO
import json
from pathlib import Path
import struct
import time
from uuid import uuid4
import wave

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import wav
from tunemoves.core import load_project, new_project, save_project
from tunemoves.core.arrangement import inspect_audio, track_clips
from tunemoves.core.audio_recording import recording_command
from tunemoves.core.commands import ProjectSession
from tunemoves.core.sections import sections
from tunemoves.core.take_comp import comp_candidates, plan_comp
from tunemoves.render import render_project
from tunemoves.render.take_comp import audition_take


def session_with_takes(tmp_path):
    session = ProjectSession(new_project("Comp session"))
    for name, start, end in (("Verse", 0, 480), ("Chorus", 480, 960), ("Bridge", 960, 1440)):
        session.apply({"type": "set_section", "name": name, "start_tick": start, "end_tick": end}, session.revision)
    for number, values in enumerate(([700] * 8000, [-450] * 8000, [42] * 3990)):
        path = wav(tmp_path / f"take-{number}.wav", values)
        asset = inspect_audio(path)
        session.apply(recording_command(asset, 0, f"Take {number + 1}", project=session.project), session.revision)
    return session


def command_for(project):
    verse, chorus, _ = sections(project)
    options = comp_candidates(project)
    return {"type": "build_take_comp", "track_id": str(uuid4()), "name": "Vocal comp", "edge_ms": 3,
            "picks": [options[chorus.id][1].pick(), options[verse.id][0].pick()]}


def test_two_take_comp_uses_exact_dry_section_trims_and_undo(tmp_path):
    session = session_with_takes(tmp_path)
    original = session.project
    wave_bytes = [Path(item["path"]).read_bytes() for item in original.assets]
    verse, chorus, bridge = sections(original)
    options = comp_candidates(original)
    assert [len(options[key.id]) for key in (verse, chorus, bridge)] == [2, 2, 0]
    command = command_for(original)
    schema = Path(__file__).parents[1] / "schemas" / "command.schema.json"
    Draft202012Validator(json.loads(schema.read_bytes())).validate(command)
    result = session.apply(command, session.revision)
    track = result.tracks[-1]
    assert result.tracks[:-1] == original.tracks and result.assets == original.assets
    assert [item["section_id"] for item in track.metadata["take_comp"]] == [verse.id, chorus.id]
    clips = track_clips(track)
    assert [(clip.source_start, clip.source_end, clip.sample_anchor.sample, clip.fade_in, clip.fade_out)
            for clip in clips] == [(0, 4000, 0, 24, 24), (4000, 8000, 4000, 24, 24)]
    assert clips[0].asset_id != clips[1].asset_id
    assert load_project(save_project(result, tmp_path / "comp.json")).tracks[-1] == track
    solo = session.apply({"type": "set_mixer", "track_id": track.id, "solo": True},
                         session.revision)
    mix = render_project(solo, tmp_path / "comp.wav", cache_dir=tmp_path / "cache", sample_rate=8000, tail_seconds=0)
    with wave.open(str(mix.path), "rb") as decoded:
        frames = decoded.readframes(8000)
    assert struct.unpack_from("<hh", frames, 24 * 4) == (700, 700)
    assert struct.unpack_from("<hh", frames, 3999 * 4) == (0, 0)
    assert struct.unpack_from("<hh", frames, 4000 * 4) == (0, 0)
    assert struct.unpack_from("<hh", frames, 4024 * 4) == (-450, -450)
    assert session.undo(solo.revision).tracks[:-1] == original.tracks
    assert session.undo(session.revision).tracks == original.tracks
    assert [Path(item["path"]).read_bytes() for item in original.assets] == wave_bytes


def test_rejects_duplicate_and_stale_choices_and_verifies_preview_audio(tmp_path):
    session = session_with_takes(tmp_path)
    p = session.project
    selections = command_for(p)
    duplicate = {**selections, "picks": [*selections["picks"], selections["picks"][0]]}
    with pytest.raises(ValueError, match="one take per section"):
        session.apply(duplicate, session.revision)
    wrong = {**selections, "picks": [{**selections["picks"][0], "clip_id": str(uuid4())}]}
    with pytest.raises(ValueError, match="no longer covers"):
        session.apply(wrong, session.revision)
    with pytest.raises(ValueError, match="fade milliseconds"):
        plan_comp(p, selections["picks"], 50)
    assert session.revision == p.revision
    candidate = comp_candidates(p)[sections(p)[0].id][0]
    with wave.open(BytesIO(audition_take(p, candidate, 0)), "rb") as preview:
        assert preview.getnframes() == 4000 and preview.readframes(1) == struct.pack("<hh", 700, 700)
    file = Path(candidate.asset.path)
    content = file.read_bytes()
    file.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    with pytest.raises(ValueError, match="Audio source changed"):
        audition_take(p, candidate, 0)


def test_windows_comp_menu_reviews_and_commits_one_track(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop import take_comp

    app = QApplication.instance() or QApplication([])
    p = session_with_takes(tmp_path).project
    path = save_project(p, tmp_path / "untouched.json")
    before = path.read_bytes()
    listened = []

    class Preview:
        busy = False

        def __init__(self, parent, finished):
            pass

        def require_output(self):
            pass

        def stop(self):
            self.busy = False

        def play(self, data):
            self.busy = True
            listened.append(data)

    monkeypatch.setattr(take_comp, "QtBeatPlayback", Preview)

    def review(dialog):
        verse, chorus, bridge = sections(p)
        assert not dialog.build.isEnabled() and not dialog.selectors[bridge.id].isEnabled()
        dialog.selectors[verse.id].setCurrentIndex(1)
        dialog.selectors[chorus.id].setCurrentIndex(2)
        dialog.preview_buttons[chorus.id].click()
        deadline = time.monotonic() + 8
        while not listened:
            assert time.monotonic() < deadline, dialog.note.text()
            QTest.qWait(15)
        assert dialog.parent().controller.project.tracks == p.tracks
        dialog.build.click()
        return dialog.result()

    def examine(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [item for item in window.findChildren(QAction) if "Build take" in item.text()]
            action.trigger()
            changed = window.controller.project
            assert changed.revision == p.revision + 1
            assert changed.tracks[:-1] == p.tracks and len(track_clips(changed.tracks[-1])) == 2
            assert window.edit({"type": "undo"}) and window.controller.project.tracks == p.tracks
            assert path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(take_comp.TakeCompDialog, "exec", review)
    monkeypatch.setattr(QApplication, "exec", examine)
    assert main([str(path)]) == 0
