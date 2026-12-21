"""Native inspector for named arrangement sections; drawing uses the shared timeline."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox,
    QPushButton,
    QSpinBox, QVBoxLayout,
)

from tunemoves.core.insert_bars import MAX_BARS, plan_insert_bars, plan_remove_bars
from tunemoves.core.meter import MeterMap
from tunemoves.core.section_clear import plan_section_clear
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
        self.include_controls = QCheckBox("Transfer MIDI controller gestures when copying or moving")
        self.include_controls.setToolTip(
            "Selected 7-bit controls, pitch bend and channel pressure must have matching explicit entry "
            "values and return to those values within the source. Shared or unsupported controls are rejected."
        )
        form.addRow(self.include_controls)
        self.retime_automation = QCheckBox("Retime mix and spatial automation when inserting or removing bars")
        self.retime_automation.setToolTip("Insert a hold at an authored point or flat span; remove only a flat span.")
        form.addRow(self.retime_automation)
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
        self.clear_media = QPushButton("Clear contents…")
        self.clear_media.clicked.connect(self.clear_contents)
        self.gap = QPushButton("Insert empty bars...")
        self.gap.clicked.connect(self.insert_gap)
        self.remove_gap = QPushButton("Remove empty bars...")
        self.remove_gap.clicked.connect(self.close_gap)
        close = QPushButton("Done")
        close.clicked.connect(self.accept)
        for button in (self.new, self.save, self.remove, close):
            buttons.addWidget(button)
        media = QHBoxLayout()
        outer.addLayout(media)
        for button in (self.copy, self.move, self.clear_media, self.gap, self.remove_gap):
            media.addWidget(button)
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
        self.clear_media.setEnabled(item is not None)
        self.include_controls.setEnabled(item is not None)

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
        controls = self.include_controls.isChecked()
        scope = "including eligible MIDI controller gestures" if controls else "MIDI notes and audio clips only"
        position, accepted = QInputDialog.getInt(
            self, f"{action} section contents",
            f"Start tick in an empty destination ({scope}):",
            min(append, last_start), 0, last_start)
        if not accepted:
            return
        command = {"type": "move_section_contents" if move else "duplicate_section",
                   "section_id": source.id, "start_tick": position, "include_controls": controls}
        if not move:
            name, accepted = QInputDialog.getText(
                self, "Name the copied section", "New section name:", text=f"{source.name[:75]} copy")
            if not accepted:
                return
            command["name"] = name.strip()
        if self.apply(command, project.revision):
            selected = next(row.id for row in sections(self.current()) if row.start_tick == position)
            self.refresh(selected)
            if controls:
                self.status.setText(f"{'Moved' if move else 'Copied'} section contents, with eligible MIDI controls "
                                    "where present. Undo is available.")
            elif move:
                self.status.setText("Moved the section, notes and clips. Other content is unchanged. Undo is available.")
            else:
                self.status.setText("Copied notes and audio clips. Source and timing maps are unchanged. Undo is available.")

    def clear_contents(self):
        if self.identity is None:
            return
        project = self.current()
        try:
            plan = plan_section_clear(project, self.identity)
        except ValueError as error:
            self.status.setText(str(error))
            return
        summary = plan.to_dict()
        review = QMessageBox(self)
        review.setWindowTitle("Clear section contents")
        review.setTextFormat(Qt.TextFormat.PlainText)
        review.setText(f"Clear {summary['notes']} MIDI notes and {summary['clips']} audio clips "
                       f"from {plan.section.name}?")
        review.setInformativeText("Source WAVs, other MIDI messages, and automation are untouched. Undo is available.")
        review.setDetailedText("\n".join(
            f"{row['track_name'] or 'Untitled track'}: {row['notes']} notes, {row['clips']} clips, "
            f"{row['crossfades']} crossfades"
            for row in summary["tracks"]
        ))
        keep = review.addButton("Clear, keep marker", QMessageBox.ButtonRole.DestructiveRole)
        remove = review.addButton("Clear and remove marker", QMessageBox.ButtonRole.DestructiveRole)
        cancel = review.addButton(QMessageBox.StandardButton.Cancel)
        review.setDefaultButton(cancel)
        review.setEscapeButton(cancel)
        review.exec()
        picked = review.clickedButton()
        if picked not in (keep, remove):
            return
        command = {"type": "clear_section_contents", "section_id": plan.section.id, "remove_marker": picked is remove}
        if self.apply(command, project.revision):
            self.refresh(plan.section.id if picked is keep else None)
            self.status.setText("Section contents cleared. No source files were changed. Undo is available.")

    def insert_gap(self):
        self.edit_gap(removing=False)

    def close_gap(self):
        self.edit_gap(removing=True)

    def edit_gap(self, *, removing):
        project = self.current()
        title = "Remove empty bars" if removing else "Insert empty bars"
        default = MeterMap(project.meter_changes, project.ticks_per_beat).position(self.start.value()).bar
        bar, ok = QInputDialog.getInt(
            self, title, "First empty bar to remove:" if removing else "Before bar (first bar is 1):",
            min(default, MAX_TICK), 1, MAX_TICK)
        if not ok:
            return
        count, ok = QInputDialog.getInt(self, title, "Number of bars:", 1, 1, MAX_BARS)
        if not ok:
            return
        retime = self.retime_automation.isChecked()
        try:
            plan = (plan_remove_bars if removing else plan_insert_bars)(
                project, bar, count, retime_automation=retime)
        except ValueError as error:
            self.status.setText(str(error))
            return
        summary = plan.to_dict()
        review = QMessageBox(self)
        review.setWindowTitle(title)
        review.setTextFormat(Qt.TextFormat.PlainText)
        review.setText(f"Remove {count} empty bar(s) from bar {bar}?" if removing
                       else f"Insert {count} empty bar(s) before bar {bar}, at tick {plan.first}?")
        motion = "moves earlier to close" if removing else "shifts to make room for"
        review.setInformativeText(
            f"All later material {motion} ticks [{plan.first}, {plan.last}). "
            f"{summary['sections']} section marker(s) will move. Source media will not change."
        )
        if plan.report_meter:
            review.setInformativeText(review.informativeText() + f" Selected bars use {plan.meter_label}.")
        details = [
            f"{row['name'] or 'Untitled track'}: {row['midi_events']} MIDI events, {row['audio_clips']} audio clips"
            for row in summary["tracks"]
        ]
        if plan.curves:
            effect = "Close a flat automation span" if removing else "Hold the automation value through the gap"
            details.extend([effect + ":", *(curve.label for curve in plan.curves)])
            review.setInformativeText(review.informativeText() + f" {effect} on {len(plan.curves)} curve(s).")
        review.setDetailedText("\n".join(details))
        review.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        review.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if review.exec() != QMessageBox.StandardButton.Ok:
            return
        command = {"type": "remove_empty_bars" if removing else "insert_bars",
                   "first_bar" if removing else "before_bar": bar, "bars": count,
                   "retime_automation": retime}
        if self.apply(command, plan.revision):
            self.refresh(self.identity)
            action = "removed" if removing else "inserted"
            self.status.setText(f"Empty bars {action}. No source files changed. Undo is available.")

    def delete(self):
        if self.identity is not None and self.apply({"type": "remove_section", "section_id": self.identity},
                                                    self.current().revision):
            self.refresh()
            self.status.setText("Section removed. The notes and audio were untouched.")
