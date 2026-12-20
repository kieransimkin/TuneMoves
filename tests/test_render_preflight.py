"""Render-readiness proof with synthetic media, no microphone or plugin execution."""
import json
import sys
import time
from types import SimpleNamespace

import pytest

from soundfont_factory import make_soundfont
from test_arrangement import session_with_clip, wav
from test_track_freeze import print_pcm, score
from tunemoves.cli import main
from tunemoves.core import ProjectSession, Track, new_project, save_project
from tunemoves.core.arrangement import import_command
from tunemoves.core.mix_routing import mix_buses
from tunemoves.core.sections import sections
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render import freeze, render_project
from tunemoves.render.preflight import inspect_render


def test_batch_blockers_and_read_only_check(tmp_path, monkeypatch):
    a = wav(tmp_path / "gone.wav", [100] * 64)
    b = wav(tmp_path / "replacement.wav", [200] * 64)
    session, first = session_with_clip(a)
    session.apply({"type": "add_audio_track", "name": "Changed audio"}, session.revision)
    second = session.project.tracks[-1].id
    session.apply(import_command(b, second), session.revision)
    project = session.project
    midi = Track("Unassigned")
    midi.add_note(60, 0, 480)
    project.tracks.append(midi)
    a.unlink()
    b.write_bytes(b"changed")
    destination = tmp_path / "not-created" / "render.wav"
    cache = tmp_path / "not-a-cache-yet"
    snapshot = project.to_dict()

    def forbidden(*_args, **_kwargs):
        pytest.fail("A read-only check must not start a render process.")

    monkeypatch.setattr("tunemoves.render.project.run_process", forbidden)
    result = inspect_render(project, destination=destination, cache_dir=cache, tail_seconds=0)
    assert not result.ready
    assert {(item.code, item.track_id) for item in result.findings} == {
        ("audio-source", first), ("audio-source", second), ("instrument-assignment", midi.id)}
    assert all(row["status"] == "blocked" for row in result.tracks)
    assert project.to_dict() == snapshot
    assert not destination.parent.exists() and not cache.exists()
    assert b.read_bytes() == b"changed"


def test_muted_bus_send_and_matching_render_window(tmp_path):
    a = wav(tmp_path / "audible.wav", [1000] * 16000, rate=8000)
    b = wav(tmp_path / "missing-muted.wav", [100] * 16000, rate=8000)
    session, first = session_with_clip(a)
    session.apply({"type": "add_audio_track", "name": "Silent track"}, session.revision)
    second = session.project.tracks[-1].id
    session.apply(import_command(b, second), session.revision)
    for name in ("Main group", "Return"):
        session.apply({"type": "add_mix_bus", "name": name}, session.revision)
    main_bus, aux = mix_buses(session.project)
    session.apply({"type": "set_mix_bus", "bus_id": main_bus, "changes": {"mute": True}}, session.revision)
    session.apply({"type": "set_track_strip", "track_id": first,
                   "strip": {"bus_id": main_bus, "sends": [{"bus_id": aux, "tap": "pre", "gain_db": 0}]}}, session.revision)
    session.apply({"type": "set_track_strip", "track_id": second,
                   "strip": {"bus_id": main_bus}}, session.revision)
    project = session.apply({"type": "set_section", "name": "First part", "start_tick": 240, "end_tick": 960},
                            session.revision)
    b.unlink()
    section, = sections(project)
    path = tmp_path / "master.wav"
    opts = {"sample_rate": 8000, "tail_seconds": 0, "cache_dir": tmp_path / "cache", "section_id": section.id}
    result = inspect_render(project, destination=path, **opts)
    assert result.ready and not result.findings
    assert result.output["estimated_wav_bytes"] == 44 + 4 * result.expected_frames
    assert result.tracks[1]["reason"] == "muted bus"
    rendered = render_project(project, path, **opts)
    assert (rendered.frames, rendered.section_range) == (result.expected_frames, result.section)
    assert rendered.path.stat().st_size == result.output["estimated_wav_bytes"]
    assert not inspect_render(project, destination=path, **opts).ready


def test_stale_frozen_print_no_plugin_probe(tmp_path, monkeypatch):
    project, track = score()
    monkeypatch.setattr(freeze, "render_project", print_pcm)
    path = tmp_path / "frozen.wav"
    command = freeze.print_instrument(project, track.id, path, tail_seconds=0.25)
    session = ProjectSession(project)
    frozen = session.apply(command, session.revision)
    result = inspect_render(frozen, tail_seconds=0, vst_python=tmp_path / "missing.exe")
    assert result.ready and result.expected_frames == 60000
    assert result.tracks[0]["kind"] == "frozen"
    stale = session.apply({"type": "set_tempo", "tick": 0, "bpm": 100}, session.revision)
    path.unlink()
    result = inspect_render(stale)
    assert {f.code for f in result.findings} == {"freeze-settings", "frozen-source"}


