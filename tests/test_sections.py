"""Sections across undoable edits, exact PCM ranges and packaged desktop timeline."""
from fractions import Fraction
import json
import os
from pathlib import Path
import struct
from threading import Event
import time
import wave

import pytest

from tunemoves.cli import main as cli
from tunemoves.core import TempoChange, Track, load_project, new_project, save_project
from tunemoves.core.arrangement import import_command
from tunemoves.core.commands import ProjectSession
from tunemoves.core.sections import sections
from tunemoves.integrations.timeline import project_snapshot
from tunemoves.render import render_project


def add(name="Chorus", start=240, end=1440):
    return {"type": "set_section", "name": name, "start_tick": start, "end_tick": end}


@pytest.fixture
def arranged(tmp_path):
    project = new_project("Section proof")
    project.tempo_changes.append(TempoChange(480, 750_000))
    track = Track("Source clip")
    project.tracks.append(track)
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        audio.writeframes(b"".join(struct.pack("<hh", x % 1100 - 500, x % 937 - 200)
                                   for x in range(100000)))
    session = ProjectSession(project)
    session.apply(import_command(source, track_id=track.id, start_tick=40), expected_revision=0)
    session.apply(add(), expected_revision=1)
    return session, track.id, source


def test_section_order_nonoverlap_tempo_save_and_undo(arranged, tmp_path):
    session, _, _ = arranged
    original = session.project
    chorus, = sections(original)
    assert chorus.sample_range(original, 48000) == (12000, 96000)
    with pytest.raises(ValueError, match="overlap"):
        session.apply(add("Overlapping", 300, 500), expected_revision=2)
    result = session.apply(add("Intro", 0, 240), expected_revision=2)
    assert [row.name for row in sections(result)] == ["Intro", "Chorus"]
    assert result.tracks == original.tracks
    planned = session.apply(add("Future", 2880, 4320), expected_revision=3)
    assert not project_snapshot(planned)["sections"][-1]["playable"]
    assert session.undo(expected_revision=4).tracks == original.tracks
    updated = session.apply(add("Hook", 240, 1440) | {"section_id": chorus.id}, expected_revision=5)
    path = save_project(updated, tmp_path / "arrangement.tunemoves.json")
    assert [row.id for row in sections(load_project(path))] == [row.id for row in sections(updated)]
    removed = session.apply({"type": "remove_section", "section_id": chorus.id}, expected_revision=6)
    assert [row.name for row in sections(removed)] == ["Intro"]
    assert session.undo(expected_revision=7).tracks == original.tracks


@pytest.mark.parametrize("routed", (False, True))
def test_pcm_slice_matches_full_render_across_tempo_and_automation(arranged, tmp_path, routed):
    session, track, audio = arranged
    if routed:
        session.apply({"type": "set_track_strip", "track_id": track,
                       "strip": {"balance": -0.35, "keyframes": [
                           {"tick": 240, "gain_db": -2}, {"tick": 1000, "gain_db": 3},
                       ]}}, expected_revision=2)
    project = session.project
    section, = sections(project)
    full = render_project(project, tmp_path / "full.wav", cache_dir=tmp_path / "cache", tail_seconds=0)
    excerpt = render_project(project, tmp_path / "chorus.wav", cache_dir=tmp_path / "cache", tail_seconds=0,
                             section_id=section.id)
    first, last = section.sample_range(project, 48000)
    with wave.open(str(full.path), "rb") as a, wave.open(str(excerpt.path), "rb") as b:
        a.setpos(first)
        assert b.getnframes() == excerpt.frames == last - first
        assert a.readframes(last - first) == b.readframes(last - first)
    receipt = json.loads(excerpt.receipt_path.read_bytes())
    assert receipt["section_range"]["start_sample"] == first
    assert receipt["section_range"]["end_sample"] == last
    assert receipt["section_range"]["id"] == section.id
    assert audio.exists()


def test_bad_section_export_preserves_original(arranged, tmp_path):
    session, _, _ = arranged
    invalid = session.apply(add("Beyond", 3000, 3600), expected_revision=2)
    existing = tmp_path / "already.wav"
    existing.write_bytes(b"approved")
    with pytest.raises(ValueError, match="inside authored"):
        render_project(invalid, existing, section_id=sections(invalid)[-1].id, overwrite=True)
    with pytest.raises(ValueError, match="stereo WAV only"):
        render_project(invalid, existing, section_id=sections(invalid)[0].id, spatial_format="adm", overwrite=True)
    assert existing.read_bytes() == b"approved"


