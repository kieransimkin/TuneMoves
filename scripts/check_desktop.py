"""Exercise the packaged Qt bridge and real WAV loading without an audio device.

Run from an installed development checkout with the desktop extra and an explicit
FluidSynth 2.4.4+ executable. The original synthetic fixture is generated locally;
no instrument, model or external service is downloaded or contacted.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import time
from array import array
from threading import Event
from unittest.mock import patch
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fluidsynth", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--temp-root", type=Path, help="Writable scratch root for the qualification")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-dev-shm-usage")
    os.environ["FLUIDSYNTH_EXE"] = str(args.fluidsynth.resolve(strict=True))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog
    import mido
    from tunemoves.core import Track, new_project
    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.instruments import soundfont_instrument
    from tunemoves.platform.temporary import TemporaryDirectory
    from tunemoves.platform.process import ProcessCancelled
    from tunemoves.render import project as render_module

    spec = importlib.util.spec_from_file_location("_original_sf2", root / "tests/soundfont_factory.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    application = QApplication([])
    state = {"phase": 0, "checks": [], "busy": False, "code": 1}
    started = time.monotonic()

    default_scratch = (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "TuneMoves" / "desktop-check"
                       if os.name == "nt" else root / ".test-tmp")
    scratch_root = args.temp_root or default_scratch
    with TemporaryDirectory(prefix="tm-desktop-check-", dir=scratch_root) as directory:
        scratch = Path(directory)
        os.environ["TUNEMOVES_CACHE_DIR"] = str(scratch / "cache")
        bank = fixture.make_soundfont(scratch / "original sine.sf2")
        os.environ["TUNEMOVES_RECOVERY_DIR"] = str(scratch / "recovery")
        midi_path = scratch / "original two minute score.mid"
        saved_path = scratch / "saved soundfont session.tunemoves.json"
        cancelled_path = scratch / "cancelled output.wav"
        midi = mido.MidiFile(ticks_per_beat=480)
        part = mido.MidiTrack([mido.MetaMessage("track_name", name="Two minute test"),
                               mido.MetaMessage("set_tempo", tempo=500_000)])
        for pitch in range(240):
            part.append(mido.Message("note_on", note=60 + pitch % 12, velocity=90))
            part.append(mido.Message("note_off", note=60 + pitch % 12, time=480))
        midi.tracks.append(part)
        midi.save(midi_path)
        original_midi = midi_path.read_bytes()
        original_bank = bank.read_bytes()
        native_started = Event()
        native_cancelled = Event()
        real_run = render_module.run_process

        def observe_native(command, *, cancelled=None, **kwargs):
            if "-F" not in command:
                return real_run(command, cancelled=cancelled, **kwargs)
            checks = 0

            def observe_cancel():
                nonlocal checks
                checks += 1
                if checks == 2:
                    # The first check precedes Popen, the second is inside its live loop.
                    native_started.set()
                return cancelled()

            try:
                return real_run(command, cancelled=observe_cancel, **kwargs)
            except ProcessCancelled:
                native_cancelled.set()
                raise

        def trigger(window, label):
            actions = [action for menu in window.menuBar().actions() if menu.menu()
                       for action in menu.menu().actions()
                       if action.text().replace("&", "").rstrip(".…") == label.rstrip(".…")]
            assert len(actions) == 1 and actions[0].isEnabled(), label
            actions[0].trigger()

        def choose_item(_window, title, _label, options, *_args):
            if title == "Track":
                return next(option for option in options if "Two minute test" in option), True
            if title == "Instrument preset":
                return next(option for option in options if option.endswith("Sine Right")), True
            raise AssertionError(title)
        project = new_project("Desktop production check")
        track = Track(name="Original sine")
        track.add_note(69, 0, 480, velocity=90)
        track.instrument = soundfont_instrument(bank)
        project.tracks.append(track)

        def finish(error=None):
            if error is not None:
                state["error"] = f"Phase {state['phase']}: {error!r}"
            else:
                state["code"] = 0
            print(json.dumps({key: value for key, value in state.items() if key != "cancel_probe"}, indent=2), flush=True)
            timer.stop()
            application.exit(state["code"])

        def send_command(window, command):
            current = window.controller.project
            envelope = {"request_id": f"desktop-check-{state['phase']}", "project_id": current.id,
                        "session_id": window.controller.generation,
                        "expected_revision": current.revision, "command": command}
            window.page.runJavaScript("window.tunemovesNative.command(" + json.dumps(json.dumps(envelope)) + ");")

        def callback(window, ready):
            state["busy"] = False
            if not ready:
                return
            try:
                if state["phase"] == 0:
                    state["checks"].append("Packaged Qt WebChannel ready")
                    window.controller.replace(project)
                    window.send_project()
                    send_command(window, {"type": "rename_track", "track_id": track.id, "name": "Bridge verified"})
                elif state["phase"] == 1:
                    assert window.controller.project.tracks[0].name == "Bridge verified"
                    state["checks"].append("JavaScript command updated Python and visible React state")
                    send_command(window, {"type": "undo"})
                elif state["phase"] == 2:
                    assert window.controller.project.tracks[0].name == "Original sine"
                    state["checks"].append("Undo crossed native bridge and refreshed shared timeline")
                    window.start_render(scratch / "desktop rendered audio.wav", overwrite=False)
                elif state["phase"] == 3:
                    assert window.last_render is not None
                    assert window.last_render.frames == 120_000
                    assert window.last_render.channels == 2
                    state["checks"].append("Real background FluidSynth render decoded by packaged audio element")
                    if args.screenshot:
                        args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                        assert window.grab().save(str(args.screenshot))
                    send_command(window, {"type": "set_tempo", "tick": 0, "bpm": 100})
                elif state["phase"] == 4:
                    assert window.last_render is None
                    assert not window.interceptor.audio_paths
                    state["checks"].append("Later edit invalidated stale rendered audio and its file allowance")
                    assert window.write_project(scratch / "short session.tunemoves.json")
                    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(midi_path), "")):
                        trigger(window, "Import MIDI…")
                    assert any(t.name == "Two minute test" for t in window.controller.project.tracks)
                elif state["phase"] == 5:
                    with (
                        patch.object(QFileDialog, "getOpenFileName", return_value=(str(bank), "")),
                        patch.object(QInputDialog, "getItem", side_effect=choose_item),
                        patch.object(QInputDialog, "getInt", return_value=(1, True)),
                    ):
                        trigger(window, "Assign SoundFont…")
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved_path), "")):
                        trigger(window, "Save project")
                    expected = window.controller.project.to_dict()
                    assert saved_path.is_file() and not window.controller.dirty
                    old_generation = window.controller.generation
                    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(saved_path), "")):
                        trigger(window, "Open project…")
                    assert window.controller.generation != old_generation
                    assert window.controller.project.to_dict() == expected
                    state["checks"].append("Imported MIDI, selected second SF2 preset, saved and reopened session")
                    trigger(window, "Render for playback")
                elif state["phase"] == 6:
                    result = window.last_render
                    assert result is not None and result.frames == 122 * 48_000
                    with wave.open(str(result.path), "rb") as stream:
                        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (2, 2, 48_000)
                        signal = array("h", stream.readframes(12_000))
                    assert max(map(abs, signal[1::2])) > 2 * max(map(abs, signal[0::2]))
                    assert midi_path.read_bytes() == original_midi and bank.read_bytes() == original_bank
                    assert result.receipt_path.is_file()
                    state["checks"].append("Two-minute desktop preview produced full stereo PCM and right-panned preset")
                    os.environ["TUNEMOVES_CACHE_DIR"] = str(scratch / "cold cancellation cache")
                    patcher = patch.object(render_module, "run_process", side_effect=observe_native)
                    state["cancel_probe"] = patcher
                    patcher.start()
                    window.start_render(cancelled_path, overwrite=False)
                elif state["phase"] == 7:
                    assert window.job is not None
                    trigger(window, "Cancel audio job")
                elif state["phase"] == 8:
                    assert native_cancelled.is_set(), "Native process did not observe the cancellation"
                    assert not list(scratch.glob("cancelled output*"))
                    assert window.last_render is not None and window.render_action.isEnabled()
                    state["checks"].append("Cancelled a live FluidSynth render without publishing WAV or receipt")
                    finish()
                    return
                state["phase"] += 1
            except Exception as error:
                finish(error)

        def tick():
            if time.monotonic() - started > 90:
                return finish("Desktop integration exceeded 90 seconds")
            if state["busy"]:
                return
            windows = [window for window in application.topLevelWidgets() if hasattr(window, "controller")]
            if not windows or not windows[0].loaded:
                return
            window = windows[0]
            probes = [
                "Boolean(window.tunemovesNative && document.querySelector('.timeline-card'))",
                "document.body.innerText.includes('Bridge verified')",
                "document.body.innerText.includes('Original sine') && !document.body.innerText.includes('Bridge verified')",
                "Boolean(document.querySelector('audio')?.currentSrc.startsWith('file:') && document.querySelector('audio').readyState >= 1)",
                "!document.querySelector('audio')?.getAttribute('src')",
            ]
            probes += [
                "document.body.innerText.includes('Two minute test')",
                "Boolean(document.querySelector('audio')?.currentSrc.startsWith('file:') && document.querySelector('audio').readyState >= 1)",
            ]
            if state["phase"] >= 7:
                ready = native_started.is_set() if state["phase"] == 7 else window.job is None
                if state["phase"] == 7 and window.job is None:
                    finish("Cold native render finished before cancellation could be requested")
                    return
                callback(window, ready)
                return
            state["busy"] = True
            window.page.runJavaScript(probes[state["phase"]], lambda value: callback(window, value))

        timer = QTimer()
        timer.setInterval(150)
        timer.timeout.connect(tick)
        timer.start()
        desktop_main([])
        for window in application.topLevelWidgets():
            if hasattr(window, "cancelled"):
                window.cancelled.set()
                window.recovery_timer.stop()
                window.pool.shutdown(wait=True, cancel_futures=True)
                window.recovery_pool.shutdown(wait=True, cancel_futures=True)
                window.page.setHtml("")
        if "cancel_probe" in state:
            state["cancel_probe"].stop()
        application.processEvents()
    return state["code"]


if __name__ == "__main__":
    raise SystemExit(main())
