"""Sample-locked clips keep absolute time alongside beat-locked material."""
import json
from pathlib import Path
from threading import Event
import time

import pytest
from jsonschema import Draft202012Validator

from test_arrangement import read, session_with_clip, wav
from tunemoves.core import load_project, save_project
from tunemoves.core.arrangement import SampleAnchor, import_command, track_clips
from tunemoves.core.bundle import pack_bundle, restore_bundle
from tunemoves.core.crossfades import project_overlap
from tunemoves.core.arrangement import audio_assets
from tunemoves.integrations.timeline import project_snapshot
from tunemoves.render import render_project
from tunemoves.render.preflight import inspect_render


def place(session, track, clip, sample, rate=48000):
    return session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                          "changes": {"sample_anchor": {"sample": sample, "sample_rate": rate}}},
                         session.revision)


def render(project, output, rate=48000):
    return render_project(project, output, sample_rate=rate, tail_seconds=0, cache_dir=output.parent / "cache")


def test_tempo_change_keeps_sample_locked_audio_but_moves_beat_clip(tmp_path):
    path = wav(tmp_path / "pinned.wav", [2100] * 100, rate=48000)
    session, track = session_with_clip(path, start_tick=480)
    original, = track_clips(session.project.tracks[0])
    project = place(session, track, original, 24001)
    base = wav(tmp_path / "beat.wav", [700] * 100, rate=48000)
    session.apply(import_command(base, track, 480), session.revision)
    project = session.apply({"type": "set_tempo", "tick": 0, "bpm": 60}, session.revision)
    pinned, musical = track_clips(project.tracks[0])
    assert pinned.sample_anchor == SampleAnchor(24001, 48000) and musical.sample_anchor is None
    assert pinned.start_sample_at(project.tempo_map, 48000) == 24001
    assert pinned.start_sample_at(project.tempo_map, 96000) == 48002
    assert musical.start_sample_at(project.tempo_map, 48000) == 48000
    snapshot = project_snapshot(project, editable=True)
    a, b = snapshot["lanes"][0]["audio_clips"]
    assert (a["start_tick"], b["start_tick"]) == (240, 480)
    assert a["start"] == 24001 / 48000 and b["start"] == 1
    assert (a["project_sample"], b["project_sample"]) == (24001, 48000)
    assert a["sample_anchor"] == {"sample": 24001, "sample_rate": 48000}
    result = render(project, tmp_path / "mixed.wav")
    samples = read(result.path)
    assert (samples[24000], samples[24001], samples[48000]) == ((0, 0), (2100, 2100), (700, 700))
    assert inspect_render(project, tail_seconds=0).expected_frames == result.frames == 48100


def test_anchored_split_move_unpin_and_bundle(tmp_path):
    path = wav(tmp_path / "dialog.wav", [i * 5 for i in range(500)], rate=48000)
    session, track = session_with_clip(path)
    clip, = track_clips(session.project.tracks[0])
    solo = place(session, track, clip, 24001)
    cmd = {"type": "split_audio_clip", "track_id": track, "clip_id": clip.id, "split_tick": 482}
    cut = session.apply(cmd, session.revision)
    left, right = track_clips(cut.tracks[0])
    assert left.sample_anchor == SampleAnchor(24001, 48000) and right.sample_anchor == SampleAnchor(24100, 48000)
    assert left.source_end == right.source_start == 99
    assert render(solo, tmp_path / "before.wav").path.read_bytes() == render(cut, tmp_path / "after.wav").path.read_bytes()
    added = session.apply({"type": "add_audio_track", "name": "Next track"}, session.revision)
    move = {"type": "move_audio_clip", "track_id": track, "clip_id": right.id,
            "target_track_id": added.tracks[-1].id, "sample_anchor": {"sample": 24107, "sample_rate": 48000}}
    moved = session.apply(move, session.revision)
    new, = track_clips(moved.tracks[-1])
    assert new.id == right.id and new.sample_anchor == SampleAnchor(24107, 48000)
    bundle = pack_bundle(moved, tmp_path / "mix.zip")
    reopened = load_project(restore_bundle(bundle.path, tmp_path / "restored").project_path)
    assert track_clips(reopened.tracks[-1]) == [new]
    unpinned = session.apply({"type": "update_audio_clip", "track_id": added.tracks[-1].id, "clip_id": right.id,
                               "changes": {"sample_anchor": None}}, session.revision)
    beat_clip, = track_clips(unpinned.tracks[-1])
    assert beat_clip.sample_anchor is None and beat_clip.start_tick == 482
    assert "sample_anchor" not in beat_clip.to_dict()


