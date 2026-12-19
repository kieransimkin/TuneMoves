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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fluidsynth", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-dev-shm-usage")
    os.environ["FLUIDSYNTH_EXE"] = str(args.fluidsynth.resolve(strict=True))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from tunemoves.core import Track, new_project
    from tunemoves.desktop.app import main as desktop_main
    from tunemoves.instruments import soundfont_instrument
    from tunemoves.platform.temporary import TemporaryDirectory

    spec = importlib.util.spec_from_file_location("_original_sf2", root / "tests/soundfont_factory.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    application = QApplication([])
    state = {"phase": 0, "checks": [], "busy": False, "code": 1}
    started = time.monotonic()

    with TemporaryDirectory(prefix="tm-desktop-check-", dir=root / ".test-tmp") as directory:
        scratch = Path(directory)
        os.environ["TUNEMOVES_CACHE_DIR"] = str(scratch / "cache")
        bank = fixture.make_soundfont(scratch / "original sine.sf2")
        project = new_project("Desktop production check")
        track = Track(name="Original sine")
        track.add_note(69, 0, 480, velocity=90)
        track.instrument = soundfont_instrument(bank)
        project.tracks.append(track)

        def finish(error=None):
            if error is not None:
                state["error"] = str(error)
            else:
                state["code"] = 0
            print(json.dumps(state, indent=2), flush=True)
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
                    finish()
                    return
                state["phase"] += 1
            except Exception as error:
                finish(error)

        def tick():
            if time.monotonic() - started > 35:
                return finish("Desktop integration exceeded 35 seconds")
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
                window.pool.shutdown(wait=True, cancel_futures=True)
                window.page.setHtml("")
        application.processEvents()
    return state["code"]


if __name__ == "__main__":
    raise SystemExit(main())
