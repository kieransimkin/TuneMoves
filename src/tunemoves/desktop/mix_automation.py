"""Edit tick-anchored mix curves without rebuilding the underlying strip."""
from __future__ import annotations

import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from tunemoves.core.mix_routing import MAX_POINTS, StereoStrip, master_gain_points, mix_buses
from tunemoves.core.sections import sections
from tunemoves.integrations.mix_timeline import mix_curve_id


class MixAutomationDialog(QDialog):
    """One draft and one revision-guarded commit per curve."""

    def __init__(self, parent, current_project, edit, *, curve_id=None, tick=None, draft_value=None, transform=None):
        super().__init__(parent)
        self.current_project = current_project
        self.edit = edit
        self.setWindowTitle("Mix automation")
        self.resize(650, 460)
        self.target = QComboBox()
        self.table = QTableWidget(0, 3)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.section = QComboBox()
        self.add = QPushButton("Add point")
        self.at_section = QPushButton("Add at section start")
        self.remove = QPushButton("Remove selected")
        self.apply_button = QPushButton("Apply curve")
        self.reset = QPushButton("Discard draft")
        self.batch = QPushButton("Batch edit points…")
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        group = QHBoxLayout()
        for widget in (self.add, self.remove, self.section, self.at_section):
            group.addWidget(widget)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        actions.addButton(self.apply_button, QDialogButtonBox.ButtonRole.ApplyRole)
        actions.addButton(self.reset, QDialogButtonBox.ButtonRole.ResetRole)
        actions.addButton(self.batch, QDialogButtonBox.ButtonRole.ActionRole)
        actions.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (self.target, self.hint, self.table):
            layout.addWidget(widget)
        layout.addLayout(group)
        layout.addWidget(self.notice)
        layout.addWidget(actions)
        self.target.currentIndexChanged.connect(self.load_curve)
        self.table.itemChanged.connect(self.point_changed)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.add.clicked.connect(self.add_default)
        self.at_section.clicked.connect(self.add_section)
        self.remove.clicked.connect(self.remove_rows)
        self.apply_button.clicked.connect(self.apply_curve)
        self.reset.clicked.connect(self.load_curve)
        self.batch.clicked.connect(self.open_batch)
        project = self.current_project()
        buses = mix_buses(project)
        with QSignalBlocker(self.target):
            self.target.addItem("Master: gain", ("master", "gain", None, None))
            for track in project.tracks:
                for parameter in ("gain", "balance"):
                    self.target.addItem(f"Track: {track.name} · {parameter}", ("track", parameter, track.id, None))
                for send in StereoStrip.from_track(track).sends:
                    label = f"Send: {track.name} → {buses[send.bus_id].name}"
                    self.target.addItem(label, ("send", "gain", track.id, send.bus_id))
            for bus in buses.values():
                for parameter in ("gain", "balance"):
                    self.target.addItem(f"Bus: {bus.name} · {parameter}", ("bus", parameter, None, bus.id))
        for item in sections(project):
            self.section.addItem(item.name, item.start_tick)
        if curve_id is None:
            self.load_curve()
        else:
            self.reveal_point(curve_id, tick, draft_value=draft_value)
            if transform is not None:
                self.transform_point(*transform)

    def transform_point(self, operation, destination):
        row = self.table.currentRow()
        if row < 0:
            raise ValueError("The automation point is no longer selected.")
        old_tick = self.table.item(row, 0).text()
        if operation == "move":
            if any(self.table.item(index, 0).text() == str(destination)
                   for index in range(self.table.rowCount())):
                raise ValueError("That tick already has a point. Choose an empty tick to move it.")
            self.table.item(row, 0).setText(str(destination))
            self.notice.setText(f"Draft: move tick {old_tick} to {destination}. Apply to save the move.")
        elif operation == "remove":
            with QSignalBlocker(self.table):
                self.table.removeRow(row)
                if self.table.rowCount():
                    self.table.setCurrentCell(min(row, self.table.rowCount() - 1), 1)
            self.dirty_changed()
            self.notice.setText(f"Draft: remove tick {old_tick}. Apply to save the removal.")
        else:
            raise ValueError("Unknown automation point operation.")

    def reveal_point(self, curve_id, tick, *, draft_value=None):
        index = next((i for i in range(self.target.count())
                      if mix_curve_id(*self.target.itemData(i)) == curve_id), None)
        if index is None:
            raise ValueError("That automation curve is no longer in the project.")
        with QSignalBlocker(self.target):
            self.target.setCurrentIndex(index)
        self.load_curve()
        row = next((i for i in range(self.table.rowCount())
                    if self.table.item(i, 0).text() == str(tick)), None)
        if row is None:
            if draft_value is None:
                raise ValueError("That automation point is no longer in the project.")
            if self.table.rowCount() >= MAX_POINTS:
                raise ValueError("That automation curve already has the maximum number of points.")
            with QSignalBlocker(self.table):
                row = self.append_row(tick, draft_value)
            self.dirty_changed()
            self.notice.setText("Draft point added. Adjust its value or apply the curve to save it.")
        self.table.setCurrentCell(row, 1)
        self.table.scrollToItem(self.table.item(row, 1))
        self.table.setFocus()

    def load_curve(self):
        project = self.current_project()
        target = self.target.currentData()
        if target is None:
            return
        scope, parameter, track_id, bus_id = target
        self.revision = project.revision
        self.clock = project.tempo_map
        self.rate = project.sample_rate
        self.quarter = project.ticks_per_beat
        self.dirty = False
        is_gain = parameter == "gain"
        self.hint.setText(
            "Gain points are dB offsets from the fader (or export trim on the master)."
            if is_gain else "Balance points are absolute: left −1, centre 0, right +1."
        )
        labels = ["Tick", "Gain offset (dB)" if is_gain else "Balance", "Project time (s)"]
        if scope == "master":
            points = master_gain_points(project)
        elif scope == "bus":
            bus = mix_buses(project).get(bus_id)
            points = (bus.keyframes if is_gain else bus.balance_keyframes) if bus else ()
        else:
            track = next((item for item in project.tracks if item.id == track_id), None)
            strip = StereoStrip.from_track(track) if track else StereoStrip()
            if scope == "send":
                points = next((send.keyframes for send in strip.sends if send.bus_id == bus_id), ())
            else:
                points = strip.keyframes if is_gain else strip.balance_keyframes
        with QSignalBlocker(self.table):
            self.table.setHorizontalHeaderLabels(labels)
            self.table.setRowCount(0)
            for point in points:
                self.append_row(point.tick, point.gain_db if is_gain else point.balance)
        self.notice.clear()
        self.update_buttons()

    def append_row(self, tick, value):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(str(tick)))
        self.table.setItem(row, 1, QTableWidgetItem(str(value)))
        time = QTableWidgetItem()
        time.setFlags(time.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 2, time)
        self.update_time(row)
        return row

    @staticmethod
    def tick(text):
        try:
            value = int(text)
        except ValueError as error:
            raise ValueError("Enter a whole non-negative tick.") from error
        if not 0 <= value <= 2**53 - 1:
            raise ValueError("Tick is outside the supported range.")
        return value

    def update_time(self, row):
        position = self.table.item(row, 0)
        time = self.table.item(row, 2)
        if time is None:
            return
        try:
            tick = self.tick(position.text() if position else "")
            time.setText(f"{self.clock.to_samples(tick, self.rate) / self.rate:.3f}")
        except ValueError:
            time.setText("—")

    def dirty_changed(self):
        self.dirty = True
        self.notice.setText("Apply this curve or discard the draft before choosing another target.")
        self.update_buttons()

    def point_changed(self, item):
        if item.column() == 2:
            return
        with QSignalBlocker(self.table):
            self.update_time(item.row())
        self.dirty_changed()

    def update_buttons(self):
        self.target.setEnabled(not self.dirty)
        self.reset.setEnabled(self.dirty)
        self.apply_button.setEnabled(self.dirty)
        self.batch.setEnabled(not self.dirty and self.table.rowCount() > 0)
        has_room = self.table.rowCount() < MAX_POINTS
        self.add.setEnabled(has_room)
        self.at_section.setEnabled(has_room and self.section.count() > 0)
        self.remove.setEnabled(bool(self.table.selectedItems()))

    def add_point(self, tick):
        if self.table.rowCount() >= MAX_POINTS:
            return
        for row in range(self.table.rowCount()):
            try:
                if self.tick(self.table.item(row, 0).text()) == tick:
                    self.table.setCurrentCell(row, 1)
                    self.notice.setText("There is already a point at this tick.")
                    return
            except ValueError:
                continue
        with QSignalBlocker(self.table):
            row = self.append_row(tick, 0)
            self.table.setCurrentCell(row, 1)
        self.dirty_changed()

    def add_default(self):
        ticks = []
        for row in range(self.table.rowCount()):
            try:
                ticks.append(self.tick(self.table.item(row, 0).text()))
            except ValueError:
                continue
        self.add_point(min(max(ticks) + self.quarter, 2**53 - 1) if ticks else 0)

    def add_section(self):
        if self.section.currentData() is not None:
            self.add_point(self.section.currentData())

    def remove_rows(self):
        indices = {item.row() for item in self.table.selectedItems()}
        if indices:
            with QSignalBlocker(self.table):
                for row in sorted(indices, reverse=True):
                    self.table.removeRow(row)
            self.dirty_changed()

    def open_batch(self):
        from tunemoves.desktop.mix_batch import MixAutomationBatchDialog

        if not self.batch.isEnabled():
            return
        scope, parameter, track_id, bus_id = self.target.currentData()
        target = {"target": scope, "parameter": parameter}
        if track_id is not None:
            target["track_id"] = track_id
        if bus_id is not None:
            target["bus_id"] = bus_id
        try:
            dialog = MixAutomationBatchDialog(self, self.current_project, self.edit, target, self.target.currentText())
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.load_curve()
                self.notice.setText("Batch applied. Undo is available. Render again to hear the change.")
        except (ValueError, TypeError, RuntimeError) as error:
            self.notice.setText(str(error))

    def apply_curve(self):
        target = self.target.currentData()
        if target is None:
            return
        scope, parameter, track_id, bus_id = target
        command = {"type": "set_mix_automation", "target": scope, "parameter": parameter}
        if track_id:
            command["track_id"] = track_id
        if bus_id:
            command["bus_id"] = bus_id
        points = []
        low, high = (-96, 12) if parameter == "gain" else (-1, 1)
        try:
            for row in range(self.table.rowCount()):
                tick = self.tick(self.table.item(row, 0).text())
                value = float(self.table.item(row, 1).text())
                if not math.isfinite(value) or not low <= value <= high:
                    raise ValueError(f"Row {row + 1}: enter a finite value from {low} to {high}.")
                points.append({"tick": tick, "value": value})
            if len({point["tick"] for point in points}) != len(points):
                raise ValueError("Use only one point per tick.")
            command["points"] = sorted(points, key=lambda point: point["tick"])
            if self.edit(command, self.revision):
                self.load_curve()
                self.notice.setText("Curve applied. Undo is available. Render again to hear the change.")
        except (ValueError, RuntimeError, TypeError) as error:
            self.notice.setText(str(error))
