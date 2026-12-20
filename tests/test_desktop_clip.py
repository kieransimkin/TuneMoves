"""Exercise the packaged editor through the Windows Qt/React bridge."""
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
