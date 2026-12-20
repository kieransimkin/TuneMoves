"""Native auxiliary sends editor. The score changes only on Apply."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QListWidget, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from tunemoves.core.mix_routing import AuxSend, MAX_SENDS

from .mixer import gain_points


class SendsDialog(QDialog):
    def __init__(self, parent, track, strip, buses):
        super().__init__(parent)
        self.resize(580, 500)
        self.setWindowTitle(f"Auxiliary sends: {track.name}")
        self.buses = {bus_id: bus.name for bus_id, bus in buses.items() if bus_id != strip.bus_id}
        self.items = [item.to_dict() for item in strip.sends]
        self.result_items = None
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        layout.addWidget(self.list)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.new_button = QPushButton("New send")
        self.new_button.clicked.connect(self.new)
        self.remove_button = QPushButton("Remove send")
        self.remove_button.clicked.connect(self.remove)
        tools.addWidget(self.new_button)
        tools.addWidget(self.remove_button)
        self.dest = QComboBox()
        for bus_id, name in self.buses.items():
            self.dest.addItem(name, bus_id)
        self.tap = QComboBox()
        self.tap.addItem("Post-fader and balance", "post")
        self.tap.addItem("Pre-fader and balance", "pre")
        self.level = QDoubleSpinBox(minimum=-96, maximum=12, decimals=3)
        self.level.setSuffix(" dB")
        self.enabled = QCheckBox("Send enabled")
        self.gain_points = QPlainTextEdit()
        self.gain_points.setPlaceholderText("0 -12\n480 0")
        self.gain_points.setTabChangesFocus(True)
        self.put_button = QPushButton("Add send")
        self.put_button.clicked.connect(self.put)
        form = QFormLayout()
        layout.addLayout(form)
        for label, field in (("Return bus", self.dest), ("Tap", self.tap), ("Send level", self.level),
                             ("", self.enabled), ("Automation (tick, dB offset)", self.gain_points),
                             ("", self.put_button)):
            form.addRow(label, field)
        self.message = QLabel("A send adds a parallel path; the main output is unchanged. "
                              "Both taps are after track inserts.")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        apply = QPushButton("Apply sends")
        apply.clicked.connect(self.finish)
        close = QPushButton("Cancel")
        close.clicked.connect(self.reject)
        actions.addWidget(apply)
        actions.addWidget(close)
        self.list.currentRowChanged.connect(self.select)
        self.refresh(0 if self.items else -1)

    def refresh(self, index):
        self.list.blockSignals(True)
        self.list.clear()
        for item in self.items:
            name = self.buses[item["bus_id"]]
            bypass = "" if item["enabled"] else " [disabled]"
            self.list.addItem(f"{name}: {item['gain_db']:g} dB, {item['tap']}-fader{bypass}")
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.select(index)

    def select(self, index):
        item = self.items[index] if 0 <= index < len(self.items) else None
        self.dest.setCurrentIndex(self.dest.findData(item["bus_id"]) if item else 0)
        self.tap.setCurrentIndex(self.tap.findData(item["tap"]) if item else 0)
        self.level.setValue(item["gain_db"] if item else -12)
        self.enabled.setChecked(item["enabled"] if item else True)
        self.gain_points.setPlainText(chr(10).join(
            f"{row['tick']} {row['gain_db']!r}" for row in (item["keyframes"] if item else [])
        ))
        self.remove_button.setEnabled(item is not None)
        self.put_button.setText("Update send" if item else "Add send")

    def new(self):
        self.list.setCurrentRow(-1)
        self.select(-1)
        used = {item["bus_id"] for item in self.items}
        for index in range(self.dest.count()):
            if self.dest.itemData(index) not in used:
                self.dest.setCurrentIndex(index)
                return

    def draft(self, index):
        item = AuxSend.from_dict({"bus_id": self.dest.currentData(), "tap": self.tap.currentData(),
                                  "gain_db": self.level.value(), "enabled": self.enabled.isChecked(),
                                  "keyframes": gain_points(self.gain_points.toPlainText())}).to_dict()
        if any(row["bus_id"] == item["bus_id"] for n, row in enumerate(self.items) if n != index):
            raise ValueError("There is already a send to that bus.")
        return item

    def put(self):
        index = self.list.currentRow()
        try:
            item = self.draft(index)
            if index < 0:
                if len(self.items) >= MAX_SENDS:
                    raise ValueError("Use at most eight auxiliary sends on a track.")
                index = len(self.items)
                self.items.append(item)
            else:
                self.items[index] = item
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.refresh(index)
        self.message.setText("Draft updated. Apply sends to commit the routing.")

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            del self.items[index]
            self.refresh(min(index, len(self.items) - 1))

    def finish(self):
        index = self.list.currentRow()
        if index >= 0:
            try:
                self.items[index] = self.draft(index)
            except ValueError as error:
                self.message.setText(str(error))
                return
        self.result_items = list(self.items)
        self.accept()
