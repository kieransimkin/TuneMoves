"""Stage one dry recorded take per section, then create a single undoable comp."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from tunemoves.core.sections import sections
from tunemoves.core.take_comp import DEFAULT_EDGE_MS, MAX_EDGE_MS, comp_candidates
from tunemoves.desktop.beat_audition import QtBeatPlayback
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render.take_comp import audition_take


class TakeCompDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.project = project
        self.command = None
        self.options = comp_candidates(project)
        self.selectors = {}
        self.preview_buttons = {}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-comp-preview")
        self.future = self.cancel = self.playback = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.poll)
        self.setWindowTitle("Build take comp")
        self.resize(640, 435)
        layout = QVBoxLayout(self)
        lead = QLabel("Choose one recorded take per section. The comp uses dry audio and new edge fades. "
                      "It creates a new track; source tracks and WAVs are untouched.")
        lead.setWordWrap(True)
        layout.addWidget(lead)
        form = QFormLayout()
        self.name = QLineEdit("Take comp")
        self.name.setMaxLength(128)
        self.edge = QSpinBox(minimum=0, maximum=MAX_EDGE_MS, value=DEFAULT_EDGE_MS)
        self.edge.setSuffix(" ms")
        form.addRow("New track name", self.name)
        form.addRow("Fade at each edge", self.edge)
        layout.addLayout(form)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        rows = QFormLayout(panel)
        for section in sections(project):
            choices = QComboBox()
            choices.addItem("Skip section" if self.options[section.id] else "No recorded take covers this section", None)
            for item in self.options[section.id]:
                choices.addItem(f"{item.track_name} · source frames {item.first:,}–{item.last:,}", item)
            choices.setEnabled(bool(self.options[section.id]))
            play = QPushButton("Audition")
            play.setAutoDefault(False)
            self.selectors[section.id] = choices
            self.preview_buttons[section.id] = play
            choices.currentIndexChanged.connect(self.changed)
            play.clicked.connect(lambda _checked=False, key=section.id: self.audition(key))
            row = QHBoxLayout()
            row.addWidget(choices, 1)
            row.addWidget(play)
            name = QLabel(section.name)
            name.setTextFormat(Qt.TextFormat.PlainText)
            rows.addRow(name, row)
        scroll.setWidget(panel)
        layout.addWidget(scroll, 1)
        self.note = QLabel("Solo the new track in the mixer when you want to hear it without the original takes.")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.build = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.build.setText("Create comp track")
        self.stop_button = buttons.addButton("Stop audition", QDialogButtonBox.ButtonRole.ActionRole)
        self.stop_button.setAutoDefault(False)
        self.stop_button.clicked.connect(self.changed)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        self.edge.valueChanged.connect(self.changed)
        self.name.textChanged.connect(self.update_actions)
        layout.addWidget(buttons)
        self.update_actions()

    def update_actions(self):
        chosen = [key for key, selector in self.selectors.items() if selector.currentData() is not None]
        for key, button in self.preview_buttons.items():
            button.setEnabled(self.future is None and key in chosen)
        self.build.setEnabled(bool(chosen and self.name.text().strip()))
        self.stop_button.setEnabled(self.future is not None or (self.playback is not None and self.playback.busy))

    def changed(self):
        if self.cancel is not None:
            self.cancel.set()
        if self.playback is not None:
            self.playback.stop()
        self.update_actions()

    def audition(self, key):
        candidate = self.selectors[key].currentData()
        if candidate is None or self.future is not None:
            return
        try:
            if self.playback is None:
                self.playback = QtBeatPlayback(self, self.finished_playing)
            self.playback.stop()
            self.playback.require_output()
        except (ImportError, RuntimeError, ValueError) as error:
            self.note.setText(f"Take audition unavailable: {error}")
            return
        cancel = self.cancel = Event()

        def check():
            if cancel.is_set():
                raise ProcessCancelled("Take audition stopped.")

        self.note.setText("Preparing up to six seconds of dry take audio.")
        self.future = self.executor.submit(audition_take, self.project, candidate, self.edge.value(), check=check)
        self.timer.start()
        self.update_actions()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        cancel, self.cancel = self.cancel, None
        self.timer.stop()
        try:
            payload = future.result()
            if not cancel.is_set():
                self.note.setText("Playing the selected dry take.")
                self.playback.play(payload)
        except ProcessCancelled:
            self.note.setText("Take audition stopped.")
        except (OSError, ValueError, RuntimeError) as error:
            self.note.setText(f"Take audition unavailable: {error}")
        self.update_actions()

    def finished_playing(self, notice):
        self.note.setText(notice)
        self.update_actions()

    def apply(self):
        picks = [item.pick() for widget in self.selectors.values() if (item := widget.currentData()) is not None]
        if not picks or not self.name.text().strip():
            return
        self.command = {"type": "build_take_comp", "track_id": str(uuid4()), "name": self.name.text().strip(),
                        "picks": picks, "edge_ms": self.edge.value()}
        self.accept()

    def done(self, code):
        self.timer.stop()
        self.changed()
        self.executor.shutdown(wait=False, cancel_futures=True)
        super().done(code)
