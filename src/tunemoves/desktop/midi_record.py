"""Desktop MIDI take recorder; the selected input is owned by a worker."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core import Project
from tunemoves.midi import devices, export_midi
from tunemoves.midi.recording import CaptureBuffer, record_live, take_track


class MidiRecordDialog(QDialog):
    def __init__(self, parent, project, *, can_insert=lambda: True):
        super().__init__(parent)
        self.project = project
        self.can_insert = can_insert
        self.command = None
        self.buffer = None
        self.recording = None
        self.future = None
        self.operation = None
        self.close_after_stop = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-midi")
        self.setWindowTitle("Record MIDI take")
        self.resize(550, 300)
        self.port = QComboBox()
        self.name = QLineEdit("Recorded MIDI take")
        self.name.setMaxLength(128)
        self.start_tick = QSpinBox()
        self.start_tick.setRange(0, 2**31 - 1)
        self.start_tick.setToolTip(f"{project.ticks_per_beat} ticks per quarter note")
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_button = QPushButton("Refresh inputs")
        self.record_button = QPushButton("Record")
        self.stop_button = QPushButton("Stop")
        self.commit_button = QPushButton("Insert take")
        self.export_button = QPushButton("Save MIDI file…")
        form = QFormLayout()
        form.addRow("MIDI input", self.port)
        form.addRow("New track name", self.name)
        form.addRow("Start at project tick", self.start_tick)
        buttons = QHBoxLayout()
        for widget in (self.refresh_button, self.record_button, self.stop_button, self.commit_button, self.export_button):
            buttons.addWidget(widget)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.message)
        layout.addStretch()
        layout.addWidget(close)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.port.currentIndexChanged.connect(self.update_actions)
        self.refresh_button.clicked.connect(self.refresh)
        self.record_button.clicked.connect(self.record)
        self.stop_button.clicked.connect(self.stop)
        self.commit_button.clicked.connect(self.commit)
        self.export_button.clicked.connect(self.export_take)
        self.refresh()

    def update_actions(self):
        idle = self.future is None
        self.port.setEnabled(idle)
        self.refresh_button.setEnabled(idle)
        self.record_button.setEnabled(idle and bool(self.port.currentText()))
        self.record_button.setText("Replace draft by recording again" if self.recording else "Record")
        self.stop_button.setEnabled(not idle and self.operation == "record"
                                    and self.buffer is not None and not self.buffer.finished.is_set())
        ready = idle and self.recording is not None and bool(self.recording.events)
        self.commit_button.setEnabled(ready)
        self.export_button.setEnabled(ready)

    def start(self, operation, task, *args):
        if self.future is not None:
            return
        self.operation = operation
        self.future = self.pool.submit(task, *args)
        self.update_actions()
        self.timer.start(40)

    def refresh(self):
        self.message.setText("Looking for MIDI inputs…")
        self.start("list", devices.list_inputs)

    def record(self):
        if self.future is not None or not self.port.currentText():
            return
        self.recording = None
        self.buffer = CaptureBuffer()
        self.message.setText("Opening the selected input. No MIDI is sent to any output.")
        self.start("record", record_live, self.port.currentText(), self.buffer)

    def stop(self):
        if self.buffer is not None:
            self.buffer.stop()
            self.update_actions()

    def poll(self):
        if self.future is None:
            return
        if not self.future.done():
            if self.operation == "record":
                count, duration, reason = self.buffer.status()
                self.message.setText(f"{'Stopping' if reason else 'Recording'} · "
                                     f"{duration / 1e9:.2f} s · {count} MIDI events")
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            result = future.result()
            if self.operation == "list":
                before = self.port.currentText()
                self.port.clear()
                self.port.addItems(result)
                self.port.setCurrentText(before if before in result else (result[0] if result else ""))
                self.message.setText("Choose an input and press Record. Nothing is saved automatically."
                                     if result else "No MIDI inputs detected. Connect a device and refresh.")
            else:
                self.recording = result
                if result.events:
                    self.message.setText(f"Take ready: {len(result.events)} events · "
                                         f"{result.duration_ns / 1e9:.2f} s · {result.reason}. "
                                         "Choose where to insert it, or close to discard.")
                else:
                    self.message.setText("No channel MIDI events were captured.")
        except (OSError, RuntimeError, ValueError) as error:
            self.message.setText(str(error))
        self.update_actions()
        if self.close_after_stop:
            self.reject()

    def commit(self):
        if self.future is not None or self.recording is None:
            return
        if not self.can_insert():
            self.message.setText("The score changed during recording. Save the draft as MIDI; it was not inserted.")
            return
        try:
            track = take_track(self.project, self.recording, name=self.name.text().strip(),
                               start_tick=self.start_tick.value())
            track.validate()
            self.command = {"type": "import_recorded_midi", "track": track.to_dict()}
        except (ValueError, RuntimeError) as error:
            self.message.setText(str(error))
            return
        self.accept()

    def export_take(self):
        if self.future is not None or self.recording is None:
            return
        try:
            track = take_track(self.project, self.recording, name=self.name.text().strip(),
                               start_tick=self.start_tick.value())
            track.validate()
            path, _ = QFileDialog.getSaveFileName(self, "Save MIDI take", "take.mid",
                                                  "Standard MIDI files (*.mid *.midi)")
            if not path:
                return
            target = Path(path)
            if target.suffix.lower() not in {".mid", ".midi"}:
                target = target.with_name(target.name + ".mid")
            end_tick = track.events[-1].tick
            export = Project(title=track.name, tracks=[track],
                             ticks_per_beat=self.project.ticks_per_beat,
                             tempo_changes=[item for item in self.project.tempo_changes if item.tick <= end_tick],
                             meter_changes=[item for item in self.project.meter_changes if item.tick <= end_tick])
            export_midi(export, target, overwrite=False)
            self.message.setText("Take saved as a MIDI file. It has not been inserted into the project.")
        except (OSError, ValueError, RuntimeError) as error:
            self.message.setText(str(error))

    def reject(self):
        if self.future is not None and self.operation == "record":
            self.close_after_stop = True
            self.stop()
            return
        super().reject()

    def done(self, status):
        self.timer.stop()
        if self.buffer is not None:
            self.buffer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
