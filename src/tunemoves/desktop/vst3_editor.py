"""Explicit discovery, assignment and safe relinking for offline VST3 tracks."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from tunemoves.core.arrangement import CLIPS
from tunemoves.instruments.vst3 import capture_instrument, discover_plugins, inspect_plugin, relink_instrument


class VST3Dialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.setWindowTitle("VST3 instruments")
        self.resize(670, 350)
        self.project = project
        self.assignment = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-vst")
        self.cancelled = Event()
        self.future = None
        self.operation = None
        self.probed_path = None
        self.track = QComboBox()
        for track in project.tracks:
            if CLIPS not in track.metadata:
                self.track.addItem(track.name, track.id)
        self.plugin = QComboBox()
        self.plugin.setEditable(True)
        self.plugin.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.preset = QLineEdit()
        self.preset.setPlaceholderText("Optional .vstpreset for a new assignment")
        self.names = QComboBox()
        self.saved = QLabel()
        self.note = QLabel()
        for label in (self.saved, self.note):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)

        self.file = QPushButton("Choose file…")
        self.folder = QPushButton("Choose bundle…")
        self.choose_preset = QPushButton("Choose preset…")
        self.probe = QPushButton("Scan selected plug-in")
        self.capture = QPushButton("Capture and assign")
        self.relink = QPushButton("Relink identical plug-in")
        self.note.setText("Listing installed paths without loading any plug-ins…")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        form = QFormLayout()
        form.addRow("MIDI track", self.track)
        form.addRow("Current assignment", self.saved)
        form.addRow("Plug-in path", self.row(self.plugin, self.file, self.folder))
        form.addRow("Discovered class", self.names)
        form.addRow("Preset", self.row(self.preset, self.choose_preset))
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(self.row(self.probe, self.capture, self.relink))
        layout.addWidget(self.note)
        layout.addWidget(buttons)

        self.track.currentIndexChanged.connect(self.load_track)
        self.plugin.currentTextChanged.connect(self.path_changed)
        self.file.clicked.connect(self.pick_file)
        self.folder.clicked.connect(self.pick_bundle)
        self.choose_preset.clicked.connect(self.pick_preset)
        self.probe.clicked.connect(self.probe_plugin)
        self.capture.clicked.connect(self.capture_plugin)
        self.relink.clicked.connect(self.relink_plugin)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.load_track()
        self.start("list", discover_plugins)

    @staticmethod
    def row(*widgets):
        layout = QHBoxLayout()
        for widget in widgets:
            layout.addWidget(widget)
        return layout

    def saved_vst(self):
        track = next((row for row in self.project.tracks if row.id == self.track.currentData()), None)
        data = track.instrument if track else None
        return data if data and data.get("kind") == "vst3" else None

    def load_track(self):
        vst = self.saved_vst()
        self.saved.setText(f"{vst['plugin_name']} · {vst['path']}" if vst else "No VST3 assigned")
        if vst:
            self.plugin.setEditText(vst["path"])
        self.update_actions()

    def path_changed(self):
        self.probed_path = None
        self.names.clear()
        self.update_actions()

    def update_actions(self):
        enabled = self.future is None and self.track.count() > 0
        for widget in (self.track, self.plugin, self.preset, self.file, self.folder, self.choose_preset):
            widget.setEnabled(enabled)
        chosen = enabled and bool(self.plugin.currentText().strip())
        self.probe.setEnabled(chosen)
        scanned = (chosen and self.probed_path == self.plugin.currentText().strip() and self.names.count() > 0)
        self.names.setEnabled(scanned)
        self.capture.setEnabled(scanned)
        self.relink.setEnabled(chosen and self.saved_vst() is not None)

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose VST3 file", "", "VST3 plug-ins (*.vst3)")
        if path:
            self.plugin.setEditText(path)

    def pick_bundle(self):
        path = QFileDialog.getExistingDirectory(self, "Choose the .vst3 bundle directory")
        if path:
            self.plugin.setEditText(path)

    def pick_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose VST3 preset", "", "VST3 presets (*.vstpreset)")
        if path:
            self.preset.setText(path)

    def start(self, operation, task, *args, **kwargs):
        if self.future is not None:
            return
        self.operation = operation
        self.future = self.pool.submit(task, *args, **kwargs)
        self.update_actions()
        self.timer.start(60)

    def probe_plugin(self):
        self.note.setText("Loading the selected plug-in in a supervised worker…")
        self.start("probe", inspect_plugin, self.plugin.currentText().strip(), timeout=30,
                   cancelled=self.cancelled.is_set)

    def capture_plugin(self):
        self.note.setText("Capturing the selected instrument state…")
        self.start("assign", capture_instrument, self.plugin.currentText().strip(),
                   self.names.currentText(), preset=self.preset.text().strip() or None,
                   timeout=30, cancelled=self.cancelled.is_set)

    def relink_plugin(self):
        self.note.setText("Verifying identical plug-in bytes without loading it…")
        self.start("assign", relink_instrument, self.saved_vst(), self.plugin.currentText().strip())

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            result = future.result()
            if self.operation == "list":
                current = self.plugin.currentText()
                self.plugin.addItems([str(path) for path in result])
                self.plugin.setEditText(current)
                self.note.setText("Only scan plug-ins you trust. Relinking checks bytes and retains the saved preset.")
            elif self.operation == "probe":
                names = result.get("names")
                if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names):
                    raise ValueError("The worker did not find any VST3 classes in this plug-in.")
                self.names.clear()
                self.names.addItems(names)
                self.probed_path = self.plugin.currentText().strip()
                self.note.setText("Choose an instrument class and capture it. Effects cannot be assigned as instruments.")
            else:
                self.assignment = {"type": "assign_instrument", "track_id": self.track.currentData(),
                                   "instrument": result}
                self.accept()
                return
        except (OSError, ValueError, RuntimeError) as error:
            self.note.setText(str(error)[-1500:])
        self.update_actions()

    def done(self, status):
        self.timer.stop()
        self.cancelled.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
