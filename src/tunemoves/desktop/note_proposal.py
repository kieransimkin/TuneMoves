"""Native scope, before/after review and isolated audition-copy controls."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core import save_project
from tunemoves.core.arrangement import CLIPS
from tunemoves.core.freeze import FROZEN
from tunemoves.core.note_patch import (
    MAX_TICK, deterministic_proposal, make_context, preview, read_json,
)
from tunemoves.platform.files import write_json_atomic


def _note_text(note):
    if note is None:
        return "(none)"
    return (f"pitch {note['pitch']}, ticks {note['start_tick']}-{note['end_tick']}, "
            f"velocity {note['velocity']}, release {note['release_velocity']}")


class NoteProposalDialog(QDialog):
    def __init__(self, parent, project, can_apply):
        super().__init__(parent)
        self.setWindowTitle("Review MIDI note proposal")
        self.resize(720, 570)
        self.project, self.can_apply = project, can_apply
        self.reviewed = None
        self.command = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.track = QComboBox()
        for track in project.tracks:
            if CLIPS not in track.metadata and FROZEN not in track.metadata:
                self.track.addItem(track.name or "Untitled MIDI", track.id)
        self.channel = QSpinBox(minimum=1, maximum=16, value=1)
        self.start = QSpinBox(minimum=0, maximum=MAX_TICK - 1, value=0)
        self.end = QSpinBox(minimum=1, maximum=MAX_TICK,
                            value=min(MAX_TICK, max(project.midi_duration_ticks, 4 * project.ticks_per_beat)))
        for label, widget in (("MIDI track", self.track), ("MIDI channel (1-16)", self.channel),
                              ("Start tick", self.start), ("End tick (exclusive for note starts)", self.end)):
            form.addRow(label, widget)
        self.semitones = QSpinBox(minimum=-127, maximum=127, value=0)
        self.grid = QSpinBox(minimum=0, maximum=MAX_TICK, value=0)
        self.velocity = QSpinBox(minimum=-126, maximum=126, value=0)
        form.addRow("Local transpose (semitones)", self.semitones)
        form.addRow("Local quantize grid (ticks; 0 disables)", self.grid)
        form.addRow("Local velocity offset", self.velocity)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        for label, slot in (("Preview local changes", self.local_preview), ("Export note context...", self.export),
                            ("Copy model prompt", self.copy_prompt), ("Open proposal JSON...", self.load)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            buttons.addWidget(button)
            button.setEnabled(self.track.count() > 0)
        self.status = QLabel("Choose a MIDI region. Nothing is sent to a model or applied automatically."
                             if self.track.count() else "Add an editable MIDI track or thaw an existing track.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setPlaceholderText("The before-and-after note changes will appear here.")
        layout.addWidget(self.diff)
        action = QHBoxLayout()
        layout.addLayout(action)
        self.audition = QPushButton("Save audition project...")
        self.audition.clicked.connect(self.save_audition)
        self.apply = QPushButton("Apply reviewed notes")
        self.apply.clicked.connect(self.apply_reviewed)
        cancel = QPushButton("Close without applying")
        cancel.clicked.connect(self.reject)
        for button in (self.audition, self.apply, cancel):
            action.addWidget(button)
        for box in (self.channel, self.start, self.end, self.semitones, self.grid, self.velocity):
            box.valueChanged.connect(self.reset)
        self.track.currentIndexChanged.connect(self.reset)
        self.reset(self.status.text())

    def reset(self, status=None):
        self.reviewed = None
        self.diff.clear()
        self.apply.setEnabled(False)
        self.audition.setEnabled(False)
        self.status.setText(status if isinstance(status, str) else "Preview changes for this selection again.")

    def context(self):
        if self.track.currentData() is None:
            raise ValueError("Choose an editable MIDI track.")
        return make_context(self.project, self.track.currentData(), self.start.value(),
                            self.end.value(), self.channel.value() - 1)

    def show_proposal(self, context, proposal):
        result = preview(self.project, context, proposal)
        self.reviewed = result
        self.diff.setPlainText(chr(10).join(
            f"{row['op'].title()}: {_note_text(row['before'])} -> {_note_text(row['after'])}"
            for row in result.changes
        ))
        self.status.setText(f"{len(result.changes)} note changes. The original is unchanged until Apply.")
        self.apply.setEnabled(True)
        self.audition.setEnabled(True)

    def local_preview(self):
        self.reset()
        try:
            context = self.context()
            proposal = deterministic_proposal(context, transpose=self.semitones.value(),
                                               grid=self.grid.value(), velocity=self.velocity.value())
            self.show_proposal(context, proposal)
        except (OSError, ValueError, RuntimeError) as error:
            self.status.setText(str(error))

    def load(self):
        name, _ = QFileDialog.getOpenFileName(self, "Open a note proposal", "", "JSON (*.json)")
        if name:
            self.reset()
            try:
                self.show_proposal(self.context(), read_json(Path(name)))
            except (OSError, ValueError, RuntimeError) as error:
                self.status.setText(str(error))

    def copy_prompt(self):
        try:
            context = self.context()
            prompt = (
                "Return raw JSON only. Use schema tunemoves.note-proposal.v1, copy the pin verbatim, "
                "and provide an operations array (1-64). Available operations: "
                '{"op":"change","id":"existing note id","set":{"pitch":62}}, '
                '{"op":"remove","id":"existing note id"}, or '
                '{"op":"add","note":{"start_tick":0,"end_tick":240,"pitch":60,"velocity":96}}. '
                "Only pitch, start_tick, end_tick, velocity and release_velocity can change. "
                "Do not alter the channel. Keep notes within the selected tick range and target each "
                "existing note at most once. Follow the musical direction below.\n\n"
                "Musical direction: [replace with your request]\n\n"
                + json.dumps(context, indent=2)
            )
            QApplication.clipboard().setText(prompt)
            self.status.setText("Prompt copied locally. Nothing has been sent.")
        except (ValueError, RuntimeError) as error:
            self.status.setText(str(error))

    def export(self):
        try:
            value = self.context()
            name, _ = QFileDialog.getSaveFileName(self, "Export only this note context", "note-context.json",
                                                   "JSON (*.json)")
            if name:
                write_json_atomic(Path(name), value, overwrite=False)
                self.status.setText("Context saved locally. Share it yourself only if intended.")
        except (OSError, ValueError, RuntimeError) as error:
            self.status.setText(str(error))

    def save_audition(self):
        if self.reviewed is None:
            return
        name, _ = QFileDialog.getSaveFileName(self, "Save a separate audition project",
                                               "audition.tunemoves.json", "TuneMoves (*.tunemoves.json)")
        if not name:
            return
        try:
            candidate = replace(self.reviewed.candidate, id=str(uuid4()), revision=0)
            save_project(candidate, Path(name))
            self.status.setText("Audition copy saved. Open it and use Audio > Render for playback.")
        except (OSError, ValueError, RuntimeError) as error:
            self.status.setText(str(error))

    def apply_reviewed(self):
        if self.reviewed is None:
            return
        if not self.can_apply():
            self.reset("The score changed. Reopen the review and create a fresh proposal.")
            return
        self.command = self.reviewed.command
        self.accept()
