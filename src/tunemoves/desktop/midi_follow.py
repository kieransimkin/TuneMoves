"""Desktop arming and status for incoming MIDI clock."""
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core.meter import MeterMap
from tunemoves.core.sections import sections
from tunemoves.midi import devices
from tunemoves.midi.clock import CLOCKS_PER_QUARTER
from tunemoves.midi.follow import follow_live, plan_follow


class MidiFollowDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.project = project
        self.meter = MeterMap(project.meter_changes, project.ticks_per_beat)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-midi-follow")
        self.future = None
        self.operation = None
        self.cancel = Event()
        self.close_after_stop = False
        self.report = None
        self.setWindowTitle("Follow MIDI Clock")
        self.resize(565, 290)

        self.source = QComboBox()
        self.output = QComboBox()
        self.section = QComboBox()
        self.section.addItem("Entire score", None)
        for section in sections(project):
            self.section.addItem(f"{section.name} | ticks {section.start_tick}-{section.end_tick}", section.id)
        self.timeout = QDoubleSpinBox(minimum=0.25, maximum=5, value=1, singleStep=0.25)
        self.timeout.setSuffix(" s")
        self.duration = QSpinBox(minimum=1, maximum=1800, value=300)
        self.duration.setSuffix(" s")
        self.chase = QCheckBox("Restore program and common controls on entry or resume")
        self.chase.setChecked(True)
        self.status = QLabel("Discovering MIDI port names.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.arm = QPushButton("Arm")
        self.stop = QPushButton("Stop")
        self.refresh = QPushButton("Refresh ports")

        form = QFormLayout()
        for name, widget in (("Clock input", self.source), ("Performance output", self.output),
                             ("Score range", self.section), ("Missing-clock timeout", self.timeout),
                             ("Maximum armed time", self.duration)):
            form.addRow(name, widget)
        form.addRow(self.chase)
        buttons = QHBoxLayout()
        for button in (self.refresh, self.arm, self.stop):
            buttons.addWidget(button)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.details)
        layout.addWidget(close)

        self.source.currentIndexChanged.connect(self.update_actions)
        self.output.currentIndexChanged.connect(self.update_actions)
        self.refresh.clicked.connect(self.refresh_ports)
        self.arm.clicked.connect(self.arm_ports)
        self.stop.clicked.connect(self.stop_ports)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh_ports()

    def update_actions(self):
        idle = self.future is None
        source, output = self.source.currentData(), self.output.currentData()
        for widget in (self.source, self.output, self.section, self.chase, self.timeout, self.duration, self.refresh):
            widget.setEnabled(idle)
        self.arm.setEnabled(idle and bool(source) and bool(output) and source != output)
        self.stop.setEnabled(not idle and self.operation == "arm" and not self.cancel.is_set())

    def start(self, operation, task, *args, **kwargs):
        if self.future is None:
            self.operation = operation
            self.future = self.pool.submit(task, *args, **kwargs)
            self.update_actions()
            self.timer.start(50)

    def refresh_ports(self):
        self.start("list", devices.list_ports)

    def arm_ports(self):
        if not self.arm.isEnabled():
            return
        try:
            plan = plan_follow(self.project, section=self.section.currentData(), chase=self.chase.isChecked())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.cancel.clear()
        self.report = None
        self.details.clear()
        self.status.setText("Armed: waiting for Start, or Song Position Pointer and Continue.")
        self.start("arm", follow_live, self.source.currentData(), self.output.currentData(),
                   plan, seconds=self.duration.value(), clock_timeout=self.timeout.value(),
                   stop=self.cancel, on_status=self.receive_status)

    def receive_status(self, status):
        self.report = status

    def stop_ports(self):
        self.cancel.set()
        self.status.setText("Stopping and releasing this session's notes and pedals.")
        self.update_actions()

    def show_status(self, report):
        labels = {
            "waiting": "Waiting for Start, or Song Position Pointer and Continue.",
            "running": "Following the incoming clock.",
            "paused": "Paused by the source. Waiting for Start or Continue.",
            "range_complete": "Range complete. Ports closed.",
            "cancelled": "Stopped. Ports closed.",
            "clock_lost": "Clock lost. Playback stopped and ports closed.",
            "input_overrun": "Clock input overloaded. Playback stopped and ports closed.",
            "session_limit": "Maximum armed time reached. Ports closed.",
            "message_limit": "MIDI message limit reached. Ports closed.",
        }
        self.status.setText(labels[report.phase])
        parts = [f"{report.sent} MIDI messages"]
        if report.pulse is not None:
            tick = Fraction(report.pulse * self.project.ticks_per_beat, CLOCKS_PER_QUARTER)
            where = self.meter.position(tick)
            parts.append(f"Bar {where.bar}, beat {where.beat}")
        if report.bpm is not None:
            parts.append(f"{report.bpm:.1f} BPM")
        self.details.setText("  |  ".join(parts))

    def poll(self):
        if self.future is None:
            return
        if not self.future.done():
            if self.report is not None and not self.cancel.is_set():
                self.show_status(self.report)
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            value = future.result()
            if self.operation == "list":
                for widget, key in ((self.source, "inputs"), (self.output, "outputs")):
                    selected = widget.currentData()
                    widget.clear()
                    widget.addItem("Choose a port", None)
                    for name in value[key]:
                        widget.addItem(name, name)
                    widget.setCurrentIndex(max(0, widget.findData(selected)))
                self.status.setText("Choose distinct ports. No device opens before Arm.")
            else:
                self.show_status(value)
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText("\n".join((str(error), *getattr(error, "__notes__", ()))))
        self.update_actions()
        if self.close_after_stop:
            self.reject()

    def reject(self):
        if self.future is not None and self.operation == "arm":
            self.close_after_stop = True
            self.stop_ports()
            return
        super().reject()

    def done(self, status):
        self.timer.stop()
        self.cancel.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
