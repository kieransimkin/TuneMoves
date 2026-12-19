"""Native file actions around the shared React timeline preview."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    """Launch the optional UI without making Qt a core/CLI import dependency."""
    parser = argparse.ArgumentParser(prog="tunemoves-desktop")
    parser.add_argument("project", nargs="?", type=Path, help="Project JSON to open")
    args = parser.parse_args(argv)
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QAction, QCloseEvent
        from PySide6.QtWidgets import (
            QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox,
        )
        from PySide6.QtWebEngineCore import (
            QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        print(
            "The desktop extra is not installed. Run: "
            "uv sync --locked --extra desktop "
            "(or: python -m pip install '.[desktop]' in this checkout).",
            file=sys.stderr,
        )
        return 2

    from tunemoves.core import create_demo_project, load_project, new_project, save_project
    from tunemoves.integrations.timeline import project_snapshot
    from tunemoves.midi import export_midi, import_midi

    web_root = Path(__file__).resolve().parents[1] / "web"
    page_path = web_root / "index.html"
    if not page_path.is_file():
        print(
            "The desktop web assets are missing. From a source checkout with Node 24+, "
            "run: python scripts/build_ui.py. Then launch the desktop again.",
            file=sys.stderr,
        )
        return 2

    class LocalOnly(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):  # noqa: N802 - Qt API name
            url = info.requestUrl()
            if url.scheme() not in {"file", "qrc", "data", "blob", "about"}:
                info.block(True)
                return
            if url.scheme() == "file":
                candidate = Path(url.toLocalFile()).resolve()
                if candidate != web_root and web_root not in candidate.parents:
                    info.block(True)

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.project = create_demo_project()
            self.project_path: Path | None = None
            self.dirty = False
            self.loaded = False
            self.resize(1240, 850)
            self.setWindowTitle("TuneMoves — foundation preview")
            self.view = QWebEngineView(self)
            self.profile = QWebEngineProfile(self)
            self.interceptor = LocalOnly(self.profile)
            self.profile.setUrlRequestInterceptor(self.interceptor)
            self.profile.downloadRequested.connect(self.download_snapshot)
            self.page = QWebEnginePage(self.profile, self.view)
            self.view.setPage(self.page)
            self.view.settings().setAttribute(
                QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
            )
            self.view.settings().setAttribute(
                QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
            )
            self.setCentralWidget(self.view)
            menu = self.menuBar().addMenu("&File")
            for title, shortcut, callback in [
                ("&New project…", "Ctrl+N", self.new),
                ("&Open project…", "Ctrl+O", self.open),
                ("&Save project", "Ctrl+S", self.save),
                ("Save project &as…", "Ctrl+Shift+S", self.save_as),
                ("&Import MIDI…", "Ctrl+I", self.import_file),
                ("&Export MIDI…", "Ctrl+E", self.export_file),
            ]:
                action = QAction(title, self)
                action.setShortcut(shortcut)
                action.triggered.connect(lambda checked=False, fn=callback: fn())
                menu.addAction(action)
            menu.addSeparator()
            action = QAction("&Quit", self)
            action.triggered.connect(self.close)
            menu.addAction(action)
            self.view.loadFinished.connect(self.on_loaded)
            self.view.load(QUrl.fromLocalFile(str(page_path)))
            if args.project:
                self.read_project(args.project)

        def fail(self, error):
            QMessageBox.warning(self, "TuneMoves", str(error))

        def on_loaded(self, ok):
            self.loaded = ok
            if ok:
                self.send_project()
            else:
                self.fail("The local workspace could not be loaded. Rebuild it with python scripts/build_ui.py.")

        def send_project(self):
            self.setWindowTitle(f"{self.project.title} — TuneMoves" + (" *" if self.dirty else ""))
            if not self.loaded:
                return
            try:
                payload = json.dumps(project_snapshot(self.project), ensure_ascii=True, allow_nan=False)
            except (TypeError, ValueError) as error:
                self.fail(error)
                return
            # JSON is encoded twice: once as data, once as a JavaScript string.
            # User titles/labels never become executable JavaScript.
            encoded = json.dumps(payload, ensure_ascii=True)
            self.page.runJavaScript(
                "window.tunemovesLoadProject && window.tunemovesLoadProject(JSON.parse("
                + encoded + "));"
            )

        def can_replace(self):
            if not self.dirty:
                return True
            result = QMessageBox.question(
                self, "Unsaved project", "Save the current project before continuing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
            )
            if result == QMessageBox.StandardButton.Save:
                return self.save()
            return result == QMessageBox.StandardButton.Discard

        def new(self):
            if not self.can_replace():
                return
            title, accepted = QInputDialog.getText(self, "New project", "Project title:")
            if accepted:
                self.project = new_project(title.strip() or "Untitled")
                self.project_path = None
                self.dirty = True
                self.send_project()

        def read_project(self, path):
            try:
                project = load_project(path)
            except (OSError, ValueError, TypeError) as error:
                self.fail(error)
                return
            self.project = project
            self.project_path = Path(path)
            self.dirty = False
            self.send_project()

        def open(self):
            if self.can_replace():
                name, _ = QFileDialog.getOpenFileName(self, "Open project", "", "TuneMoves projects (*.tunemoves.json *.json)")
                if name:
                    self.read_project(name)

        def save_as(self):
            name, _ = QFileDialog.getSaveFileName(self, "Save project", "project.tunemoves.json", "TuneMoves project (*.tunemoves.json)")
            if not name:
                return False
            return self.write_project(Path(name))

        def write_project(self, path):
            try:
                save_project(self.project, path, overwrite=True)
            except (OSError, ValueError, TypeError) as error:
                self.fail(error)
                return False
            self.project_path = path
            self.dirty = False
            self.send_project()
            return True

        def save(self):
            return self.write_project(self.project_path) if self.project_path else self.save_as()

        def import_file(self):
            if not self.can_replace():
                return
            name, _ = QFileDialog.getOpenFileName(self, "Import MIDI", "", "MIDI files (*.mid *.midi)")
            if not name:
                return
            try:
                project = import_midi(name)
            except (OSError, ValueError, TypeError, EOFError) as error:
                self.fail(error)
                return
            self.project = project
            self.project_path = None
            self.dirty = True
            self.send_project()

        def export_file(self):
            name, _ = QFileDialog.getSaveFileName(self, "Export MIDI", "project.mid", "Standard MIDI file (*.mid)")
            if name:
                try:
                    export_midi(self.project, name, overwrite=True)
                except (OSError, ValueError, TypeError) as error:
                    self.fail(error)

        def download_snapshot(self, request):
            name, _ = QFileDialog.getSaveFileName(self, "Save timeline snapshot", "tunemoves-timeline.json", "JSON display snapshot (*.json)")
            if not name:
                request.cancel()
                return
            path = Path(name)
            request.setDownloadDirectory(str(path.parent))
            request.setDownloadFileName(path.name)
            request.accept()

        def closeEvent(self, event: QCloseEvent):  # noqa: N802 - Qt API name
            if self.can_replace():
                event.accept()
            else:
                event.ignore()

    application = QApplication.instance() or QApplication(["TuneMoves"])
    window = Window()
    window.show()
    return application.exec()
