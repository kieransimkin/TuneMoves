"""Native external MIDI transport; device ownership stays in the worker."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic_ns

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.midi import devices
from tunemoves.midi.playback import plan_playback, play_live


class MidiPlaybackDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.project = project
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-midi-play")
        self.future = None
        self.operation = None
        self.cancel = Event()
        self.close_after_stop = False
        self.play_began = None
        self.total_ns = 0
        self.sent = 0
        self.shared = ()
        self.setWindowTitle("Play to MIDI device")
        self.resize(545, 285)
        self.output = QComboBox()
        self.start_tick = QSpinBox()
        self.end_tick = QSpinBox()
        end = min(project.midi_duration_ticks, 2**31 - 1)
        self.start_tick.setRange(0, end)
        self.end_tick.setRange(0, end)
        self.end_tick.setValue(end)
        self.use_end_tick = QCheckBox("Limit the playback range")
        self.chase = QCheckBox("Restore program and common controllers at the start")
        self.chase.setChecked(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setFormat("%p%")
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_button = QPushButton("Refresh outputs")
        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        form = QFormLayout()
        form.addRow("MIDI output", self.output)
        form.addRow("Start tick", self.start_tick)
        form.addRow(self.use_end_tick, self.end_tick)
        form.addRow(self.chase)
        row = QHBoxLayout()
        for widget in (self.refresh_button, self.play_button, self.stop_button):
            row.addWidget(widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.progress)
        layout.addWidget(self.note)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.output.currentIndexChanged.connect(self.update_actions)
        self.use_end_tick.toggled.connect(self.update_actions)
        self.refresh_button.clicked.connect(self.refresh)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(self.stop)
        self.refresh()

    def update_actions(self):
        idle = self.future is None
        for widget in (self.output, self.start_tick, self.use_end_tick, self.chase, self.refresh_button):
            widget.setEnabled(idle)
        self.end_tick.setEnabled(idle and self.use_end_tick.isChecked())
        self.play_button.setEnabled(idle and bool(self.output.currentData()))
        self.stop_button.setEnabled(not idle and self.operation == "play" and not self.cancel.is_set())

    def start(self, operation, task, *args):
        if self.future is None:
            self.operation = operation
            self.future = self.pool.submit(task, *args)
            self.update_actions()
            self.timer.start(50)

    def refresh(self):
        if self.future is None:
            self.note.setText("Looking for MIDI outputs without opening a device…")
            self.start("list", devices.list_outputs)

    def play(self):
        port = self.output.currentData()
        if self.future is not None or not port:
            return
        self.cancel.clear()
        self.play_began = None
        self.total_ns = 0
        self.sent = 0
        self.shared = ()
        self.progress.reset()
        self.note.setText("Preparing the selected score range…")
        self.start("play", self.transport, port, self.start_tick.value(),
                   self.end_tick.value() if self.use_end_tick.isChecked() else None,
                   self.chase.isChecked())

    def transport(self, port, start, end, chase):
        plan = plan_playback(self.project, start_tick=start, end_tick=end, chase=chase)
        self.total_ns = plan.duration_ns
        self.shared = plan.shared_channels

        def progress(_, count):
            if self.play_began is None:
                self.play_began = monotonic_ns()
            self.sent = count

        return play_live(port, plan, stop=self.cancel, on_progress=progress)

    def stop(self):
        self.cancel.set()
        self.update_actions()

    def poll(self):
        if self.future is None:
            return
        if not self.future.done():
            if self.operation == "play":
                started = self.play_began
                elapsed = monotonic_ns() - started if started is not None else 0
                duration = self.total_ns
                if duration:
                    self.progress.setValue(round(min(1, elapsed / duration) * 1000))
                if self.cancel.is_set():
                    self.note.setText("Stopping and releasing held notes…")
                elif started is not None:
                    warning = (" · Shared channels: " + ", ".join(str(n + 1) for n in self.shared)
                               if self.shared else "")
                    self.note.setText(f"Playing · {self.sent} MIDI messages sent{warning}")
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            result = future.result()
            if self.operation == "list":
                before = self.output.currentData()
                self.output.clear()
                self.output.addItem("Choose an output", None)
                for name in result:
                    self.output.addItem(name, name)
                self.output.setCurrentIndex(max(0, self.output.findData(before)))
                self.note.setText("Choose an output used only by this session. No device is opened until Play."
                                  if result else "No MIDI outputs detected.")
            else:
                if not result.stopped:
                    self.progress.setValue(1000)
                title = "Stopped" if result.stopped else "Playback complete"
                self.note.setText(f"{title} · {result.sent} MIDI messages sent. The device is closed.")
        except (OSError, RuntimeError, ValueError) as error:
            self.note.setText("\n".join([str(error), *getattr(error, "__notes__", [])]))
        self.update_actions()
        if self.close_after_stop:
            self.reject()

    def reject(self):
        if self.future is not None and self.operation == "play":
            self.close_after_stop = True
            self.stop()
            return
        super().reject()

    def done(self, status):
        self.timer.stop()
        self.cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
