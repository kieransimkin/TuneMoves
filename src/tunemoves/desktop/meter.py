"""Stage an authored time-signature map and apply it as one score edit."""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox, QVBoxLayout)

from tunemoves.core.meter import MeterMap, authored_changes

MAX_AUTHORED_TICK = 2**53 - 1


class MeterDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.command = None
        self.ppq = project.ticks_per_beat
        self.original = [change.to_dict() for change in project.meter_changes]
        self.rows = [dict(row) for row in self.original]
        self.index = -1
        self.setWindowTitle("Time signatures")
        self.resize(560, 410)
        outer = QVBoxLayout(self)
        self.rows_view = QListWidget()
        self.rows_view.currentRowChanged.connect(self.select)
        outer.addWidget(self.rows_view)
        form = QFormLayout()
        self.tick = QLineEdit()
        self.tick.setMaxLength(16)
        self.num = QSpinBox(minimum=1, maximum=255)
        self.den = QComboBox()
        for denominator in (1, 2, 4, 8, 16, 32, 64, 128):
            self.den.addItem(str(denominator), denominator)
        form.addRow("Start tick", self.tick)
        self.groups = QLineEdit()
        self.groups.setMaxLength(1024)
        self.groups.setPlaceholderText("Optional, e.g. 2+2+3 for 7/8")
        form.addRow("Written units per bar", self.num)
        form.addRow("Beat unit (denominator)", self.den)
        form.addRow("Beat grouping", self.groups)
        outer.addLayout(form)
        actions = QHBoxLayout()
        for title, action in (("New change", self.clear_selection), ("Stage change", self.stage),
                              ("Remove change", self.remove)):
            button = QPushButton(title)
            button.setAutoDefault(False)
            button.clicked.connect(action)
            actions.addWidget(button)
            if title == "Remove change":
                self.remove_button = button
        outer.addLayout(actions)
        self.notice = QLabel("Each change begins a new bar. A partial preceding bar still counts. "
                             "Time signatures do not move notes or audio.")
        self.notice.setWordWrap(True)
        outer.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setText("Apply meter map")
        self.apply_button.setAutoDefault(False)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.refresh(0)

    def refresh(self, selection):
        meter = MeterMap(authored_changes(self.rows, self.ppq), self.ppq)
        self.rows_view.blockSignals(True)
        self.rows_view.clear()
        for bar, row in zip(meter.bars, self.rows):
            groups = row.get("groups")
            feel = f" ({'+'.join(map(str, groups))})" if groups else ""
            self.rows_view.addItem(f"Bar {bar}  |  {row['numerator']}/{row['denominator']}{feel}  |  Tick {row['tick']}")
        self.rows_view.setCurrentRow(selection)
        self.rows_view.blockSignals(False)
        self.select(selection)
        self.apply_button.setEnabled(self.rows != self.original)

    def select(self, index):
        self.index = index
        row = self.rows[index] if 0 <= index < len(self.rows) else None
        self.tick.setEnabled(index != 0)
        self.tick.setText(str(row["tick"]) if row else "")
        self.num.setValue(row["numerator"] if row else 4)
        self.den.setCurrentIndex(self.den.findData(row["denominator"] if row else 4))
        self.groups.setText("+".join(map(str, row.get("groups", []))) if row else "")
        self.remove_button.setEnabled(index > 0)

    def clear_selection(self):
        self.rows_view.setCurrentRow(-1)
        self.select(-1)
        self.tick.setFocus()

    def stage(self):
        raw = self.tick.text().strip()
        if not raw.isascii() or not raw.isdecimal() or int(raw) > MAX_AUTHORED_TICK:
            self.notice.setText(f"Enter a whole start tick from 0 to {MAX_AUTHORED_TICK}.")
            return
        tick = int(raw)
        rows = list(self.rows)
        row = dict(rows.pop(self.index)) if self.index >= 0 else {}
        if (self.index == 0 and tick != 0) or any(item["tick"] == tick for item in rows):
            self.notice.setText("Keep the first meter at tick 0 and use a unique tick for each change.")
            return
        row.update(tick=tick, numerator=self.num.value(), denominator=self.den.currentData())
        group_text = self.groups.text().strip()
        row.pop("groups", None)
        if group_text:
            parts = [part.strip() for part in group_text.split("+")]
            if any(not part.isascii() or not part.isdecimal() or len(part) > 3 for part in parts):
                self.notice.setText("Enter positive written-note counts joined by +, or leave grouping blank.")
                return
            row["groups"] = [int(part) for part in parts]
        rows.append(row)
        rows.sort(key=lambda item: item["tick"])
        try:
            self.rows = [change.to_dict() for change in authored_changes(rows, self.ppq)]
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.refresh(next(index for index, item in enumerate(self.rows) if item["tick"] == tick))
        self.notice.setText("Change staged. Apply meter map commits all staged changes as one undoable edit.")

    def remove(self):
        if self.index > 0:
            self.rows.pop(self.index)
            self.refresh(0)
            self.notice.setText("Removal staged. Apply meter map commits the changes.")

    def apply(self):
        if self.rows != self.original:
            self.command = {"type": "set_meter_map", "changes": self.rows}
            self.accept()
