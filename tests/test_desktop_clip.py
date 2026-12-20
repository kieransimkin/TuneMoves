"""Exercise the packaged editor through the Windows Qt/React bridge."""
import json
from threading import Event
import time

import pytest

from test_generated_take import take as take_fixture
from tunemoves.core import new_project, save_project
from tunemoves.core.arrangement import track_clips
from tunemoves.core.commands import ProjectSession
from tunemoves.core.takes import inspect_take

take = take_fixture


def test_packaged_clip_editor_moves_trims_removes_and_undoes(take, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["clip-editor-test"])
    receipt, audio, _ = take
    original = audio.read_bytes()
    session = ProjectSession(new_project("Take editorial check"))
    project = session.apply(inspect_take(receipt).import_command(), expected_revision=0)
    path = save_project(project, tmp_path / "original.tunemoves.json")
    before = path.read_bytes()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait_for(predicate):
            limit = time.monotonic() + 8
            while not predicate():
                assert time.monotonic() < limit, "Timed out waiting for the desktop bridge"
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
            wait_for(lambda: js("!!document.querySelector('.clip-form button[type=submit]:enabled')"))
            assert js("document.querySelector('#clip-heading').textContent") == "Braided Rhodes"
            assert js("""(() => {
              const form = document.querySelector('.clip-form');
              const fields = {'Start in beats':'2.5', 'Source in (samples)':'20',
                'Source out (exclusive)':'200', 'Fade in (samples)':'10', 'Clip gain (dB)':'-3'};
              const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
              for (const label of form.querySelectorAll('label')) {
                const value = fields[label.childNodes[0].textContent.trim()];
                if (value === undefined) continue;
                const input = label.querySelector('input');
                set.call(input,value);
                input.dispatchEvent(new Event('input',{bubbles:true}));
              }
              return true;
            })()""")
            assert js("document.querySelector('.clip-form button[type=submit]').click(); true")
            wait_for(lambda: window.controller.session.revision == project.revision + 1)
            edited, = track_clips(window.controller.project.tracks[0])
            assert (edited.start_tick, edited.source_start, edited.source_end,
                    edited.fade_in, edited.gain_db) == (1200, 20, 200, 10, -3)
            assert audio.read_bytes() == original and path.read_bytes() == before
            wait_for(lambda: js("!!document.querySelector('.clip-form .subtle-danger:enabled')"))
            assert js("document.querySelector('.clip-form .subtle-danger').click(); true")
            wait_for(lambda: window.controller.session.revision == project.revision + 2)
            assert not track_clips(window.controller.project.tracks[0])
            wait_for(lambda: js("document.querySelector('#clip-heading')?.textContent") == "No clips on this track")
            wait_for(lambda: js("""[...document.querySelectorAll('button')]
                .some(b=>b.textContent==='Undo' && !b.disabled)"""))
            assert js("""[...document.querySelectorAll('button')].find(b=>b.textContent==='Undo').click();true""")
            wait_for(lambda: window.controller.session.revision == project.revision + 3)
            assert track_clips(window.controller.project.tracks[0]) == [edited]
            assert audio.read_bytes() == original and path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0