def test_crossfade_uses_time_lock_and_rejects_conflicting_coordinates(tmp_path):
    source = wav(tmp_path / "a.wav", [1000] * 100, rate=48000)
    session, track = session_with_clip(source)
    a, = track_clips(session.project.tracks[0])
    source_b = wav(tmp_path / "b.wav", [600] * 100, rate=48000)
    session.apply(import_command(source_b, track, 1), session.revision)
    current = place(session, track, a, 1)
    a, b = track_clips(current.tracks[0])
    assert project_overlap(current, a, b, audio_assets(current)) == (50, 101)
    changed = session.apply({"type": "set_tempo", "tick": 0, "bpm": 60}, session.revision)
    assert project_overlap(changed, a, b, audio_assets(changed)) is None
    schema = json.loads((Path(__file__).parents[1] / "schemas/command.schema.json").read_bytes())
    valid = {"type": "update_audio_clip", "track_id": track, "clip_id": a.id,
             "changes": {"sample_anchor": {"sample": 123, "sample_rate": 48000}}}
    Draft202012Validator(schema).validate(valid)
    for bad in ({"sample": True, "sample_rate": 48000}, {"sample": 100, "sample_rate": 1000}, {"sample": 3}):
        with pytest.raises(ValueError):
            session.apply({**valid, "changes": {"sample_anchor": bad}}, session.revision)
    with pytest.raises(ValueError, match="not both"):
        session.apply({**valid, "changes": {**valid["changes"], "start_tick": 123}}, session.revision)
    assert session.project.to_dict() == changed.to_dict()


def test_packaged_inspector_locks_clip_at_entered_sample(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["absolute-clip-test"])
    audio = wav(tmp_path / "native.wav", [1400] * 800, rate=48000)
    session, _ = session_with_clip(audio, start_tick=480)
    project = session.project
    saved = save_project(project, tmp_path / "native.tunemoves.json")
    before = saved.read_bytes()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait_for(predicate):
            limit = time.monotonic() + 9
            while not predicate():
                assert time.monotonic() < limit, "Timed out waiting for the clip command"
                QTest.qWait(25)

        def js(script):
            done = Event()
            value = []

            def receive(result):
                value.append(result)
                done.set()
            window.page.runJavaScript(script, receive)
            wait_for(done.is_set)
            return value[0]

        try:
            ready = "!!Array.from(document.querySelectorAll('.clip-form label')).find(l => l.textContent.startsWith('Clip timebase'))"
            wait_for(lambda: js(ready))
            js("""(() => {
              const label = [...document.querySelectorAll('.clip-form label')].find(l=>l.textContent.startsWith('Clip timebase'));
              const select = label.querySelector('select'); select.value = 'samples';
              select.dispatchEvent(new Event('change',{bubbles:true})); return true;
            })()""")
            wait_for(lambda: js("[...document.querySelectorAll('.clip-form label')].some(l=>l.textContent.startsWith('Start sample'))"))
            js("""(() => {
              const label = [...document.querySelectorAll('.clip-form label')].find(l=>l.textContent.startsWith('Start sample'));
              const input = label.querySelector('input');
              Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,'24017');
              input.dispatchEvent(new Event('input',{bubbles:true}));
              document.querySelector('.clip-form button[type=submit]').click(); return true;
            })()""")
            wait_for(lambda: window.controller.session.revision == project.revision + 1)
            clip, = track_clips(window.controller.project.tracks[0])
            assert clip.sample_anchor == SampleAnchor(24017, 48000)
            window.edit({"type": "set_tempo", "tick": 0, "bpm": 60})
            wait_for(lambda: js("[...document.querySelectorAll('.clip-form label')].find(l=>l.textContent.startsWith('Start sample'))?.querySelector('input')?.value") == "24017")
            assert saved.read_bytes() == before
        finally:
            window.controller.open(saved)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(saved)]) == 0
