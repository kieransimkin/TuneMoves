"""Native file actions, guarded composition and background instrument rendering."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tunemoves-desktop")
    parser.add_argument("project", nargs="?", type=Path)
    args = parser.parse_args(argv)
    try:
        from PySide6.QtCore import QFile, QIODevice, QObject, Qt, QTimer, QUrl, Slot
        from PySide6.QtGui import QAction, QCloseEvent
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import (
            QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        print("The desktop extra is not installed. Run: uv sync --locked --extra desktop "
              "(or: python -m pip install '.[desktop]' in this checkout).", file=sys.stderr)
        return 2

    from tunemoves.core import create_demo_project, new_project
    from tunemoves.desktop.controller import ProjectController
    from tunemoves.core.recovery import default_store
    from tunemoves.midi import export_midi, import_midi
    from tunemoves.platform.paths import cache_directory

    web_root = Path(__file__).resolve().parents[1] / "web"
    page_path = web_root / "index.html"
    if not page_path.is_file():
        print("Desktop assets are missing. Run python scripts/build_ui.py with Node 24+.", file=sys.stderr)
        return 2

    class LocalOnly(QWebEngineUrlRequestInterceptor):
        def __init__(self, parent):
            super().__init__(parent)
            self.audio_paths = frozenset()

        def interceptRequest(self, info):  # noqa: N802
            url = info.requestUrl()
            if url.scheme() not in {"file", "qrc", "data", "blob", "about"}:
                info.block(True)
            elif url.scheme() == "file":
                candidate = Path(url.toLocalFile()).resolve()
                if (candidate != web_root and web_root not in candidate.parents
                        and candidate not in self.audio_paths):
                    info.block(True)

    class Bridge(QObject):
        @Slot(str)
        def command(self, raw):
            self.parent().receive_command(raw)

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.controller = ProjectController(create_demo_project())
            self.loaded = False
            self.last_render = None
            self.job = None
            self.job_identity = None
            self.job_audition = True
            self.job_kind = None
            self.place_tick = None
            self.generation_profiles = {}
            self.last_take = None
            self.take_parent = None
            self.cancelled = threading.Event()
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-render")
            self.recovery_store = default_store()
            self.recovery_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-recovery")
            self.recovery_job = None
            self.recovery_cleanups = []
            self.recovery_sent = None
            self.recovery_retry = 0.0
            self.discard_generation = None
            self.recovery_timer = QTimer(self)
            self.recovery_timer.setInterval(750)
            self.recovery_timer.timeout.connect(self.poll_recovery)
            self.recovery_timer.start()
            self.resize(1280, 900)
            self.view = QWebEngineView(self)
            self.profile = QWebEngineProfile(self)
            self.interceptor = LocalOnly(self.profile)
            self.profile.setUrlRequestInterceptor(self.interceptor)
            self.profile.downloadRequested.connect(self.download_snapshot)
            self.page = QWebEnginePage(self.profile, self.view)
            self.view.setPage(self.page)
            self.channel = QWebChannel(self.page)
            self.bridge = Bridge(self)
            self.channel.registerObject("tunemoves", self.bridge)
            self.page.setWebChannel(self.channel)
            self.install_bridge_script()
            settings = self.view.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            self.setCentralWidget(self.view)
            self.setup_menus()
            self.timer = QTimer(self)
            self.timer.setInterval(100)
            self.timer.timeout.connect(self.poll_render)
            self.view.loadFinished.connect(self.on_loaded)
            self.view.load(QUrl.fromLocalFile(str(page_path)))
            if args.project:
                self.read_project(args.project)

        def install_bridge_script(self):
            source = QFile(":/qtwebchannel/qwebchannel.js")
            if not source.open(QIODevice.OpenModeFlag.ReadOnly):
                raise RuntimeError("Qt's local WebChannel resource is unavailable.")
            code = bytes(source.readAll()).decode("utf-8")
            source.close()
            script = QWebEngineScript()
            script.setName("TuneMoves native command channel")
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            script.setRunsOnSubFrames(False)
            script.setSourceCode(code + "\nnew QWebChannel(qt.webChannelTransport, function(channel) {"
                                 "window.tunemovesNative = channel.objects.tunemoves;"
                                 "window.dispatchEvent(new Event('tunemoves-native-ready'));});")
            self.page.scripts().insert(script)

        def menu_action(self, menu, title, shortcut, callback):
            action = QAction(title, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(lambda checked=False: callback())
            menu.addAction(action)
            return action

        def setup_menus(self):
            menu = self.menuBar().addMenu("&File")
            for title, shortcut, callback in [
                ("&New project…", "Ctrl+N", self.new),
                ("&Open project…", "Ctrl+O", self.open),
                ("&Save project", "Ctrl+S", self.save),
                ("Save project &as…", "Ctrl+Shift+S", self.save_as),
                ("&Import MIDI…", "Ctrl+I", self.import_file),
                ("Import generated &take…", "", self.import_take),
                ("&Export MIDI…", "Ctrl+E", self.export_file),
            ]:
                self.menu_action(menu, title, shortcut, callback)
            self.import_audio_action = self.menu_action(menu, "Import audio &WAV...", "", self.import_audio)
            menu.addSeparator()
            self.menu_action(menu, "&Recover unsaved project...", "", self.recover_project)
            self.pack_action = self.menu_action(menu, "Pack project &bundle...", "", self.pack_project)
            self.restore_action = self.menu_action(menu, "&Restore project bundle...", "", self.restore_project)
            self.cancel_bundle_action = self.menu_action(menu, "Cancel bundle job", "", self.cancel_render)
            self.cancel_bundle_action.setEnabled(False)
            menu.addSeparator()
            self.menu_action(menu, "&Quit", "", self.close)
            edit = self.menuBar().addMenu("&Edit")
            self.undo_action = self.menu_action(edit, "&Undo", "Ctrl+Z", lambda: self.edit({"type": "undo"}))
            self.redo_action = self.menu_action(edit, "&Redo", "Ctrl+Shift+Z", lambda: self.edit({"type": "redo"}))
            self.menu_action(edit, "Arrangement &sections...", "", self.edit_sections)
            self.menu_action(edit, "&Duplicate track...", "", self.duplicate_track)
            self.menu_action(edit, "&Move track...", "", self.move_track)
            self.meter_action = self.menu_action(edit, "Time &signatures...", "", self.edit_meter)
            self.menu_action(edit, "Clip splits and &crossfades...", "", self.edit_clips)
            instruments = self.menuBar().addMenu("&Instruments")
            self.menu_action(instruments, "Assign &SoundFont…", "", self.assign_instrument)
            self.menu_action(instruments, "&VST3 instruments…", "", self.open_vst3)
            self.menu_action(instruments, "Track &level…", "", self.track_level)
            render = self.menuBar().addMenu("&Audio")
            self.render_check_action = self.menu_action(render, "Check render readiness...", "", self.check_render)
            self.loudness_action = self.menu_action(render, "Check WAV &loudness...", "", self.check_loudness)
            self.render_action = self.menu_action(render, "Render for &playback", "Ctrl+R", self.render_preview)
            self.export_action = self.menu_action(render, "Render and &export WAV…", "", self.export_audio)
            self.hires_action = self.menu_action(render, "Export high-resolution WAV...", "", self.export_hires)
            self.section_export_action = self.menu_action(render, "Export &section WAV...", "", self.export_section)
            self.stems_action = self.menu_action(render, "Export mix s&tems...", "", self.export_stems)
            self.verify_stems_action = self.menu_action(render, "Verify mix stem folder...", "", self.verify_stems)
            self.pack_stems_action = self.menu_action(render, "Pack mix stem ZIP...", "", self.pack_stems)
            self.verify_stem_zip_action = self.menu_action(render, "Verify mix stem ZIP...", "", self.verify_stem_zip)
            self.restore_stem_zip_action = self.menu_action(render, "Restore mix stem ZIP...", "", self.restore_stem_zip)
            self.stem_project_action = self.menu_action(render, "Create editable stem project...", "", self.stem_project)
            self.cancel_action = self.menu_action(render, "&Cancel audio job", "", self.cancel_render)
            self.cancel_action.setEnabled(False)
            render.addSeparator()
            self.menu_action(render, "&Stereo mixer…", "", self.open_stereo_mixer)
            self.menu_action(render, "Mix &automation…", "", self.open_mix_automation)
            self.menu_action(render, "Track / bus &inserts...", "", self.edit_inserts)
            self.menu_action(render, "Master &inserts...", "", self.edit_master_inserts)
            self.menu_action(render, "Track &sends...", "", self.edit_sends)
            self.menu_action(render, "Track &spatial position…", "", self.edit_spatial)
            self.spatial_preview_action = self.menu_action(
                render, "Render spatial stereo &preview", "", self.render_spatial_preview
            )
            self.spatial_export_action = self.menu_action(
                render, "Export spatial &WAV…", "", self.export_spatial
            )

            self.menu_action(render, "Play to MIDI &device…", "", self.play_midi)
            self.menu_action(render, "Follow MIDI &Clock…", "", self.follow_midi)
            self.menu_action(render, "Record audio &take…", "", self.record_audio)
            self.menu_action(render, "Record &MIDI take…", "", self.record_midi)

            self.menu_action(render, "Build take &comp...", "", self.build_take_comp)
            self.stemlab_runtime = None
            self.last_stemlab = None
            self.last_beat_analysis = None
            self.transcribe_action = self.menu_action(render, "Transcribe audio with StemLab...", "",
                                                       self.transcribe_stemlab)
            self.menu_action(render, "Review &StemLab transcription...", "", self.review_stemlab)
            self.beat_analysis_action = self.menu_action(render, "Analyze beats with StemLab...", "",
                                                         self.analyze_beat_grid)
            self.beat_grid_action = self.menu_action(render, "Review StemLab beat grid...", "",
                                                     self.review_beat_grid)
            self.freeze_action = self.menu_action(render, "Freeze &instrument track...", "", self.freeze_track)
            self.menu_action(render, "&Thaw instrument track...", "", self.thaw_track)

            generation = self.menuBar().addMenu("&Generate")
            self.menu_action(generation, "Review MIDI &note proposal...", "", self.review_note_proposal)
            self.generate_action = self.menu_action(
                generation, "&Generate local audio…", "", self.open_generation
            )
            self.import_last_action = self.menu_action(
                generation, "&Import last generated take…", "", self.import_last_take
            )
            self.import_last_action.setEnabled(False)
            self.menu_action(generation, "Generation &history.", "", self.open_generation_history)
            self.cancel_generation_action = self.menu_action(
                generation, "&Cancel generation", "", self.cancel_render
            )
            self.cancel_generation_action.setEnabled(False)

        def fail(self, error):
            QMessageBox.warning(self, "TuneMoves", str(error))

        def send(self, receiver, value):
            if self.loaded:
                encoded = json.dumps(json.dumps(value, ensure_ascii=True, allow_nan=False), ensure_ascii=True)
                self.page.runJavaScript(f"window.{receiver} && window.{receiver}(JSON.parse({encoded}));")

        def status(self, message, *, ok=True):
            self.statusBar().showMessage(message)
            self.send("tunemovesStatus", {"request_id": "native", "ok": ok, "message": message})

        def on_loaded(self, ok):
            self.loaded = ok
            if ok:
                self.send_project()
            else:
                self.fail("The local workspace could not load. Rebuild with python scripts/build_ui.py.")

        def send_project(self):
            if self.discard_generation is not None and self.discard_generation != self.controller.generation:
                self.clear_recovery(self.discard_generation)
                self.discard_generation = None
            project = self.controller.project
            self.setWindowTitle(f"{project.title} — TuneMoves" + (" *" if self.controller.dirty else ""))
            self.undo_action.setEnabled(self.controller.session.can_undo)
            self.redo_action.setEnabled(self.controller.session.can_redo)
            self.send("tunemovesLoadProject", self.controller.snapshot())

        def receive_command(self, raw):
            before = self.controller.session.revision
            result = self.controller.dispatch(raw, automation_editor=self.open_mix_automation,
                                              automation_draft=self.open_mix_automation,
                                              automation_transform=self.transform_automation)
            if self.controller.session.revision != before:
                self.last_render = None
                self.interceptor.audio_paths = frozenset()
            self.send_project()
            self.send("tunemovesStatus", result["status"])

        def edit(self, command, expected_revision=None):
            try:
                self.controller.apply(command, expected_revision)
                self.last_render = None
                self.interceptor.audio_paths = frozenset()
                self.send_project()
                return True
            except (ValueError, TypeError, RuntimeError) as error:
                self.fail(error)
                return False

        def can_replace(self):
            self.discard_generation = None
            if not self.controller.dirty:
                return True
            result = QMessageBox.question(self, "Unsaved project", "Save the current project before continuing?",
                                          QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                          | QMessageBox.StandardButton.Cancel)
            if result == QMessageBox.StandardButton.Save:
                return self.save()
            if result == QMessageBox.StandardButton.Discard:
                self.discard_generation = self.controller.generation
                return True
            return False

        def poll_recovery(self):
            pending = []
            for cleanup in self.recovery_cleanups:
                if cleanup.done():
                    try:
                        cleanup.result()
                    except (OSError, ValueError, RuntimeError) as error:
                        self.status(f"An old recovery checkpoint could not be retired: {error}", ok=False)
                else:
                    pending.append(cleanup)
            self.recovery_cleanups = pending
            if self.recovery_job is not None:
                if not self.recovery_job.done():
                    return
                try:
                    self.recovery_job.result()
                except (OSError, ValueError, RuntimeError) as error:
                    self.status(f"Unsaved recovery checkpoint failed: {error}", ok=False)
                    self.recovery_sent = None
                    self.recovery_retry = time.monotonic() + 10
                self.recovery_job = None
            if not self.controller.dirty or time.monotonic() < self.recovery_retry:
                return
            key = (self.controller.generation, self.controller.session.revision)
            if key == self.recovery_sent:
                return
            self.recovery_sent = key
            source = self.controller.path or self.controller.recovery_origin
            self.recovery_job = self.recovery_pool.submit(
                self.recovery_store.checkpoint, key[0], self.controller.project, source,
            )

        def clear_recovery(self, generation):
            # Serialized behind any running checkpoint so a save/discard cannot
            # race with and resurrect an older autosave.
            self.recovery_cleanups.append(self.recovery_pool.submit(self.recovery_store.discard, generation))

        def recover_project(self):
            from tunemoves.desktop.recovery import RecoveryDialog

            try:
                dialog = RecoveryDialog(self, self.recovery_store, self.controller.generation)
                if not dialog.exec() or dialog.result_record is None:
                    return
                selected = dialog.result_record
                current, project = self.recovery_store.load(selected.session_id)
                if selected.sha256 != current.sha256:
                    raise ValueError("This checkpoint changed. Reopen the recovery list.")
                if not self.can_replace():
                    return
                self.controller.restore_recovery(project, current.original)
                self.last_render = None
                self.interceptor.audio_paths = frozenset()
                self.send_project()
                self.status("Recovered an unsaved copy. Use Save As to keep it; the original was not changed.")
            except (OSError, ValueError, RuntimeError) as error:
                self.fail(error)

        def new(self):
            if self.can_replace():
                title, accepted = QInputDialog.getText(self, "New project", "Project title:")
                if accepted:
                    self.controller.replace(new_project(title.strip() or "Untitled"), dirty=True)
                    self.last_render = None
                    self.interceptor.audio_paths = frozenset()
                    self.send_project()

        def read_project(self, path):
            try:
                self.controller.open(Path(path))
                self.last_render = None
                self.interceptor.audio_paths = frozenset()
                self.send_project()
            except (OSError, ValueError, TypeError) as error:
                self.fail(error)

        def open(self):
            if self.can_replace():
                name, _ = QFileDialog.getOpenFileName(self, "Open project", "", "TuneMoves projects (*.tunemoves.json *.json)")
                if name:
                    self.read_project(name)

        def save_as(self):
            name, _ = QFileDialog.getSaveFileName(self, "Save project", "project.tunemoves.json", "TuneMoves project (*.tunemoves.json)")
            return self.write_project(Path(name)) if name else False

        def write_project(self, path):
            try:
                self.controller.save(path)
                self.clear_recovery(self.controller.generation)
                self.discard_generation = None
                self.send_project()
                return True
            except (OSError, ValueError, TypeError) as error:
                self.fail(error)
                return False

        def save(self):
            return self.write_project(self.controller.path) if self.controller.path else self.save_as()

        def pack_project(self):
            from tunemoves.core.bundle import pack_bundle

            if self.job is not None:
                return
            name, _ = QFileDialog.getSaveFileName(self, "Pack a new project bundle", "TuneMoves-project.zip",
                                                   "TuneMoves bundle ZIP (*.zip)")
            if not name:
                return
            option = QMessageBox.question(
                self, "Include SoundFonts?",
                "The bundle will include referenced audio and frozen prints. "
                "Include the assigned SoundFont files too? Only include banks you can copy.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.No,
            )
            if option == QMessageBox.StandardButton.Cancel:
                return
            target = Path(name)
            if target.suffix.lower() != ".zip":
                target = target.with_name(target.name + ".zip")
            self.start_bundle("bundle-pack", pack_bundle, self.controller.project, target,
                              include_soundfonts=option == QMessageBox.StandardButton.Yes)

        def restore_project(self):
            from tunemoves.core.bundle import restore_bundle

            if self.job is not None:
                return
            name, _ = QFileDialog.getOpenFileName(self, "Choose a TuneMoves project bundle", "",
                                                   "TuneMoves bundle ZIP (*.zip)")
            if not name:
                return
            source = Path(name)
            parent = QFileDialog.getExistingDirectory(self, "Choose the parent for a new restored project",
                                                       str(source.parent))
            if not parent:
                return
            folder, accepted = QInputDialog.getText(self, "Restore project bundle", "New folder name:",
                                                      text=source.stem + "-restored")
            if not accepted:
                return
            folder = folder.strip()
            if not folder or Path(folder).name != folder or folder in {".", ".."} or ":" in folder:
                self.fail("Enter a single new folder name.")
                return
            self.start_bundle("bundle-restore", restore_bundle, source, Path(parent) / folder)

        def start_bundle(self, kind, function, *args, **kwargs):
            self.cancelled.clear()
            self.job_kind = kind
            self.job_identity = self.active_identity()
            self.job = self.pool.submit(function, *args, cancelled=self.cancelled.is_set, **kwargs)
            self.update_job_actions()
            self.status("Verifying and copying project bundle media.")
            self.timer.start()

        def import_file(self):
            if not self.can_replace():
                return
            name, _ = QFileDialog.getOpenFileName(self, "Import MIDI", "", "MIDI files (*.mid *.midi)")
            if name:
                try:
                    self.controller.replace(import_midi(name), dirty=True)
                    self.last_render = None
                    self.interceptor.audio_paths = frozenset()
                    self.send_project()
                except (OSError, ValueError, TypeError, EOFError) as error:
                    self.fail(error)

        def import_audio(self):
            from tunemoves.core.arrangement import import_audio_track

            if self.job is not None:
                return
            identity = self.active_identity()
            source, _ = QFileDialog.getOpenFileName(
                self, "Import audio WAV", "", "Mono/stereo WAV (*.wav)")
            if not source or self.job is not None or identity != self.active_identity():
                return
            self.cancelled.clear()
            self.job_kind = "import-audio"
            self.job_identity = identity
            self.job = self.pool.submit(import_audio_track, source, cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Validating the WAV and its content in the background.")
            self.timer.start()

        def import_take(self):

            receipt, _ = QFileDialog.getOpenFileName(
                self, "Import generated take", "", "Generated take receipt (take.json)"
            )
            if receipt:
                self.place_receipt(receipt)

        def open_generation_history(self):
            from tunemoves.desktop.generation_history import GenerationHistoryDialog

            dialog = GenerationHistoryDialog(self)
            if dialog.exec() and dialog.receipt is not None:
                self.place_receipt(dialog.receipt)

        def import_last_take(self):
            if self.last_take is not None:
                self.place_receipt(self.last_take)

        def place_receipt(self, receipt):
            from tunemoves.core.takes import inspect_take

            generation, revision = self.controller.generation, self.controller.session.revision
            try:
                take = inspect_take(receipt)
                duration = take.asset.frames / take.asset.sample_rate
                label = (f"{take.label}: {duration:.2f} s · {take.origin['model']}\n"
                         "Place on a new track at MIDI tick (first beat = 0):")
                tick, accepted = QInputDialog.getText(self, "Place generated take", label, text="0")
                if not accepted:
                    return
                if generation != self.controller.generation:
                    raise ValueError("The project changed while selecting the take. Import it again.")
                self.edit(take.import_command(int(tick)), revision)
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                self.fail(error)

        def export_file(self):
            name, _ = QFileDialog.getSaveFileName(self, "Export MIDI", "project.mid", "Standard MIDI file (*.mid)")
            if name:
                choices = ["Unicode (UTF-8)", "Legacy compatibility (Latin-1)"]
                default = 1 if self.controller.project.metadata.get("midi_text_encoding") == "latin1" else 0
                choice, accepted = QInputDialog.getItem(self, "MIDI text", "Track names and lyric text:", choices, default, False)
                if not accepted:
                    return
                try:
                    export_midi(self.controller.project, name, overwrite=True,
                                text_encoding="utf-8" if choice == choices[0] else "latin1")
                except (OSError, ValueError, TypeError) as error:
                    self.fail(error)

        def choose_track(self, tracks=None):
            from tunemoves.core.freeze import FROZEN

            if tracks is None:
                tracks = self.controller.project.tracks
            if not tracks:
                self.fail("Add a track in the workspace first.")
                return None
            names = [f"{index + 1}. {track.name or 'Untitled track'}"
                     + (" [frozen]" if FROZEN in track.metadata else "") for index, track in enumerate(tracks)]
            selected, accepted = QInputDialog.getItem(self, "Track", "Choose a track:", names, 0, False)
            return tracks[names.index(selected)] if accepted else None

        def open_vst3(self):
            from tunemoves.desktop.vst3_editor import VST3Dialog

            project = self.controller.project
            generation = self.controller.generation
            dialog = VST3Dialog(self, project)
            if dialog.exec() and dialog.assignment is not None:
                if generation != self.controller.generation:
                    self.fail("The project changed. Reopen VST3 instruments before applying the edit.")
                    return
                self.edit(dialog.assignment, project.revision)

        def assign_instrument(self):
            from tunemoves.instruments import inspect_soundfont, soundfont_instrument
            track = self.choose_track()
            if track is None:
                return
            name, _ = QFileDialog.getOpenFileName(self, "Choose a SoundFont", "", "SoundFont banks (*.sf2)")
            if not name:
                return
            try:
                presets = inspect_soundfont(Path(name))
                labels = [f"Bank {preset.bank} / program {preset.program + 1}: {preset.name}" for preset in presets]
                selected, accepted = QInputDialog.getItem(self, "Instrument preset", "Choose the saved preset:", labels, 0, False)
                if not accepted:
                    return
                preset = presets[labels.index(selected)]
                channel, accepted = QInputDialog.getInt(self, "MIDI channel", "Render channel (1–16; 10 is percussion):", 1, 1, 16)
                if accepted:
                    instrument = soundfont_instrument(Path(name), bank=preset.bank, program=preset.program, channel=channel - 1)
                    self.edit({"type": "assign_instrument", "track_id": track.id, "instrument": instrument})
            except (OSError, ValueError, RuntimeError) as error:
                self.fail(error)

        def track_level(self):
            track = self.choose_track()
            if track is None:
                return
            previous = track.metadata.get("mixer", {}).get("gain_db", 0.0)
            gain, accepted = QInputDialog.getDouble(self, "Track level", "Level in dB:", previous, -96, 12, 1)
            if accepted:
                self.edit({"type": "set_mixer", "track_id": track.id, "gain_db": gain})

        def edit_spatial(self):
            from tunemoves.core.spatial import SpatialSettings
            from tunemoves.desktop.spatial_editor import SpatialEditor

            track = self.choose_track()
            if track is None:
                return
            revision, generation = self.controller.session.revision, self.controller.generation
            initial = SpatialSettings.from_track(track)
            project = self.controller.project
            dialog = SpatialEditor(track.name, initial, project.ticks_per_beat, self,
                                   tempo_map=project.tempo_map, sample_rate=project.sample_rate)
            if dialog.exec() and dialog.settings() != initial:
                if generation != self.controller.generation:
                    self.fail("The project has been reopened. Open the spatial editor again.")
                    return
                self.edit({"type": "set_spatial", "track_id": track.id,
                           "spatial": dialog.settings().to_dict()}, revision)

        def open_stereo_mixer(self):
            from tunemoves.desktop.mixer import StereoMixerDialog

            generation = self.controller.generation

            def apply(command, revision):
                if generation != self.controller.generation:
                    raise ValueError("The project changed. Close and reopen the mixer.")
                return self.edit(command, revision)

            StereoMixerDialog(self, lambda: self.controller.project, apply).exec()

        def transform_automation(self, curve_id, tick, destination_tick):
            transform = ("remove", None) if destination_tick is None else ("move", destination_tick)
            self.open_mix_automation(curve_id, tick, transform=transform)

        def open_mix_automation(self, curve_id=None, tick=None, draft_value=None, *, transform=None):
            from tunemoves.desktop.mix_automation import MixAutomationDialog

            if getattr(self, "_automation_editor_open", False):
                raise ValueError("The mix automation editor is already open.")
            generation = self.controller.generation

            def apply(command, revision):
                if generation != self.controller.generation:
                    raise ValueError("The project changed. Close and reopen the automation editor.")
                if revision != self.controller.session.revision:
                    raise ValueError("The score changed. Discard the draft to reload the current curve.")
                return self.edit(command, revision)

            self._automation_editor_open = True
            try:
                if curve_id is None:
                    MixAutomationDialog(self, lambda: self.controller.project, apply).exec()
                else:
                    MixAutomationDialog(self, lambda: self.controller.project, apply,
                                        curve_id=curve_id, tick=tick, draft_value=draft_value,
                                        transform=transform).exec()
            finally:
                self._automation_editor_open = False

        def edit_sends(self):
            from tunemoves.core.mix_routing import StereoStrip, mix_buses
            from tunemoves.desktop.sends import SendsDialog

            project, identity = self.controller.project, self.active_identity()
            buses = mix_buses(project)
            if not buses:
                self.status("Create a return bus in Audio > Stereo mixer first.")
                return
            track = self.choose_track()
            if track is None:
                return
            strip = StereoStrip.from_track(track)
            if not any(bus_id != strip.bus_id for bus_id in buses):
                self.status("Create a second bus: a send must differ from the track's main output bus.")
                return
            dialog = SendsDialog(self, track, strip, buses)
            if dialog.exec() and dialog.result_items is not None:
                if identity != self.active_identity():
                    self.status("The score changed. Reopen the send editor before applying.", ok=False)
                    return
                if dialog.result_items != [item.to_dict() for item in strip.sends]:
                    command = {"type": "set_track_strip", "track_id": track.id,
                               "strip": {**strip.to_dict(), "sends": dialog.result_items}}
                    if self.edit(command, project.revision):
                        self.status("Auxiliary sends updated. Render for playback to hear them.")

        def edit_master_inserts(self):
            from tunemoves.core.inserts import master_inserts
            from tunemoves.desktop.inserts import InsertDialog

            identity = self.active_identity()
            items = master_inserts(self.controller.project)
            dialog = InsertDialog(self, "Stereo master", items)
            dialog.message.setText("Master trim feeds this rack. The final WAV is encoded after the last insert.")
            if not dialog.exec() or dialog.result_items is None:
                return
            if identity != self.active_identity():
                self.status("The score changed. Reopen the master rack before applying.", ok=False)
            elif dialog.result_items != [item.to_dict() for item in items]:
                if self.edit({"type": "set_master_inserts", "inserts": dialog.result_items}, identity[1]):
                    self.status("Master rack updated. Render for playback to hear it.")

        def edit_inserts(self):
            from tunemoves.core.mix_routing import StereoStrip, mix_buses
            from tunemoves.desktop.inserts import InsertDialog

            project, identity = self.controller.project, self.active_identity()
            targets = [("track", track.id, track.name, StereoStrip.from_track(track))
                       for track in project.tracks]
            targets += [("bus", bus.id, bus.name, bus) for bus in mix_buses(project).values()]
            if not targets:
                self.status("Add a track or stereo bus before adding inserts.")
                return
            labels = [f"{i + 1}. {kind.title()}: {name}" for i, (kind, _, name, _) in enumerate(targets)]
            label, accepted = QInputDialog.getItem(self, "Mixer rack", "Choose a track or bus:",
                                                    labels, 0, False)
            if not accepted:
                return
            kind, target, name, settings = targets[labels.index(label)]
            dialog = InsertDialog(self, name, settings.inserts)
            if dialog.exec() and dialog.result_items is not None:
                if identity != self.active_identity():
                    self.status("The score changed. Reopen the rack before applying.", ok=False)
                    return
                if dialog.result_items == [item.to_dict() for item in settings.inserts]:
                    return
                command = ({"type": "set_track_strip", "track_id": target,
                            "strip": {**settings.to_dict(), "inserts": dialog.result_items}} if kind == "track"
                           else {"type": "set_mix_bus", "bus_id": target,
                                 "changes": {"inserts": dialog.result_items}})
                if self.edit(command, project.revision):
                    self.status("Insert rack updated. Render for playback to hear it.")

        def edit_clips(self):
            from tunemoves.desktop.clip_edits import ClipEditDialog

            generation = self.controller.generation

            def apply(command, revision):
                if generation != self.controller.generation:
                    self.status("The project changed. Reopen Clip splits and crossfades.", ok=False)
                    return False
                return self.edit(command, revision)

            ClipEditDialog(self, lambda: self.controller.project, apply).exec()

        def edit_meter(self):
            from tunemoves.desktop.meter import MeterDialog

            identity = self.active_identity()
            try:
                dialog = MeterDialog(self, self.controller.project)
            except ValueError as error:
                self.fail(error)
                return
            if dialog.exec() and dialog.command is not None:
                if identity != self.active_identity():
                    self.status("The score changed. Reopen Time signatures.", ok=False)
                elif self.edit(dialog.command, expected_revision=identity[1]):
                    self.status("Meter map applied. Note and audio timing are unchanged. Undo is available.")

        def choose_arrangement_track(self, title):
            from PySide6.QtWidgets import QInputDialog

            project = self.controller.project
            choices = {f"{index + 1}. {track.name or 'Untitled track'}": (index, track)
                       for index, track in enumerate(project.tracks)}
            if not choices:
                self.status("There are no tracks in the project.")
                return None
            generation = self.controller.generation
            picked, accepted = QInputDialog.getItem(self, title, "Track:", list(choices), 0, False)
            if accepted:
                return generation, project, *choices[picked]
            return None

        def duplicate_track(self):
            from PySide6.QtWidgets import QInputDialog

            choice = self.choose_arrangement_track("Duplicate track")
            if choice is None:
                return
            generation, project, _, track = choice
            name, accepted = QInputDialog.getText(
                self, "Duplicate track", "Name the new track. It will start muted.",
                text=f"{(track.name or 'Track')[:250]} copy",
            )
            if accepted and self.apply_arrangement_track(
                    generation, project.revision, {"type": "duplicate_track", "track_id": track.id, "name": name}):
                self.status(f"Created muted track: {name or 'Untitled track'}")

        def move_track(self):
            from PySide6.QtWidgets import QInputDialog

            choice = self.choose_arrangement_track("Move track")
            if choice is None:
                return
            generation, project, index, track = choice
            position, accepted = QInputDialog.getInt(self, "Move track", "Final track position:",
                                                     index + 1, 1, len(project.tracks))
            if accepted and position != index + 1 and self.apply_arrangement_track(
                    generation, project.revision, {"type": "move_track", "track_id": track.id, "index": position - 1}):
                self.status(f"Moved {track.name or 'Untitled track'} to position {position}.")

        def apply_arrangement_track(self, generation, revision, command):
            if self.controller.generation != generation or self.controller.session.revision != revision:
                self.status("The score changed. Reopen the track editor.", ok=False)
                return False
            return self.edit(command, revision)

        def edit_sections(self):
            from tunemoves.desktop.sections import SectionDialog

            generation = self.controller.generation

            def apply(command, revision):
                if generation != self.controller.generation:
                    self.status("The score changed. Reopen Arrangement sections.", ok=False)
                    return False
                return self.edit(command, revision)

            SectionDialog(self, lambda: self.controller.project, apply).exec()

        def export_section(self):
            from tunemoves.core.sections import sections

            if self.job is not None:
                return
            items = sections(self.controller.project)
            if not items:
                self.status("Create a section in Edit > Arrangement sections first.")
                return
            identity = self.active_identity()
            choices = [f"{item.name}  [{item.start_tick}, {item.end_tick})" for item in items]
            picked, accepted = QInputDialog.getItem(self, "Export section", "Choose a named section:",
                                                     choices, 0, False)
            if not accepted:
                return
            item = items[choices.index(picked)]
            name, _ = QFileDialog.getSaveFileName(self, "Export section as a new WAV", "section.wav",
                                                   "Stereo PCM WAV (*.wav)")
            if name and identity == self.active_identity():
                path = Path(name)
                if path.suffix.lower() != ".wav":
                    path = path.with_name(path.name + ".wav")
                self.start_render(path, overwrite=False, audition=False, announce=True, section_id=item.id)

        def pack_stems(self):
            from tunemoves.render.stem_archive import pack_stem_archive

            if self.job is not None:
                return
            folder = QFileDialog.getExistingDirectory(self, "Choose an exported TuneMoves mix stem folder")
            if not folder:
                return
            source = Path(folder)
            label = source.with_name(source.name + ".zip")
            name, _ = QFileDialog.getSaveFileName(self, "Save a new verified stem ZIP", str(label), "ZIP (*.zip)")
            if not name:
                return
            destination = Path(name)
            if not destination.suffix:
                destination = destination.with_suffix(".zip")
            self.start_stem_job("pack-stems", "Packing and checking a new stem ZIP.", pack_stem_archive,
                                Path(folder), destination)

        def verify_stem_zip(self):
            from tunemoves.render.stem_archive import verify_stem_archive

            if self.job is not None:
                return
            name, _ = QFileDialog.getOpenFileName(self, "Verify an existing stem ZIP", "", "ZIP (*.zip)")
            if name:
                self.start_stem_job("verify-stem-zip", "Verifying the stem ZIP without extracting it.",
                                    verify_stem_archive, Path(name))

        def restore_stem_zip(self):
            from tunemoves.render.stem_archive import restore_stem_archive

            if self.job is not None:
                return
            name, _ = QFileDialog.getOpenFileName(self, "Restore an existing stem ZIP", "", "ZIP (*.zip)")
            if not name:
                return
            source = Path(name)
            parent = QFileDialog.getExistingDirectory(self, "Choose where to restore the checked folder",
                                                       str(source.parent))
            if not parent:
                return
            folder, ok = QInputDialog.getText(self, "Restore mix stem ZIP", "New folder name:",
                                              text=f"{source.stem}-restored")
            folder = folder.strip()
            if not ok:
                return
            if not folder or folder.endswith(".") or any(c in folder for c in '/\\:*?"<>|'):
                self.fail("Enter a single new folder name.")
                return
            self.start_stem_job("restore-stem-zip", "Checking and restoring the stem ZIP into a new folder.",
                                restore_stem_archive, source, Path(parent) / folder)

        def stem_project(self):
            if self.job is not None:
                return
            folder = QFileDialog.getExistingDirectory(self, "Choose a verified or restored mix stem folder")
            if not folder:
                return
            from tunemoves.render.stem_project import plan_stem_project

            positions = ["Keep the original sample offset", "Place the stems at sample zero"]
            position, ok = QInputDialog.getItem(self, "Create editable stem project", "Audio placement:", positions,
                                                0, False)
            if ok:
                self.start_stem_job("stem-project-plan", "Verifying the handoff for an editable project.",
                                    plan_stem_project, Path(folder), start_at_zero=position == positions[1])

        def review_stem_project(self, plan):
            from tunemoves.render.stem_project import save_stem_project

            report = plan.verification
            review = QMessageBox(self)
            review.setWindowTitle("Review editable stem project")
            review.setTextFormat(Qt.TextFormat.PlainText)
            review.setText(f"Create {len(plan.tracks)} unity-gain audio tracks at sample {plan.start_sample:,}?")
            warning = (" The master delta is also excluded; this is a pre-rack edit, not the reference mix."
                       if report.master_delta else "")
            review.setInformativeText(
                f"{report.sample_rate:,} Hz. The reference WAV is not imported.{warning} "
                "Source WAVs and the open project will not change."
            )
            review.setDetailedText("\n".join(f"{kind}: {name}" for name, kind in plan.tracks))
            review.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
            review.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if review.exec() != QMessageBox.StandardButton.Ok:
                self.status("Editable stem project cancelled; no score was saved.")
                return
            folder = Path(report.directory)
            title = folder.with_name(folder.name + "-editable.tunemoves.json")
            name, _ = QFileDialog.getSaveFileName(self, "Save a new TuneMoves project", str(title),
                                                   "TuneMoves score (*.json)")
            if not name:
                return
            destination = Path(name)
            if not destination.suffix:
                destination = destination.with_suffix(".json")
            self.start_stem_job("stem-project-save", "Rechecking the selected handoff before saving.",
                                save_stem_project, plan, destination)

        def start_stem_job(self, kind, message, function, *args, **kwargs):
            self.cancelled.clear()
            self.job_identity = self.active_identity()
            self.job_kind = kind
            self.job = self.pool.submit(function, *args, cancelled=self.cancelled.is_set, **kwargs)
            self.update_job_actions()
            self.status(message)
            self.timer.start()

        def verify_stems(self):
            from tunemoves.render.stem_verify import verify_mix_stems

            if self.job is not None:
                return
            name = QFileDialog.getExistingDirectory(self, "Choose an exported TuneMoves mix stem folder")
            if not name:
                return
            self.start_stem_job("verify-stems", "Verifying mix stems and reference PCM. No files will be changed.",
                                verify_mix_stems, Path(name))

        def export_stems(self):
            from tunemoves.core.sections import sections
            from tunemoves.integrations.vibeflow import run_render
            from tunemoves.render.stems import export_mix_stems

            if self.job is not None:
                return
            identity = self.active_identity()
            project = self.controller.project
            options = {"Full mix (including tail)": None}
            options.update({f"{i}. {item.name}  [{item.start_tick}, {item.end_tick})": item.id
                            for i, item in enumerate(sections(project), 1)})
            section, accepted = QInputDialog.getItem(
                self, "Export mix stems", "Range for aligned tracks and buses:", list(options), 0, False)
            if not accepted:
                return
            parent = QFileDialog.getExistingDirectory(self, "Choose where to create the mix stems folder")
            if not parent:
                return
            name, accepted = QInputDialog.getText(
                self, "Export mix stems", "New folder name:", text="mix-stems")
            if not accepted or identity != self.active_identity() or self.job is not None:
                return
            name = name.strip()
            if not name or Path(name).name != name or name in {".", ".."} or ":" in name:
                self.fail("Enter a single new folder name.")
                return
            self.cancelled.clear()
            self.job_kind = "mix-stems"
            self.job_identity = identity
            self.job = self.pool.submit(
                run_render, export_mix_stems, project, Path(parent) / name, desktop=True,
                section_id=options[section], sample_rate=project.sample_rate, resampler="bandlimited",
                cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Printing aligned mix stems in the background.")
            self.timer.start()

        def render_spatial_preview(self):
            self.render_preview(spatial_format="spatial-stereo")

        def export_spatial(self):
            formats = {"5.1 surround": "5.1", "7.1 surround": "7.1",
                       "7.1.4 immersive surround": "7.1.4", "First-order Ambisonics": "ambix"}
            label, accepted = QInputDialog.getItem(
                self, "Spatial output", "Offline PCM layout:", list(formats), 0, False
            )
            if not accepted:
                return
            layout = formats[label]
            name, _ = QFileDialog.getSaveFileName(
                self, "Export spatial audio", f"project-{layout}.wav", "Spatial PCM WAV (*.wav)"
            )
            if name:
                self.start_render(Path(name), overwrite=True, spatial_format=layout, audition=False,
                                  announce=True)

        def render_preview(self, spatial_format=None):
            try:
                project = self.controller.project
                folder = cache_directory() / "previews"
                folder.mkdir(parents=True, exist_ok=True)
                self.start_render(
                    folder / f"{project.id}-{project.revision}-{uuid4().hex}.wav",
                    overwrite=False, spatial_format=spatial_format,
                )
            except (OSError, ValueError, RuntimeError) as error:
                self.fail(error)

        def export_hires(self):
            from tunemoves.core.sections import sections

            if self.job is not None:
                return
            identity = self.active_identity()
            formats = {"24-bit PCM (DAW or mastering delivery)": "pcm24",
                       "32-bit float (preserve headroom above 0 dBFS)": "float32"}
            label, accepted = QInputDialog.getItem(
                self, "High-resolution WAV", "Stereo output format:", list(formats), 0, False)
            if not accepted:
                return
            ranges = {"Full mix (including tail)": None}
            ranges.update({f"{i}. {item.name} [{item.start_tick}, {item.end_tick})": item.id
                           for i, item in enumerate(sections(self.controller.project), 1)})
            scope, accepted = QInputDialog.getItem(
                self, "High-resolution WAV", "Range:", list(ranges), 0, False)
            if not accepted:
                return
            name, _ = QFileDialog.getSaveFileName(self, "Export high-resolution stereo WAV",
                                                   "master.wav", "Stereo WAV (*.wav)")
            if name and identity == self.active_identity():
                path = Path(name)
                if path.suffix.lower() != ".wav":
                    path = path.with_name(path.name + ".wav")
                self.start_render(path, overwrite=False, audition=False, announce=True,
                                  section_id=ranges[scope], encoding=formats[label], resampler="bandlimited")

        def export_audio(self):
            name, _ = QFileDialog.getSaveFileName(self, "Render and export audio", "project.wav", "Stereo PCM WAV (*.wav)")
            if name:
                self.start_render(Path(name), overwrite=True, announce=True)

        def active_identity(self):
            project = self.controller.project
            return project.id, project.revision, self.controller.generation

        def update_job_actions(self):
            busy = self.job is not None
            for action in (self.render_action, self.export_action, self.spatial_preview_action,
                           self.spatial_export_action, self.generate_action, self.freeze_action,
                           self.transcribe_action, self.section_export_action, self.stems_action,
                           self.verify_stems_action, self.pack_stems_action, self.verify_stem_zip_action,
                           self.restore_stem_zip_action, self.stem_project_action,
                           self.pack_action,
                           self.restore_action, self.render_check_action, self.hires_action, self.import_audio_action,
                           self.beat_grid_action, self.beat_analysis_action, self.loudness_action):
                action.setEnabled(not busy)
            self.cancel_action.setEnabled(busy)
            self.cancel_generation_action.setEnabled(busy and self.job_kind == "generation")
            self.cancel_bundle_action.setEnabled(busy and self.job_kind in {"bundle-pack", "bundle-restore"})

        def play_midi(self):
            from tunemoves.desktop.midi_playback import MidiPlaybackDialog

            MidiPlaybackDialog(self, self.controller.project).exec()

        def follow_midi(self):
            from tunemoves.desktop.midi_follow import MidiFollowDialog

            MidiFollowDialog(self, self.controller.project).exec()

        def record_audio(self):
            from tunemoves.desktop.audio_record import AudioRecordDialog

            project, generation = self.controller.project, self.controller.generation
            path = self.controller.path

            def can_insert():
                return (generation == self.controller.generation
                        and project.revision == self.controller.session.revision)

            dialog = AudioRecordDialog(self, project, base_folder=path.parent if path else None,
                                       can_insert=can_insert, backing=self.last_render)
            if dialog.exec() and dialog.command is not None:
                if not can_insert():
                    self.fail("The score changed. The WAV was saved but not inserted.")
                    return
                self.edit(dialog.command, expected_revision=project.revision)

        def build_take_comp(self):
            from tunemoves.desktop.take_comp import TakeCompDialog

            identity = self.active_identity()
            dialog = TakeCompDialog(self, self.controller.project)
            if dialog.exec() and dialog.command is not None:
                if identity != self.active_identity():
                    self.fail("The score changed. Review take choices again.")
                    return
                if self.edit(dialog.command, expected_revision=identity[1]):
                    self.status("Comp track created. Solo it to audition; original takes are unchanged.")

        def record_midi(self):
            from tunemoves.desktop.midi_record import MidiRecordDialog

            project, generation = self.controller.project, self.controller.generation
            dialog = MidiRecordDialog(
                self, project, can_insert=lambda: self.controller.generation == generation
                and self.controller.session.revision == project.revision,
            )
            if dialog.exec() and dialog.command is not None:
                if self.controller.generation != generation:
                    self.fail("The project changed during recording. The take was not inserted.")
                    return
                self.edit(dialog.command, expected_revision=project.revision)

        def freeze_track(self):
            from tunemoves.core.freeze import eligible
            from tunemoves.render.freeze import print_instrument

            if self.job is not None:
                return
            identity = self.active_identity()
            project = self.controller.project
            track = self.choose_track()
            if track is None:
                return
            try:
                eligible(track)
            except ValueError as error:
                self.fail(error)
                return
            tail, accepted = QInputDialog.getDouble(self, "Freeze instrument track", "Release tail (seconds):",
                                                     2.0, 0.0, 120.0, 2)
            if not accepted:
                return
            path = self.controller.path
            suggested = (path.parent if path else Path.home()) / f"frozen-{track.id[:8]}.wav"
            name, _ = QFileDialog.getSaveFileName(self, "Save a new instrument print", str(suggested),
                                                  "Stereo PCM WAV (*.wav)")
            if not name or identity != self.active_identity():
                return
            destination = Path(name)
            if destination.suffix.lower() != ".wav":
                destination = destination.with_name(destination.name + ".wav")
            self.cancelled.clear()
            self.job_kind = "freeze"
            self.job_identity = identity
            self.job = self.pool.submit(print_instrument, project, track.id, destination,
                                        tail_seconds=tail, cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Printing the instrument before track mixing.")
            self.timer.start()

        def thaw_track(self):
            from tunemoves.core.freeze import FROZEN

            revision = self.controller.project.revision
            tracks = [t for t in self.controller.project.tracks if FROZEN in t.metadata]
            if not tracks:
                self.status("There are no frozen tracks in this score.")
                return
            track = self.choose_track(tracks)
            if track and self.edit({"type": "thaw_track", "track_id": track.id}, revision):
                self.status("Track thawed. The MIDI instrument is active; the print remains on disk.")

        def transcribe_stemlab(self):
            from tunemoves.desktop.stemlab_job import StemlabJobDialog

            if self.job is not None:
                return
            path = self.controller.path
            dialog = StemlabJobDialog(self, folder=path.parent if path else None, runtime=self.stemlab_runtime)
            if dialog.exec() and dialog.job is not None:
                self.stemlab_runtime = dialog.runtime
                self.cancelled.clear()
                self.job_identity = self.active_identity()
                self.job_kind = "stemlab"
                self.job = self.pool.submit(dialog.job.run, cancelled=self.cancelled.is_set)
                self.update_job_actions()
                self.status("StemLab is transcribing audio locally. Use Cancel audio job to stop.")
                self.timer.start()

        def review_stemlab(self):
            recent = str(self.last_stemlab.report.parent) if self.last_stemlab else ""
            name, _ = QFileDialog.getOpenFileName(self, "Open StemLab MIDI report", recent,
                                                   "StemLab report (report.json)")
            if name:
                report = Path(name)
                source = (self.last_stemlab.source if self.last_stemlab
                          and report.resolve() == self.last_stemlab.report else None)
                self.open_stemlab_review(report, source)

        def open_stemlab_review(self, report, source=None):
            from tunemoves.desktop.stemlab_review import StemlabReviewDialog

            project, identity = self.controller.project, self.active_identity()

            def can_insert():
                return identity == self.active_identity()

            try:
                dialog = StemlabReviewDialog(self, project, report, can_insert=can_insert, source=source)
                if dialog.exec() and dialog.command is not None and can_insert():
                    self.edit(dialog.command, expected_revision=project.revision)
            except (OSError, ValueError, RuntimeError) as error:
                self.fail(error)

        def choose_beat_reference(self, project):
            from tunemoves.core.arrangement import track_clips

            clips = [(track, clip) for track in project.tracks
                     for clip in track_clips(track) if clip.sample_anchor is not None]
            if not clips:
                self.fail("Pin the reference clip to absolute samples before reviewing its beat grid.")
                return
            labels = [f"{i + 1}. {track.name} / {clip.label}" for i, (track, clip) in enumerate(clips)]
            choice, ok = QInputDialog.getItem(self, "Reference audio", "Sample-locked clip", labels, 0, False)
            if ok:
                track, clip = clips[labels.index(choice)]
                return track.id, clip.id
            return None

        def analyze_beat_grid(self):
            from tunemoves.desktop.stemlab_job import StemlabJobDialog

            if self.job is not None:
                return
            project = self.controller.project
            identity = self.active_identity()
            reference = self.choose_beat_reference(project)
            if reference is None or identity != self.active_identity():
                return
            path = self.controller.path
            dialog = StemlabJobDialog(self, folder=path.parent if path else None, runtime=self.stemlab_runtime,
                                      beat_reference=(project, *reference))
            if not dialog.exec() or dialog.job is None or identity != self.active_identity() or self.job is not None:
                return
            self.stemlab_runtime = dialog.runtime
            self.cancelled.clear()
            self.job_identity = identity
            self.job_kind = "beat-analysis"
            self.job = self.pool.submit(dialog.job.run, cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("StemLab is analyzing beats locally. Use Cancel audio job to stop.")
            self.timer.start()

        def review_beat_grid(self):
            from tunemoves.integrations.stemlab_beat_grid import read_evidence

            if self.job is not None:
                return
            project = self.controller.project
            identity = self.active_identity()
            reference = self.choose_beat_reference(project)
            if reference is None:
                return
            track_id, clip_id = reference
            recent = str(self.last_beat_analysis.report.parent) if self.last_beat_analysis else ""
            report, _ = QFileDialog.getOpenFileName(self, "Open StemLab rhythm evidence", recent, "JSON files (*.json)")
            if not report or self.job is not None or identity != self.active_identity():
                return
            self.cancelled.clear()

            def check():
                if self.cancelled.is_set():
                    raise RuntimeError("Beat grid review cancelled.")

            def verify():
                return track_id, clip_id, read_evidence(project, track_id, clip_id, report, check=check)

            self.job_identity = identity
            self.job_kind = "beat-grid"
            self.job = self.pool.submit(verify)
            self.update_job_actions()
            self.status("Verifying the StemLab report and reference WAV in the background.")
            self.timer.start()

        def review_note_proposal(self):
            from tunemoves.desktop.note_proposal import NoteProposalDialog

            project, identity = self.controller.project, self.active_identity()

            def same_score():
                return identity == self.active_identity()

            dialog = NoteProposalDialog(self, project, same_score)
            if dialog.exec() and dialog.command is not None and same_score():
                if self.edit(dialog.command, expected_revision=project.revision):
                    self.status("Reviewed MIDI changes applied as one undoable edit.")

        def open_generation(self):
            from tunemoves.desktop.generation_dialog import GenerationDialog

            if self.job is not None:
                return
            path = self.controller.path
            dialog = GenerationDialog(self, previous=self.generation_profiles,
                                      output_parent=self.take_parent or (path.parent if path else None))
            if dialog.exec() and dialog.job is not None:
                self.generation_profiles = dialog.setup_by_family
                self.take_parent = dialog.job.output.parent
                self.start_generation(dialog.job)

        def start_generation(self, request):
            if self.job is not None:
                self.status("An audio job is already running. Cancel it or wait.", ok=False)
                return
            self.cancelled.clear()
            self.job_kind = "generation"
            self.job_identity = self.active_identity()
            self.place_tick = request.start_tick
            self.job = self.pool.submit(request.run, cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Generating a local take in the background.")
            self.timer.start()

        def finish_generation(self, result, identity):
            self.last_take = result.receipt
            self.import_last_action.setEnabled(True)
            if self.cancelled.is_set():
                self.status(f"Take saved but not placed after cancellation: {result.receipt}")
                return
            if self.place_tick is None:
                self.status(f"Take saved: {result.receipt}. Use Generate → Import last generated take.")
                return
            if identity != self.active_identity():
                self.status(f"Project changed. Take saved but not placed: {result.receipt}")
                return
            if self.edit(result.take.import_command(self.place_tick), expected_revision=identity[1]):
                self.status(f"Take placed on a new track. Undo is available. Receipt: {result.receipt}")

        def check_loudness(self):
            from tunemoves.render.loudness import analyze_loudness

            if self.job is not None:
                return
            current = self.last_render
            suggestion = str(current.path) if current is not None and current.channels == 2 else ""
            name, _ = QFileDialog.getOpenFileName(self, "Check WAV loudness", suggestion, "WAV audio (*.wav)")
            if not name:
                return
            source = Path(name)
            expected = current.sha256 if current is not None and source.resolve() == current.path.resolve() else None
            self.cancelled.clear()
            self.job_identity = self.active_identity()
            self.job_kind = "loudness-check"
            self.job = self.pool.submit(analyze_loudness, source, expected_sha256=expected,
                                        cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Measuring the WAV with local FFmpeg. Audio will not be changed.")
            self.timer.start()

        def check_render(self):
            from tunemoves.render.preflight import inspect_render

            if self.job is not None:
                return
            self.cancelled.clear()
            self.job_identity = self.active_identity()
            self.job_kind = "render-check"
            self.job = self.pool.submit(inspect_render, self.controller.project, cancelled=self.cancelled.is_set)
            self.update_job_actions()
            self.status("Checking source media, instrument files and the render clock in the background.")
            self.timer.start()

        def show_render_check(self, result):
            from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout

            dialog = QDialog(self)
            dialog.setWindowTitle("Render readiness")
            dialog.resize(680, 420)
            layout = QVBoxLayout(dialog)
            report = QPlainTextEdit(result.display())
            report.setReadOnly(True)
            layout.addWidget(report)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            dialog.exec()

        def start_render(self, destination, overwrite, *, spatial_format=None, audition=True,
                         announce=False, section_id=None, encoding="pcm16", resampler="linear"):
            if self.job is not None:
                self.status("An audio job is already running. Cancel it or wait for completion.", ok=False)
                return
            from tunemoves.render import render_project
            project = self.controller.project
            self.cancelled.clear()
            self.job_identity = self.active_identity()
            self.job_kind = "render"
            self.job_audition = audition
            if announce:
                from functools import partial

                from tunemoves.integrations.vibeflow import run_render

                render_project = partial(run_render, render_project, desktop=True)
            self.job = self.pool.submit(render_project, project, destination,
                                        sample_rate=project.sample_rate, tail_seconds=2.0,
                                        overwrite=overwrite, cancelled=self.cancelled.is_set,
                                        spatial_format=spatial_format,
                                        **({"encoding": encoding} if encoding != "pcm16" else {}),
                                        **({"resampler": resampler} if resampler != "linear" else {}),
                                        **({"section_id": section_id} if section_id else {}))
            self.update_job_actions()
            self.status("Rendering assigned instruments in the background…")
            self.timer.start()

        def cancel_render(self):
            if self.job is not None:
                self.cancelled.set()
                self.status("Cancelling the current job.")

        def poll_render(self):
            if self.job is None or not self.job.done():
                return
            future, identity, kind = self.job, self.job_identity, self.job_kind
            self.job = None
            self.job_kind = None
            self.timer.stop()
            self.update_job_actions()
            try:
                result = future.result()
            except Exception as error:
                self.status(str(error), ok=False)
                return
            if kind in {"bundle-pack", "bundle-restore"}:
                external = f" {len(result.external)} instrument assignments need relinking." if result.external else ""
                if kind == "bundle-restore":
                    if (not self.cancelled.is_set() and identity == self.active_identity()
                            and not self.controller.dirty):
                        self.read_project(result.project_path)
                    self.status(f"Restored project: {result.project_path}.{external}")
                else:
                    self.status(f"Packed {result.files} media files: {result.path}.{external}")
                return
            if kind == "import-audio":
                if self.cancelled.is_set() or identity != self.active_identity():
                    self.status("Project changed or import was cancelled. The WAV was not added.")
                elif self.edit(result, expected_revision=identity[1]):
                    encoding = result["asset"].get("encoding", "pcm16")
                    format_name = {"pcm16": "16-bit PCM", "pcm24": "24-bit PCM", "float32": "32-bit float"}[encoding]
                    self.status(f"Added a {format_name} WAV on its own track. Source unchanged. Undo is available.")
                return
            if kind in {"beat-grid", "beat-analysis"}:
                from tunemoves.desktop.beat_grid_review import BeatGridDialog

                if kind == "beat-analysis":
                    self.last_beat_analysis = result
                    if result.evidence is None:
                        self.status(f"No usable beat grid in this clip trim. Evidence saved: {result.report}")
                        return
                    if self.cancelled.is_set() or identity != self.active_identity():
                        self.status(f"Beat evidence saved for later review: {result.report}")
                        return
                    self.status(f"StemLab found {len(result.evidence.candidates)} estimated beat grids. "
                                "Review before applying.")
                    track_id, clip_id, evidence = result.track_id, result.clip_id, result.evidence
                else:
                    if self.cancelled.is_set() or identity != self.active_identity():
                        self.status("Beat grid review cancelled or project changed. No tempo edit was made.")
                        return
                    track_id, clip_id, evidence = result
                dialog = BeatGridDialog(self, self.controller.project, track_id, clip_id, evidence)
                if dialog.exec() and dialog.command is not None and identity == self.active_identity():
                    if self.edit(dialog.command, expected_revision=identity[1]):
                        maps = "tempo and meter maps" if "suggest_meter_unit" in dialog.command else "tempo map"
                        self.status(f"Reviewed {maps} applied. Reference audio is unchanged. Undo is available.")
                return
            if kind == "loudness-check":
                if not self.cancelled.is_set():
                    from tunemoves.desktop.loudness import LoudnessDialog
                    self.status("WAV loudness measured. Audio is unchanged.")
                    LoudnessDialog(self, result).exec()
                return
            if kind == "render-check":
                if self.cancelled.is_set() or identity != self.active_identity():
                    self.status("The render check no longer describes the open project. Run it again.")
                    return
                self.status("Render readiness check finished.")
                self.show_render_check(result)
                return
            if kind == "pack-stems":
                self.status(f"Packed and verified {result.verification.stem_count} stems and reference: {result.path}")
                return
            if kind == "stem-project-plan":
                if not self.cancelled.is_set():
                    self.review_stem_project(result)
                return
            if kind == "stem-project-save":
                self.status(f"Saved editable stem project: {result.path}. The open score was not changed.")
                return
            if kind == "restore-stem-zip":
                self.status(f"Restored and verified {result.verification.stem_count} stems and reference: "
                            f"{result.directory}. Nothing was imported into the score.")
                return
            if kind in {"verify-stems", "verify-stem-zip"}:
                if kind == "verify-stem-zip":
                    result = result.verification
                span = f"section {result.section['name']!r}" if result.section else "full mix"
                end = result.start_sample + result.frames
                suffix = (f"Sum matched within 1 PCM16 step (maximum {result.max_pcm_error_lsb})."
                          if result.within_one_lsb
                          else f"Stem sum differs by up to {result.max_pcm_error_lsb} PCM16 steps.")
                delta = " Includes master rack delta." if result.master_delta else ""
                self.status(f"Verified file integrity: {result.stem_count} stems, {span}, "
                            f"{result.sample_rate:,} Hz, samples [{result.start_sample:,}, {end:,}).{delta} {suffix}",
                            ok=result.within_one_lsb)
                return
            if kind == "mix-stems":
                warning = f" Reference clipped {result.clipped_samples:,} samples." if result.clipped_samples else ""
                self.status(f"Exported {result.stem_count} aligned mix stems and master: {result.directory}.{warning}")
                return
            if kind == "generation":
                self.finish_generation(result, identity)
                return
            if kind == "stemlab":
                self.last_stemlab = result
                if not result.notes:
                    self.status(f"StemLab completed but detected no notes. Evidence: {result.report}")
                elif self.cancelled.is_set() or identity != self.active_identity():
                    self.status(f"Evidence saved for later review: {result.report}")
                else:
                    self.status(f"StemLab found {result.notes:,} estimated notes. Review before inserting.")
                    self.open_stemlab_review(result.report, result.source)
                return
            if kind == "freeze":
                if self.cancelled.is_set() or identity != self.active_identity():
                    saved = result["record"]["asset"]["path"]
                    self.status(f"Print saved but not attached after a score change or cancellation: {saved}")
                elif self.edit(result, expected_revision=identity[1]):
                    self.status("Track frozen. Its instrument won't load for offline export. Undo or Thaw to restore it.")
                return
            project = self.controller.project
            if not self.job_audition:
                warning = f" {result.clipped_samples} samples clipped." if result.clipped_samples else ""
                encoding = getattr(result, "wav_encoding", None)
                label = ("Section export" if getattr(result, "section_range", None)
                         else "Stereo export" if encoding else "Spatial export")
                peak = (getattr(result, "signal_levels", None) or {}).get("peak_dbfs")
                if encoding == "float32" and peak is not None and peak > 0:
                    warning += f" Peak: +{peak:.1f} dBFS (preserved in float)."
                self.status(f"{label}: {result.path} • receipt: {result.receipt_path}.{warning}")
                return
            if identity != (project.id, project.revision, self.controller.generation):
                self.status(f"Earlier revision rendered to {result.path}. Render the current revision to audition it.")
                return
            self.last_render = result
            self.interceptor.audio_paths = frozenset({Path(result.path).resolve()})
            self.send("tunemovesLoadAudio", {"project_id": project.id, "revision": project.revision,
                                           "session_id": self.controller.generation,
                                           "url": QUrl.fromLocalFile(str(result.path)).toString(),
                                           "name": Path(result.path).name,
                                           "duration_seconds": result.duration_seconds})
            self.status(("Loaded cached render. " if result.cache_hit else "Render complete. ")
                        + (f"{result.clipped_samples} samples clipped; lower track levels and render again. "
                           if result.clipped_samples else "")
                        + f"WAV: {result.path} · receipt: {result.receipt_path}")

        def download_snapshot(self, request):
            name, _ = QFileDialog.getSaveFileName(self, "Save timeline snapshot", "tunemoves-timeline.json", "JSON display snapshot (*.json)")
            if not name:
                request.cancel()
            else:
                path = Path(name)
                request.setDownloadDirectory(str(path.parent))
                request.setDownloadFileName(path.name)
                request.accept()

        def closeEvent(self, event: QCloseEvent):  # noqa: N802
            if not self.can_replace():
                event.ignore()
                return
            if self.job is not None:
                self.cancel_render()
                self.status("Closing will be available when the cancelled worker has stopped.")
                event.ignore()
                return
            self.recovery_timer.stop()
            if self.discard_generation is not None:
                self.clear_recovery(self.discard_generation)
            self.recovery_pool.shutdown(wait=False, cancel_futures=False)
            self.pool.shutdown(wait=False, cancel_futures=True)
            event.accept()

    application = QApplication.instance() or QApplication(["TuneMoves"])
    window = Window()
    window.show()
    return application.exec()
