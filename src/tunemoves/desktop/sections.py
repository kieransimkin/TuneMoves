"""Native inspector for named arrangement sections; drawing uses the shared timeline."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QPushButton,
    QSpinBox, QVBoxLayout,
)

from tunemoves.core.sections import MAX_TICK, sections


class SectionDialog(QDialog):
    def __init__(self, parent, current, apply):
        super().__init__(parent)
        self.setWindowTitle("Arrangement sections")
        self.resize(600, 420)
        self.current, self.apply = current, apply
        self.rows = []
        self.identity = None
        outer = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.select)
        outer.addWidget(self.list)
        form = QFormLayout()
        outer.addLayout(form)
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.start = QSpinBox(minimum=0, maximum=MAX_TICK - 1)
        self.end = QSpinBox(minimum=1, maximum=MAX_TICK)
        form.addRow("Section name", self.name)
        form.addRow("Start tick", self.start)
        form.addRow("End tick (exclusive)", self.end)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        self.new = QPushButton("New section")
        self.new.clicked.connect(self.clear)
        self.save = QPushButton("Add section")
        self.save.clicked.connect(self.commit)
        self.remove = QPushButton("Remove section")
        self.remove.clicked.connect(self.delete)
        self.copy = QPushButton("Duplicate contents…")
        self.copy.clicked.connect(self.duplicate)
        self.move = QPushButton("Move contents…")
        self.move.clicked.connect(self.move_contents)
        close = QPushButton("Done")
        close.clicked.connect(self.accept)
        for button in (self.new, self.save, self.remove, self.copy, self.move, close):
            buttons.addWidget(button)
        self.status = QLabel("Sections follow the score tempo. Adding a section does not move any notes or audio.")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.refresh()

    def refresh(self, selected=None):
        self.rows = sections(self.current())
        self.list.blockSignals(True)
        self.list.clear()
        for item in self.rows:
            self.list.addItem(f"{item.name}   [{item.start_tick}, {item.end_tick})")
        index = next((i for i, item in enumerate(self.rows) if item.id == selected), -1)
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.select(index)

    def clear(self):
        self.list.setCurrentRow(-1)
        self.select(-1)
        self.name.setFocus()

    def select(self, index):
        item = self.rows[index] if 0 <= index < len(self.rows) else None
        self.identity = item.id if item else None
        project = self.current()
        start = item.start_tick if item else self.rows[-1].end_tick if self.rows else 0
        end = item.end_tick if item else min(MAX_TICK, start + 4 * project.ticks_per_beat)
        self.name.setText(item.name if item else "")
        self.start.setValue(start)
        self.end.setValue(end)
        self.save.setText("Update section" if item else "Add section")
        self.remove.setEnabled(item is not None)
        self.copy.setEnabled(item is not None)
        self.move.setEnabled(item is not None)

    def commit(self):
        project = self.current()
        start, end = self.start.value(), self.end.value()
        command = {"type": "set_section", "name": self.name.text().strip(),
                   "start_tick": start, "end_tick": end}
        if self.identity is not None:
            command["section_id"] = self.identity
        if self.apply(command, project.revision):
            selected = next((item.id for item in sections(self.current()) if item.start_tick == start), None)
            self.refresh(selected)
            self.status.setText("Section saved in the score. Undo is available.")

    def duplicate(self):
        self.transfer_contents(move=False)

    def move_contents(self):
        self.transfer_contents(move=True)

    def transfer_contents(self, *, move):
        project = self.current()
        source = next((row for row in sections(project) if row.id == self.identity), None)
        if source is None:
            return
        last_start = MAX_TICK - (source.end_tick - source.start_tick)
        append = max(project.duration_ticks, self.rows[-1].end_tick)
        action = "Move" if move else "Duplicate"
        position, accepted = QInputDialog.getInt(
            self, f"{action} section contents",
            "Start tick in an empty destination (MIDI notes and audio clips only):",
            min(append, last_start), 0, last_start)
        if not accepted:
            return
        command = {"type": "move_section_contents" if move else "duplicate_section",
                   "section_id": source.id, "start_tick": position}
        if not move:
            name, accepted = QInputDialog.getText(
                self, "Name the copied section", "New section name:", text=f"{source.name[:75]} copy")
            if not accepted:
                return
            command["name"] = name.strip()
        if self.apply(command, project.revision):
            selected = next(row.id for row in sections(self.current()) if row.start_tick == position)
            self.refresh(selected)
            if move:
                self.status.setText("Moved the section, notes and clips. Other content is unchanged. Undo is available.")
            else:
                self.status.setText("Copied notes and audio clips. Source and timing maps are unchanged. Undo is available.")

    def delete(self):
        if self.identity is not None and self.apply({"type": "remove_section", "section_id": self.identity},
                                                    self.current().revision):
            self.refresh()
            self.status.setText("Section removed. The notes and audio were untouched.")
