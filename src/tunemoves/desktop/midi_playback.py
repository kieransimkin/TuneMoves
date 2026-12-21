"""Native external MIDI transport; device ownership stays in the worker."""
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from threading import Event
from time import monotonic_ns

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core.meter import MeterMap
from tunemoves.core.sections import sections
from tunemoves.midi import devices
from tunemoves.midi.playback import MAX_REPEATS, plan_playback, play_live


class MidiPlaybackDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.project = project
        self.clock = project.tempo_map
        self.meter = MeterMap(project.meter_changes, project.ticks_per_beat)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-midi-play")
        self.future = None
        self.operation = None
        self.cancel = Event()
        self.close_after_stop = False
        self.pass_position = None
        self.total_ns = 0
        self.pass_ns = 0
        self.range_origin = Fraction(0)
        self.pass_count = 1
        self.sent = 0
        self.shared = ()
        self.setWindowTitle("Play to MIDI device")
        self.resize(545, 285)
        self.output = QComboBox()
        self.start_tick = QSpinBox()
        self.end_tick = QSpinBox()
        end = min(project.midi_duration_ticks, 2**31 - 1)
        self.start_tick.setRange(0, 2**31 - 1)
        self.end_tick.setRange(0, 2**31 - 1)
        self.end_tick.setValue(end)
        self.use_end_tick = QCheckBox("Stop before tick")
        self.range_mode = QComboBox()
        self.range_mode.addItem("Ticks", "ticks")
        self.range_mode.addItem("Score bars", "bars")
        self.range_mode.addItem("Arrangement section", "section")
        self.start_bar = QSpinBox(minimum=1, maximum=1_000_000)
        self.end_bar = QSpinBox(minimum=1, maximum=1_000_000)
        self.end_bar.setValue(min(1_000_000, self.meter.position(end).bar + 1))
        self.use_end_bar = QCheckBox("Stop before bar")
        self.section = QComboBox()
        self.section.addItem("Choose a section", None)
        for item in sections(project):
            self.section.addItem(f"{item.name}  |  ticks {item.start_tick}–{item.end_tick}", item.id)
        self.passes = QSpinBox(minimum=1, maximum=MAX_REPEATS)
        self.passes.setToolTip("Total plays, including the first. Stop can end playback at any time.")
        self.chase = QCheckBox("Restore program and common controllers at the start")
        self.chase.setChecked(True)
        self.send_clock = QCheckBox("Send MIDI Clock and transport")
        self.send_clock.setToolTip("Use with gear set to follow MIDI Clock. Repeats stop and re-cue with a short lead-in.")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setFormat("%p%")
        self.position = QLabel(" ")
        self.position.setTextFormat(Qt.TextFormat.PlainText)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_button = QPushButton("Refresh outputs")
        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        form = QFormLayout()
        form.addRow("MIDI output", self.output)
        self.form = form
        form.addRow("Range by", self.range_mode)
        form.addRow("Start tick", self.start_tick)
        form.addRow(self.use_end_tick, self.end_tick)
        form.addRow("First bar", self.start_bar)
        form.addRow(self.use_end_bar, self.end_bar)
        form.addRow("Play section", self.section)
        form.addRow("Total passes", self.passes)
        form.addRow(self.chase)
        form.addRow(self.send_clock)
        row = QHBoxLayout()
        for widget in (self.refresh_button, self.play_button, self.stop_button):
            row.addWidget(widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.progress)
        layout.addWidget(self.position)
        layout.addWidget(self.note)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.output.currentIndexChanged.connect(self.update_actions)
        self.use_end_tick.toggled.connect(self.update_actions)
        self.use_end_bar.toggled.connect(self.update_actions)
        self.range_mode.currentIndexChanged.connect(self.update_actions)
        self.section.currentIndexChanged.connect(self.update_actions)
        self.send_clock.toggled.connect(self.update_actions)
        self.passes.valueChanged.connect(self.update_actions)
        self.refresh_button.clicked.connect(self.refresh)
        self.play_button.clicked.connect(self.play)
        self.stop_button.clicked.connect(self.stop)
        self.refresh()

    def update_actions(self):
        idle = self.future is None
        for widget in (self.output, self.range_mode, self.start_tick, self.use_end_tick, self.start_bar,
                       self.use_end_bar, self.section, self.passes, self.chase, self.refresh_button):
            widget.setEnabled(idle)
        self.send_clock.setEnabled(idle)
        mode = self.range_mode.currentData()
        for row in (self.start_tick, self.use_end_tick):
            self.form.setRowVisible(row, mode == "ticks")
        for row in (self.start_bar, self.use_end_bar):
            self.form.setRowVisible(row, mode == "bars")
        self.form.setRowVisible(self.section, mode == "section")
        self.end_tick.setEnabled(idle and self.use_end_tick.isChecked())
        self.end_bar.setEnabled(idle and self.use_end_bar.isChecked())
        self.play_button.setEnabled(idle and bool(self.output.currentData())
                                    and (mode != "section" or bool(self.section.currentData())))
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
        self.pass_position = None
        self.total_ns = 0
        self.sent = 0
        self.shared = ()
        self.progress.reset()
        self.note.setText("Preparing MIDI Clock and sending a short clock lead-in."
                          if self.send_clock.isChecked() else "Preparing the selected score range…")
        self.position.setText(" ")
        mode = self.range_mode.currentData()
        if mode == "section":
            if self.section.currentData() is None:
                return
            selection = {"section": self.section.currentData()}
        elif mode == "bars":
            selection = {"start_bar": self.start_bar.value(),
                         "end_bar": self.end_bar.value() if self.use_end_bar.isChecked() else None}
        else:
            selection = {"start_tick": self.start_tick.value(),
                         "end_tick": self.end_tick.value() if self.use_end_tick.isChecked() else None}
        self.pass_count = self.passes.value()
        self.start("play", self.transport, port, selection, self.chase.isChecked(), self.pass_count,
                   self.send_clock.isChecked())

    def transport(self, port, selection, chase, passes, send_clock):
        plan = plan_playback(self.project, chase=chase, passes=passes, send_clock=send_clock, **selection)
        self.total_ns = plan.duration_ns * passes
        self.pass_ns = plan.duration_ns
        self.range_origin = self.clock.seconds_fraction(plan.start_tick)
        self.shared = plan.shared_channels

        def progress(_, count):
            self.sent = count

        def pass_changed(position):
            self.pass_position = position

        return play_live(port, plan, stop=self.cancel, on_progress=progress, on_pass=pass_changed, passes=passes)

    def stop(self):
        self.cancel.set()
        self.update_actions()

    def poll(self):
        if self.future is None:
            return
        if not self.future.done():
            if self.operation == "play":
                cursor = self.pass_position
                started = cursor.started_at_ns if cursor is not None else None
                if cursor is not None:
                    prefix = f"Pass {cursor.index + 1}/{self.pass_count}"
                    within = max(0, min(self.pass_ns, monotonic_ns() - started)) if started is not None else 0
                    if self.total_ns:
                        elapsed = cursor.index * self.pass_ns + within
                        self.progress.setValue(round(min(1, elapsed / self.total_ns) * 1000))
                    if started is None:
                        self.position.setText(f"Cueing {prefix.lower()}")
                    else:
                        tick = self.clock.tick_fraction(self.range_origin + Fraction(within, 1_000_000_000))
                        where = self.meter.position(tick)
                        self.position.setText(f"{prefix}  |  Bar {where.bar}, beat {where.beat}")
                if self.cancel.is_set():
                    self.note.setText("Stopping and releasing held notes.")
                elif cursor is not None and started is None:
                    self.note.setText("Waiting for the receiving device to re-cue." if self.send_clock.isChecked()
                                      else "Restoring the playback controls.")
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
                self.position.setText(f"{result.passes_completed}/{self.pass_count} passes completed")
                title = "Stopped" if result.stopped else "Playback complete"
                pulses = f" ({result.clock_pulses} running clock pulses)" if result.clock_pulses else ""
                self.note.setText(f"{title} · {result.sent} MIDI messages sent{pulses}. The device is closed.")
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
