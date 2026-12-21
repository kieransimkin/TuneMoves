"""Native editor for an ordered, explicitly applied track or bus rack."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QListWidget, QPushButton, QVBoxLayout,
)

from tunemoves.core.inserts import KINDS, MAX_INSERTS, Insert

LABELS = {"gain": "Utility gain", "lowpass": "Low-pass filter",
          "highpass": "High-pass filter", "delay": "Stereo delay",
          "compressor": "Stereo compressor", "limiter": "Sample-peak limiter"}
FIELDS = {"db": "Gain (dB)", "hz": "Cutoff (Hz)", "ms": "Time (ms)",
          "feedback": "Feedback (-0.90 to 0.90)", "wet": "Wet proportion (0 to 1)",
          "threshold_db": "Threshold (dBFS)", "ratio": "Ratio (x:1)", "attack_ms": "Attack (ms)",
          "release_ms": "Release (ms)", "knee_db": "Knee (dB)", "makeup_db": "Makeup (dB)",
          "ceiling_db": "Sample-peak ceiling (dBFS)"}


class InsertDialog(QDialog):
    def __init__(self, parent, name, items):
        super().__init__(parent)
        self.setWindowTitle(f"Stereo inserts: {name}")
        self.resize(625, 560)
        self.items = [item.to_dict() for item in items]
        self.result_items = None
        self.controls = {}
        outer = QVBoxLayout(self)
        self.list = QListWidget()
        outer.addWidget(self.list)
        edit_buttons = QHBoxLayout()
        outer.addLayout(edit_buttons)
        for label, action in (("New insert", self.new), ("Move up", lambda: self.move(-1)),
                              ("Move down", lambda: self.move(1)), ("Remove", self.remove)):
            button = QPushButton(label)
            button.clicked.connect(action)
            edit_buttons.addWidget(button)
        form = QFormLayout()
        outer.addLayout(form)
        self.kind = QComboBox()
        for kind, label in LABELS.items():
            self.kind.addItem(label, kind)
        form.addRow("Effect", self.kind)
        self.enabled = QCheckBox("Enabled (untick to bypass)")
        form.addRow(self.enabled)
        self.enabled.setChecked(True)
        self.parameters = QFormLayout()
        form.addRow(self.parameters)
        self.commit = QPushButton("Add insert")
        self.commit.clicked.connect(self.put)
        form.addRow(self.commit)
        self.message = QLabel("Order is top to bottom. Inserts process before the fader, during stereo rendering.")
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        actions = QHBoxLayout()
        outer.addLayout(actions)
        apply = QPushButton("Apply rack")
        apply.clicked.connect(self.finish)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        actions.addWidget(apply)
        actions.addWidget(cancel)
        self.list.currentRowChanged.connect(self.select)
        self.kind.currentIndexChanged.connect(lambda _=None: self.settings({}))
        self.refresh(0 if self.items else -1)

    def refresh(self, index):
        self.list.blockSignals(True)
        self.list.clear()
        for item in self.items:
            settings = ", ".join(f"{key} {item[key]:g}" for key in KINDS[item["kind"]])
            bypass = " [bypassed]" if not item["enabled"] else ""
            self.list.addItem(f"{LABELS[item['kind']]}{bypass}: {settings}")
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.select(index)

    def select(self, index):
        item = self.items[index] if 0 <= index < len(self.items) else None
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(item["kind"] if item else "gain"))
        self.kind.blockSignals(False)
        self.enabled.setChecked(item["enabled"] if item else True)
        self.settings(item or {})
        self.commit.setText("Update insert" if item else "Add insert")

    def new(self):
        self.list.setCurrentRow(-1)
        self.select(-1)

    def settings(self, defaults):
        while self.parameters.rowCount():
            self.parameters.removeRow(0)
        self.controls.clear()
        for key, (minimum, maximum, value) in KINDS[self.kind.currentData()].items():
            box = QDoubleSpinBox(decimals=3, minimum=minimum, maximum=maximum)
            box.setValue(defaults.get(key, value))
            box.setSingleStep(0.05 if key in {"wet", "feedback"} else 1.0)
            self.parameters.addRow(FIELDS[key], box)
            self.controls[key] = box

    def row_values(self):
        return Insert.from_dict({"kind": self.kind.currentData(), "enabled": self.enabled.isChecked(),
                                 **{key: box.value() for key, box in self.controls.items()}}).to_dict()

    def put(self):
        index = self.list.currentRow()
        if index < 0 and len(self.items) >= MAX_INSERTS:
            self.message.setText("A rack can contain up to eight inserts.")
            return
        item = self.row_values()
        if index < 0:
            index = len(self.items)
            self.items.append(item)
        else:
            self.items[index] = item
        self.refresh(index)
        self.message.setText("Rack draft updated. Apply rack to save it in the score.")

    def move(self, direction):
        index = self.list.currentRow()
        target = index + direction
        if 0 <= index < len(self.items) and 0 <= target < len(self.items):
            self.items[index], self.items[target] = self.items[target], self.items[index]
            self.refresh(target)

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            del self.items[index]
            self.refresh(min(index, len(self.items) - 1))

    def finish(self):
        # A changed selected row is saved on Apply; a blank new row is never
        # silently added unless the user presses the explicit Add insert.
        index = self.list.currentRow()
        if index >= 0:
            self.items[index] = self.row_values()
        self.result_items = list(self.items)
        self.accept()