def test_packaged_clip_drag_and_trim_with_qt_pointer(tmp_path, monkeypatch):
    import wave

    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow
    from tunemoves.core import Track
    from tunemoves.core.arrangement import import_command
    from tunemoves.desktop.app import main

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["clip-gesture-test"])
    audio = tmp_path / "Gesture.wav"
    with wave.open(str(audio), "wb") as target:
        target.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        target.writeframes(b"\xa0\x01" * 16000)
    original = audio.read_bytes()
    project = new_project("Real pointer gestures")
    track = Track("Take")
    project.tracks.extend((track, Track("MIDI lane")))
    session = ProjectSession(project)
    project = session.apply(import_command(audio, track.id, 480), expected_revision=0)
    path = save_project(project, tmp_path / "gestures.tunemoves.json")
    before = path.read_bytes()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait_for(predicate):
            limit = time.monotonic() + 8
            while not predicate():
                assert time.monotonic() < limit, "Timed out waiting for clip gesture"
                QTest.qWait(25)

        def js(script):
            result = []
            window.page.runJavaScript(script, result.append)
            wait_for(lambda: bool(result))
            return result[0]

        def drag(selector, delta, cancel=False):
            box = json.loads(js("""(() => {
              const el = document.querySelector('%s');
              el.scrollIntoView({block:'nearest', inline:'nearest'});
              const box = el.getBoundingClientRect();
              const axis = el.closest('.tm-audio-lane').getBoundingClientRect().width;
              return JSON.stringify([box.x + box.width/2,box.y + box.height/2,axis]);
            })()""" % selector))
            body = window.view.focusProxy()
            start = body.mapFrom(window.view, QPoint(round(box[0]), round(box[1])))
            end = start + QPoint(round(delta * box[2] / 8), 0)
            middle = start + (end - start) / 2
            baseline = window.controller.session.revision
            QTest.mousePress(body, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(body, middle, delay=25)
            QTest.mouseMove(body, end, delay=25)
            QTest.qWait(80)
            assert window.controller.session.revision == baseline
            if cancel:
                QTest.keyClick(body, Qt.Key.Key_Escape)
            QTest.mouseRelease(body, Qt.MouseButton.LeftButton, pos=end)
            return round(delta * box[2] / 8) * 8 / box[2]

        try:
            wait_for(lambda: js("!!document.querySelector('.tm-trim')"))
            drag(".tm-clip-body", 0.6, cancel=True)
            QTest.qWait(120)
            assert window.controller.session.revision == project.revision
            move = drag(".tm-clip-body", 0.6)
            wait_for(lambda: window.controller.session.revision == project.revision + 1)
            moved, = track_clips(window.controller.project.tracks[0])
            assert moved.start_tick == round((0.5 + move) * 960)
            assert (moved.source_start, moved.source_end) == (0, 16000)
            wait_for(lambda: js("!!document.querySelector('.tm-trim:last-child')"))
            trim = drag(".tm-trim:last-child", -0.4)
            wait_for(lambda: window.controller.session.revision == project.revision + 2)
            trimmed, = track_clips(window.controller.project.tracks[0])
            assert trimmed.start_tick == moved.start_tick
            assert abs(trimmed.source_end - (16000 + round(trim * 8000))) <= 10
            left = drag(".tm-trim:first-child", 0.25)
            wait_for(lambda: window.controller.session.revision == project.revision + 3)
            both, = track_clips(window.controller.project.tracks[0])
            assert both.start_tick == round(trimmed.start_tick + left * 960)
            assert both.source_start == round((both.start_tick - trimmed.start_tick) * 8000 / 960)
            assert both.source_end == trimmed.source_end
            wait_for(lambda: js("""[...document.querySelectorAll('button')]
                .some(b=>b.textContent==='Undo' && !b.disabled)"""))
            assert js("""[...document.querySelectorAll('button')].find(b=>b.textContent==='Undo').click();true""")
            wait_for(lambda: window.controller.session.revision == project.revision + 4)
            assert track_clips(window.controller.project.tracks[0]) == [trimmed]

            def drop_on(selector):
                boxes = json.loads(js("""(() => {
                  const body = document.querySelector('.tm-clip-body');
                  const target = document.querySelector(%s);
                  const a = body.getBoundingClientRect(), b = target.getBoundingClientRect();
                  const x = a.x+a.width/2, y = b.y+b.height/2;
                  const hit = document.elementFromPoint(x,y);
                  return JSON.stringify([x,a.y+a.height/2,y,hit?.className,innerHeight]);
                })()""" % json.dumps(selector)))
                proxy = window.view.focusProxy()
                start = proxy.mapFrom(window.view, QPoint(round(boxes[0]), round(boxes[1])))
                end = proxy.mapFrom(window.view, QPoint(round(boxes[0]), round(boxes[2])))
                base = window.controller.session.revision
                QTest.mousePress(proxy, Qt.MouseButton.LeftButton, pos=start)
                QTest.mouseMove(proxy, end, delay=70)
                QTest.qWait(60)
                if selector.startswith("[data-"):
                    wait_for(lambda: js("!!document.querySelector('.tm-drop-track')"))
                highlighted = js("!!document.querySelector('.tm-drop-track')")
                assert window.controller.session.revision == base
                QTest.mouseRelease(proxy, Qt.MouseButton.LeftButton, pos=end)
                return highlighted

            # A MIDI lane is not a drop target and must not move the clip in time either.
            assert not drop_on(".rts-lane:has(.rts-title) .rts-track:not(:has(.tm-audio-lane))")
            QTest.qWait(100)
            assert window.controller.session.revision == project.revision + 4
            assert js("""[...document.querySelectorAll('button')]
              .find(b=>b.textContent==='Add audio track').click();true""")
            wait_for(lambda: window.controller.session.revision == project.revision + 5)
            dest = window.controller.project.tracks[-1].id
            selector = f'[data-tm-audio-track="{dest}"]'
            wait_for(lambda: js("!!document.querySelector(" + json.dumps(selector) + ")"))
            # The snapshot arrives before its command status. Do not begin
            # the next pointer gesture while the native editor is still busy.
            wait_for(lambda: js("""[...document.querySelectorAll('button')]
              .some(b=>b.textContent==='Add audio track' && !b.disabled)"""))
            assert js("document.querySelector('.timeline-viewport').style.height='620px'; window.scrollBy(0,200); true")
            assert drop_on(selector)
            wait_for(lambda: window.controller.session.revision == project.revision + 6)
            assert not track_clips(window.controller.project.tracks[0])
            assert track_clips(window.controller.project.tracks[-1]) == [trimmed]
            wait_for(lambda: js("document.querySelector('.edit-toolbar select').value") == dest)
            wait_for(lambda: js("""[...document.querySelectorAll('button')]
                .some(b=>b.textContent==='Undo' && !b.disabled)"""))
            assert js("""[...document.querySelectorAll('button')].find(b=>b.textContent==='Undo').click();true""")
            wait_for(lambda: window.controller.session.revision == project.revision + 7)
            assert track_clips(window.controller.project.tracks[0]) == [trimmed]
            assert not track_clips(window.controller.project.tracks[-1])
            assert audio.read_bytes() == original and path.read_bytes() == before
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0