def test_cli_uses_saved_section_identifier(arranged, tmp_path, capsys):
    session, _, _ = arranged
    original = save_project(session.project, tmp_path / "original.tunemoves.json")
    saved = original.read_bytes()
    output = tmp_path / "updated.tunemoves.json"
    section, = sections(session.project)
    assert cli(["section-set", str(original), "--id", section.id, "--name", "Hook",
                "--start-tick", "240", "--end-tick", "1000", "-o", str(output)]) == 0
    capsys.readouterr()
    assert cli(["section-list", str(output)]) == 0
    selection, = json.loads(capsys.readouterr().out)["sections"]
    assert selection["name"] == "Hook" and selection["id"] == section.id
    assert cli(["render", str(output), str(tmp_path / "hook.wav"), "--section", section.id,
                "--cache-dir", str(tmp_path / "cache"), "--tail", "0"]) == 0
    rendered = json.loads(capsys.readouterr().out)
    assert rendered["section_range"]["end_tick"] == 1000
    assert original.read_bytes() == saved


def test_native_section_actions_and_shared_lane(arranged, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow
    from tunemoves.desktop.app import main
    from tunemoves.desktop.sections import SectionDialog

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["sections"])
    session, _, _ = arranged
    path = save_project(session.project, tmp_path / "original.tunemoves.json")
    before = path.read_bytes()
    export = tmp_path / "chorus.wav"
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (a[3][1], True))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(export), ""))
    errors = []

    def edit_dialog():
        dialog, = [w for w in app.topLevelWidgets() if isinstance(w, SectionDialog) and w.isVisible()]
        try:
            dialog.new.click()
            dialog.name.setText("Intro")
            dialog.start.setValue(0)
            dialog.end.setValue(240)
            dialog.save.click()
            assert dialog.list.count() == 2
        except Exception as error:
            errors.append(error)
        finally:
            dialog.accept()

    def exercise(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]

        def wait(predicate, *, seconds=10):
            end = time.monotonic() + seconds
            while not predicate():
                assert time.monotonic() < end, window.statusBar().currentMessage()
                QTest.qWait(25)

        def js(code):
            completed = Event()
            result = []

            def receive(value):
                result.append(value)
                completed.set()

            window.page.runJavaScript(code, receive)
            wait(completed.is_set)
            return result[0]

        try:
            actions = window.findChildren(QAction)
            def find(text):
                return next(a for a in actions if text in a.text().replace("&", ""))
            QTimer.singleShot(5, edit_dialog)
            find("Arrangement sections").trigger()
            assert not errors, errors
            wait(lambda: js("document.body.textContent.includes('Intro') && document.body.textContent.includes('Chorus')"))
            found = js("Array.from(document.querySelectorAll('option')).some(el=>el.textContent==='Chorus')")
            assert not found, "Unrendered or unaligned media must not get loop targets"
            window.start_render(tmp_path / "preview.wav", overwrite=False)
            wait(lambda: window.last_render is not None, seconds=25)
            wait(lambda: js("Array.from(document.querySelectorAll('option')).some(el=>el.textContent==='Chorus')"))
            assert js("""(() => {
              const el = document.querySelector('[aria-label="Select loop"]');
              el.value = [...el.options].find(o => o.textContent === 'Chorus').value;
              el.dispatchEvent(new Event('change', {bubbles: true}));
              return true;
            })()""")
            wait(lambda: js("""!!document.querySelector('[aria-label="Enable loop"]:enabled')"""))
            find("Export section WAV").trigger()
            wait(lambda: window.job is None, seconds=25)
            assert export.is_file() and before == path.read_bytes()
            assert window.controller.session.can_undo
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", exercise)
    assert main([str(path)]) == 0


def test_real_native_instrument_sustains_into_section(tmp_path):
    plugin = os.environ.get("TUNEMOVES_TEST_VST3")
    if not plugin:
        pytest.skip("Set TUNEMOVES_TEST_VST3 for actual held-note rendering")
    from tunemoves.instruments.vst3 import capture_instrument, inspect_plugin

    path = Path(plugin)
    python = os.environ.get("TUNEMOVES_VST_PYTHON")
    assignment = capture_instrument(path, inspect_plugin(path, python=python)["names"][0], python=python)
    project = new_project("Held note across a section start")
    track = Track("Native OB-Xf", instrument=assignment)
    track.add_note(57, 0, 960)
    project.tracks = [track]
    session = ProjectSession(project)
    project = session.apply(add("Held", 480, 720), expected_revision=0)
    section, = sections(project)
    result = render_project(project, tmp_path / "held.wav", cache_dir=tmp_path / "cache",
                            tail_seconds=0, vst_python=python, section_id=section.id)
    with wave.open(str(result.path), "rb") as source:
        assert source.getnframes() == result.frames == 12000
        assert any(source.readframes(512)), "A note started before the section must still be sounding"
    assert project.tempo_map.seconds_fraction(section.start_tick) == Fraction(1, 2)
