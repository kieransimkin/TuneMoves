"""Native controls for the offline stereo mix bus and track strips."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from tunemoves.core import mixer_settings
from tunemoves.core.mix_routing import MAX_POINTS, StereoStrip, mix_buses


def gain_points(text):
    if len(text) > 262144:
        raise ValueError("The gain automation text is too large.")
    points = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 2:
            raise ValueError(f"Line {lineno}: enter a tick and a dB offset, separated by a space.")
        try:
            points.append({"tick": int(fields[0]), "gain_db": float(fields[1])})
        except ValueError as error:
            raise ValueError(f"Line {lineno}: enter a whole tick and a numerical dB offset.") from error
        if len(points) > MAX_POINTS:
            raise ValueError(f"Use at most {MAX_POINTS} gain points.")
    return points


def _spin(low, high, places):
    field = QDoubleSpinBox()
    field.setRange(low, high)
    field.setDecimals(places)
    return field


class StereoMixerDialog(QDialog):
    def __init__(self, parent, current_project, edit):
        super().__init__(parent)
        self.current_project = current_project
        self.edit = edit
        self.setWindowTitle("Offline stereo mixer")
        self.resize(590, 485)
        self.target = QComboBox()
        self.output = QComboBox()
        self.name = QLineEdit()
        self.name.setMaxLength(128)
        self.gain = _spin(-96, 12, 2)
        self.balance = _spin(-1, 1, 3)
        self.gain.setSuffix(" dB")
        self.mute = QCheckBox("Mute")
        self.solo = QCheckBox("Solo track")
        self.automation = QPlainTextEdit()
        self.automation.setPlaceholderText("0 -12\n480 0")
        self.automation.setTabChangesFocus(True)
        self.add_bus = QPushButton("Add bus")
        self.remove_bus = QPushButton("Remove bus")
        self.apply_button = QPushButton("Apply mixer edit")
        self.note = QLabel("Choose a track or bus. Apply changes before switching. Render again to hear edits.")
        self.note.setWordWrap(True)
        form = QFormLayout()
        for title, field in (("Strip", self.target), ("Bus name", self.name), ("Output", self.output),
                             ("Gain", self.gain), ("Balance (L −1 to R +1)", self.balance),
                             ("", self.mute), ("", self.solo),
                             ("Gain automation (tick, dB offset)", self.automation)):
            form.addRow(title, field)
        row = QHBoxLayout()
        row.addWidget(self.add_bus)
        row.addWidget(self.remove_bus)
        row.addStretch()
        row.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.note)
        layout.addLayout(form)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.target.currentIndexChanged.connect(self.load_strip)
        self.apply_button.clicked.connect(self.apply_edit)
        self.add_bus.clicked.connect(self.create_bus)
        self.remove_bus.clicked.connect(self.delete_bus)
        self.refill()

    def refill(self, select=None):
        project = self.current_project()
        select = select or self.target.currentData()
        self.target.blockSignals(True)
        self.target.clear()
        for track in project.tracks:
            self.target.addItem(f"Track: {track.name}", ("track", track.id))
        for bus in mix_buses(project).values():
            self.target.addItem(f"Bus: {bus.name}", ("bus", bus.id))
        index = next((i for i in range(self.target.count()) if self.target.itemData(i) == select), 0)
        self.target.setCurrentIndex(index)
        self.target.blockSignals(False)
        self.load_strip()

    def load_strip(self):
        project = self.current_project()
        buses = mix_buses(project)
        target = self.target.currentData()
        kind, identifier = target if target else (None, None)
        self.output.clear()
        self.output.addItem("Stereo master", None)
        for bus in buses.values():
            self.output.addItem(bus.name, bus.id)
        self.apply_button.setEnabled(bool(target))
        self.automation.setEnabled(bool(target))
        self.gain.setEnabled(bool(target))
        self.mute.setEnabled(bool(target))
        self.remove_bus.setEnabled(kind == "bus")
        self.name.setEnabled(kind == "bus")
        self.output.setEnabled(kind == "track")
        self.solo.setEnabled(kind == "track")
        self.balance.setEnabled(kind in ("track", "bus"))
        self.name.clear()
        self.gain.setValue(0)
        self.balance.setValue(0)
        self.mute.setChecked(False)
        self.solo.setChecked(False)
        points = ()
        self.initial_gain = 0.0
        self.initial_balance = 0.0
        if kind == "track":
            track = next(track for track in project.tracks if track.id == identifier)
            strip = StereoStrip.from_track(track)
            mix = mixer_settings(track)
            self.output.setCurrentIndex(max(0, self.output.findData(strip.bus_id)))
            self.initial_balance = strip.balance
            self.initial_gain = mix["gain_db"]
            self.balance.setValue(strip.balance)
            self.gain.setValue(mix["gain_db"])
            self.mute.setChecked(mix["mute"])
            self.solo.setChecked(mix["solo"])
            points = strip.keyframes
        elif kind == "bus":
            bus = buses[identifier]
            self.name.setText(bus.name)
            self.initial_gain = bus.gain_db
            self.gain.setValue(bus.gain_db)
            self.initial_balance = bus.balance
            self.balance.setValue(bus.balance)
            self.mute.setChecked(bus.mute)
            points = bus.keyframes
        self.automation.setPlainText("\n".join(f"{point.tick} {point.gain_db!r}" for point in points))
        self.shown_gain = self.gain.value()
        self.shown_balance = self.balance.value()

    def submit(self, command, select=None):
        try:
            project = self.current_project()
            if self.edit(command, project.revision):
                self.refill(select)
                self.note.setText("Mixer updated. Render again to hear it; undo is available.")
        except (TypeError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "Offline stereo mixer", str(error))

    def create_bus(self):
        from uuid import uuid4

        title, ok = QInputDialog.getText(self, "New stereo bus", "Bus name:")
        if ok:
            identifier = str(uuid4())
            self.submit({"type": "add_mix_bus", "name": title, "bus_id": identifier},
                        ("bus", identifier))

    def delete_bus(self):
        target = self.target.currentData()
        if target and target[0] == "bus":
            self.submit({"type": "remove_mix_bus", "bus_id": target[1]})

    def apply_edit(self):
        target = self.target.currentData()
        if not target:
            return
        kind, identifier = target
        try:
            points = gain_points(self.automation.toPlainText())
        except ValueError as error:
            QMessageBox.warning(self, "Gain automation", str(error))
            return
        gain = self.initial_gain if self.gain.value() == self.shown_gain else self.gain.value()
        balance = (self.initial_balance if self.balance.value() == self.shown_balance
                   else self.balance.value())
        values = {"gain_db": gain, "mute": self.mute.isChecked()}
        if kind == "track":
            self.submit({"type": "set_track_strip", "track_id": identifier,
                         "levels": {**values, "solo": self.solo.isChecked()},
                         "strip": {"bus_id": self.output.currentData(), "balance": balance,
                                   "keyframes": points}})
        else:
            self.submit({"type": "set_mix_bus", "bus_id": identifier,
                         "changes": {**values, "name": self.name.text(), "balance": balance, "keyframes": points}})