def test_cli_destination_disk_and_explicit_overwrite(tmp_path, monkeypatch, capsys):
    path = wav(tmp_path / "input.wav", [1000] * 64)
    session, _ = session_with_clip(path)
    score_path = save_project(session.project, tmp_path / "score.tunemoves.json")
    base = ["render-check", str(score_path), "--tail", "0", "--cache-dir", str(tmp_path / "cache")]
    assert main([*base, "--output", str(path), "--force"]) == 2
    output = json.loads(capsys.readouterr().out)
    assert output["findings"][0]["code"] == "output-conflict"
    assert "must not replace" in output["findings"][0]["message"]

    monkeypatch.setattr("tunemoves.render.preflight.shutil.disk_usage", lambda *_: SimpleNamespace(free=1))
    proposed = tmp_path / "folder" / "new.wav"
    assert main([*base, "--output", str(proposed)]) == 2
    output = json.loads(capsys.readouterr().out)
    assert output["findings"][0]["code"] == "output-space"
    assert not proposed.parent.exists()
    assert main(base) == 0
    assert json.loads(capsys.readouterr().out)["ready_for_attempt"] is True


def test_vst3_read_only_interpreter_and_cancel(tmp_path):
    path = tmp_path / "read-only.vst3"
    path.write_bytes(b"These bytes are not executable and never loaded.")
    from tunemoves.instruments.soundfont import file_sha256

    session, _ = session_with_clip(wav(tmp_path / "a.wav", [200] * 64))
    project = session.project
    track = Track("Offline VST", instrument={"kind": "vst3", "schema_version": 1, "path": str(path),
                                             "sha256": file_sha256(path), "plugin_name": "Test", "state_b64": ""})
    track.add_note(61, 0, 120)
    project.tracks.append(track)
    missing = inspect_render(project, vst_python=tmp_path / "not installed.exe")
    assert [f.code for f in missing.findings] == ["vst3-python-missing"]
    dummy = tmp_path / "do-not-execute.exe"
    dummy.write_text("not an interpreter", encoding="utf-8")
    verified = inspect_render(project, vst_python=dummy)
    assert verified.ready and [f.code for f in verified.findings] == ["vst3-not-started"]
    with pytest.raises(ProcessCancelled):
        inspect_render(project, cancelled=lambda: True)


def test_native_reports_without_exporting_or_editing(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QPlainTextEdit
    from tunemoves.desktop.app import main as desktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["readiness"])
    session, _ = session_with_clip(wav(tmp_path / "heard.wav", [1000] * 640))
    saved = save_project(session.project, tmp_path / "session.tunemoves.json")
    before = saved.read_bytes()
    shown = []

    def dialog_exec(dialog):
        if dialog.windowTitle() == "Render readiness":
            report, = dialog.findChildren(QPlainTextEdit)
            shown.append(report.toPlainText())
        return 0

    monkeypatch.setattr(QDialog, "exec", dialog_exec)

    def run(_):
        window, = [w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
        try:
            action, = [a for a in window.findChildren(QAction) if "Check render readiness" in a.text()]
            action.trigger()
            deadline = time.monotonic() + 8
            while window.job is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            assert len(shown) == 1 and "No blocking issues found" in shown[0]
            assert saved.read_bytes() == before and not window.controller.dirty
            assert window.last_render is None
        finally:
            window.close()
        return 0

    monkeypatch.setattr(QApplication, "exec", run)
    assert desktop([str(saved)]) == 0


def test_soundfont_channel_and_runtime_are_separate_checks(tmp_path, monkeypatch):
    from tunemoves.instruments import soundfont_instrument

    bank = make_soundfont(tmp_path / "synthetic.sf2")
    score = new_project("Bank checks")
    track = Track("Keys", instrument=soundfont_instrument(bank, program=1))
    track.add_note(60, 0, 480, channel=0)
    score.tracks = [track]

    def no_worker(*_args, **_kwargs):
        pytest.fail("The readiness check started a native engine")

    monkeypatch.setattr("tunemoves.render.project.run_process", no_worker)
    verified = inspect_render(score, executable=sys.executable)
    assert verified.ready and [f.code for f in verified.findings] == ["fluidsynth-not-started"]
    track.add_note(64, 0, 480, channel=1)
    issues = inspect_render(score, executable=tmp_path / "not-installed.exe")
    assert not issues.ready
    assert {f.code for f in issues.findings} == {"fluidsynth-missing", "soundfont-channels"}
