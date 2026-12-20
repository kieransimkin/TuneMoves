"""Explicit phase selection for an estimated StemLab beat grid."""
from fractions import Fraction

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QSpinBox

from tunemoves.core.beat_grid import locked_clip
from tunemoves.core.meter import MeterMap
from tunemoves.desktop.beat_audition import BeatAuditionControls
from tunemoves.integrations.stemlab_beat_grid import preview_grid


class BeatGridDialog(QDialog):
    def __init__(self, parent, project, track_id, clip_id, evidence):
        super().__init__(parent)
        self.project = project
        self.track_id, self.clip_id, self.evidence = track_id, clip_id, evidence
        self.clip, self.asset = locked_clip(project, track_id, clip_id)
        self.command = None
        self.meter = MeterMap(project.meter_changes, project.ticks_per_beat)
        self.setWindowTitle("Review StemLab beat grid")
        self.resize(650, 320)
        layout = QFormLayout(self)
        notice = QLabel("Estimated beats, not verified downbeats. Match the first selected event to a "
                        "project quarter note. Applying replaces the project tempo map, not the meter. "
                        "Sample-locked audio stays put; beat-timed material follows the new map.")
        notice.setWordWrap(True)
        layout.addRow(notice)
        clip_label = QLabel(self.clip.label)
        clip_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addRow("Reference clip", clip_label)
        self.candidate = QComboBox()
        for index, candidate in enumerate(evidence.candidates):
            self.candidate.addItem(f"{index}: {candidate.label}")
        layout.addRow("Estimated grid", self.candidate)
        self.event = QSpinBox()
        self.quarter = QSpinBox()
        self.quarter.setRange(0, 1_000_000)
        layout.addRow("First source event (0-based)", self.event)
        layout.addRow("Project quarter index (0 is time zero)", self.quarter)
        self.meter_label = QLabel()
        layout.addRow("Score position", self.meter_label)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addRow(self.summary)
        self.audition = BeatAuditionControls(self, project, track_id, clip_id)
        layout.addRow(self.audition)
        self.finished.connect(self.audition.dispose)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setText("Apply tempo map")
        self.apply_button.setAutoDefault(False)
        buttons.accepted.connect(self.accept_review)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.candidate.currentIndexChanged.connect(self.select_candidate)
        self.event.valueChanged.connect(self.refresh)
        self.quarter.valueChanged.connect(self.refresh)
        self.select_candidate()

    def select_candidate(self):
        samples = self.evidence.candidates[self.candidate.currentIndex()].samples
        first = next((i for i, sample in enumerate(samples) if sample >= self.clip.source_start), 0)
        self.event.setRange(0, len(samples) - 1)
        self.event.setValue(first)
        seconds = self.clip.sample_anchor.seconds + Fraction(samples[first] - self.clip.source_start,
                                                             self.asset.sample_rate)
        suggested = round(self.project.tempo_map.to_tick(max(seconds, 0)) / self.project.ticks_per_beat)
        self.quarter.setValue(max(int(seconds > 0), suggested))
        self.refresh()

    def refresh(self):
        position = self.meter.position(self.quarter.value() * self.project.ticks_per_beat)
        extra = f" + {position.beat_fraction}" if position.beat_fraction else ""
        self.meter_label.setText(f"Bar {position.bar}, beat {position.beat}{extra} "
                                 f"({position.numerator}/{position.denominator})")
        self.command = None
        try:
            preview, self.command = preview_grid(self.project, self.track_id, self.clip_id, self.evidence,
                                                 self.candidate.currentIndex(), self.event.value(),
                                                 self.quarter.value(), fingerprint=False)
        except ValueError as error:
            self.summary.setText(str(error))
        else:
            lead = preview["lead_in_bpm"]
            lead_text = f" Lead-in: {lead:g} BPM." if lead is not None else ""
            self.summary.setText(
                f'{preview["beats"]} beats from {preview["first_project_seconds"]:.3f} s to '
                f'{preview["last_project_seconds"]:.3f} s, {preview["minimum_bpm"]:g} to '
                f'{preview["maximum_bpm"]:g} BPM.{lead_text} After the last event, the last tempo holds.'
            )
        self.apply_button.setEnabled(self.command is not None)
        samples = self.evidence.candidates[self.candidate.currentIndex()].samples
        sample = samples[self.event.value()] if self.event.value() < len(samples) else None
        if sample is not None and not self.clip.source_start <= sample < self.clip.source_end:
            sample = None
        self.audition.bind_selection(sample, self.command)

    def accept_review(self):
        if self.command is not None:
            self.accept()
