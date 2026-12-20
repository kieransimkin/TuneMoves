"""Explicit phase selection for an estimated StemLab beat grid."""
from fractions import Fraction

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QSpinBox

from tunemoves.core.beat_grid import locked_clip
from tunemoves.core.downbeats import MAX_BAR
from tunemoves.core.meter import MeterMap
from tunemoves.desktop.beat_audition import BeatAuditionControls
from tunemoves.integrations.stemlab_beat_grid import candidate_anchors, preview_grid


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
                        "project quarter note or score bar. Meter changes only if you explicitly replace it. "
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
        self.bar_mode = QCheckBox("Place a reported downbeat at a score bar")
        self.downbeat = QComboBox()
        self.bar = QSpinBox(minimum=1, maximum=MAX_BAR)
        self.notated_beats = QCheckBox("Fit the score’s notated beat units instead of quarters")
        self.grouped_beats = QCheckBox("Use authored beat groups")
        self.suggest_meter = QCheckBox("Suggest time signatures from downbeats")
        self.allow_meter_changes = QCheckBox("Allow sustained time-signature changes")
        self.meter_segments = QPlainTextEdit(readOnly=True)
        self.meter_segments.setMaximumHeight(100)
        self.detector_unit = QComboBox()
        self.detector_unit.addItem("Choose the detector beat unit", None)
        for label, unit in (("Half note", 2), ("Quarter note", 4), ("Eighth note", 8), ("Sixteenth note", 16)):
            self.detector_unit.addItem(label, unit)
        self.layout_form = layout
        layout.addRow(self.bar_mode)
        layout.addRow("Estimated downbeat", self.downbeat)
        layout.addRow("Score bar (1-based)", self.bar)
        layout.addRow(self.notated_beats)
        layout.addRow(self.grouped_beats)
        layout.addRow(self.suggest_meter)
        layout.addRow("Detector beat unit", self.detector_unit)
        layout.addRow(self.allow_meter_changes)
        layout.addRow("Proposed signatures", self.meter_segments)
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
        self.bar_mode.toggled.connect(self.switch_anchor_mode)
        self.downbeat.currentIndexChanged.connect(self.refresh)
        self.bar.valueChanged.connect(self.refresh)
        self.notated_beats.toggled.connect(self.change_beat_unit)
        self.grouped_beats.toggled.connect(self.change_beat_unit)
        self.suggest_meter.toggled.connect(self.change_meter_suggestion)
        self.detector_unit.currentIndexChanged.connect(self.refresh)
        self.allow_meter_changes.toggled.connect(self.refresh)
        self.select_candidate()

    def select_candidate(self):
        candidate = self.evidence.candidates[self.candidate.currentIndex()]
        samples = candidate.samples
        self.downbeat.blockSignals(True)
        self.downbeat.clear()
        anchors = candidate_anchors(self.clip, self.asset, candidate)
        for index, sample in anchors.items():
            self.downbeat.addItem(f"Source event {index} at {sample / self.asset.sample_rate:.3f} s", index)
        self.downbeat.blockSignals(False)
        self.bar_mode.setEnabled(bool(anchors))
        self.bar_mode.setToolTip("" if anchors else "This grid has no usable source-bound downbeat estimates.")
        if not anchors:
            self.bar_mode.setChecked(False)
        first = next((i for i, sample in enumerate(samples) if sample >= self.clip.source_start), 0)
        self.event.setRange(0, len(samples) - 1)
        self.event.setValue(first)
        seconds = self.clip.sample_anchor.seconds + Fraction(samples[first] - self.clip.source_start,
                                                             self.asset.sample_rate)
        suggested = round(self.project.tempo_map.to_tick(max(seconds, 0)) / self.project.ticks_per_beat)
        self.quarter.setValue(max(int(seconds > 0), suggested))
        self.switch_anchor_mode()

    def switch_anchor_mode(self):
        active = self.bar_mode.isChecked()
        self.event.setEnabled(not active)
        self.quarter.setEnabled(not active)
        self.layout_form.setRowVisible(self.downbeat, active)
        self.layout_form.setRowVisible(self.bar, active)
        self.layout_form.setRowVisible(self.notated_beats, active)
        self.layout_form.setRowVisible(self.suggest_meter, active)
        self.layout_form.setRowVisible(self.detector_unit, active and self.suggest_meter.isChecked())
        self.notated_beats.setEnabled(not (active and self.suggest_meter.isChecked()))
        if active and (self.notated_beats.isChecked() or self.suggest_meter.isChecked()):
            self.audition.meter_clicks.setChecked(True)
        if active and self.downbeat.currentData() is not None:
            samples = self.evidence.candidates[self.candidate.currentIndex()].samples
            seconds = self.clip.sample_anchor.seconds + Fraction(
                samples[self.downbeat.currentData()] - self.clip.source_start, self.asset.sample_rate)
            tick = self.project.tempo_map.tick_fraction(seconds)
            guess = self.meter.position(tick).bar
            self.bar.setValue(max(2 if seconds > 0 else 1, guess))
        self.change_beat_unit(False)

    def change_beat_unit(self, _enabled):
        if self.bar_mode.isChecked() and self.notated_beats.isChecked() and not self.suggest_meter.isChecked():
            self.audition.meter_clicks.setChecked(True)
            self.audition.grouped_clicks.setChecked(self.grouped_beats.isChecked())
        else:
            self.audition.grouped_clicks.setChecked(False)
        self.refresh()

    def change_meter_suggestion(self, enabled):
        active = self.bar_mode.isChecked() and enabled
        self.layout_form.setRowVisible(self.detector_unit, active)
        self.notated_beats.setEnabled(not active)
        if active:
            self.audition.meter_clicks.setChecked(True)
        self.change_beat_unit(False)

    def refresh(self):
        active = self.bar_mode.isChecked()
        suggesting = active and self.suggest_meter.isChecked()
        self.apply_button.setText("Apply tempo and replace meter" if suggesting else "Apply tempo map")
        using_meter = active and not suggesting and self.notated_beats.isChecked()
        grouped = using_meter and self.grouped_beats.isChecked()
        self.layout_form.setRowVisible(self.grouped_beats, using_meter)
        self.layout_form.setRowVisible(self.allow_meter_changes, suggesting)
        self.layout_form.setRowVisible(self.meter_segments, False)
        tick = self.meter.bar_start(self.bar.value()) if active else self.quarter.value() * self.project.ticks_per_beat
        position = self.meter.position(tick)
        extra = f" + {position.beat_fraction}" if position.beat_fraction else ""
        self.meter_label.setText(f"Bar {position.bar}, beat {position.beat}{extra} "
                                 f"({position.numerator}/{position.denominator})")
        self.command = None
        source_index = self.downbeat.currentData() if active else self.event.value()
        try:
            if source_index is None:
                raise ValueError("Select a downbeat estimate first.")
            unit = self.detector_unit.currentData() if suggesting else None
            if suggesting and unit is None:
                raise ValueError("Choose which written note each detector beat represents.")
            preview, self.command = preview_grid(self.project, self.track_id, self.clip_id, self.evidence,
                                                 self.candidate.currentIndex(), source_index,
                                                 None if active else self.quarter.value(), fingerprint=False,
                                                 project_bar=self.bar.value() if active else None,
                                                 notated_beats=using_meter and not grouped,
                                                 grouped_beats=grouped,
                                                 suggest_meter_unit=unit,
                                                 allow_meter_changes=suggesting and self.allow_meter_changes.isChecked())
        except ValueError as error:
            if suggesting:
                self.meter_label.setText("No reviewed meter suggestion yet")
            self.summary.setText(str(error))
        else:
            lead = preview["lead_in_bpm"]
            lead_text = f" Lead-in: {lead:g} BPM." if lead is not None else ""
            downbeats = preview.get("downbeat_review")
            review_text = ""
            if downbeats:
                review_text = (f' {downbeats["aligned_bar_starts"]}/{downbeats["reported_downbeats"]} reported '
                               f'downbeats align; {downbeats["off_bar_estimates"]} off-bar, '
                               f'{downbeats["unmatched_estimates"]} unmatched, '
                               f'{downbeats["authored_bar_starts_without_match"]} bar starts without a match.')
            unit = {"notated": "notated beats", "grouped": "beat groups"}.get(preview.get("beat_unit"), "beats")
            suggestion = preview.get("meter_suggestion")
            meter_text = ""
            if suggestion:
                segments = suggestion.get("segments")
                first = segments[0] if segments else suggestion
                signature = f'{first["numerator"]}/{first["denominator"]}'
                self.meter_label.setText(f"Bar {self.bar.value()}, beat 1 (suggested {signature})")
                if segments:
                    self.meter_segments.setPlainText("\n".join(
                        f'Bar {row["start_bar"]}: {row["numerator"]}/{row["denominator"]}, '
                        f'{row["complete_groups"]} complete observed bars'
                        for row in segments
                    ))
                    self.layout_form.setRowVisible(self.meter_segments, True)
                    meter_text = (f'{len(segments)} meter runs from {suggestion["complete_groups"]} complete groups. '
                                  'Applying replaces the entire current meter map. ')
                else:
                    meter_text = (f'Suggested {signature} from {suggestion["complete_groups"]} complete groups. '
                                  'Applying replaces the entire current meter map. ')
            self.summary.setText(
                meter_text +
                f'{preview["beats"]} {unit} from {preview["first_project_seconds"]:.3f} s to '
                f'{preview["last_project_seconds"]:.3f} s, {preview["minimum_bpm"]:g} to '
                f'{preview["maximum_bpm"]:g} BPM.{lead_text} After the last event, the last tempo holds.{review_text}'
            )
        self.apply_button.setEnabled(self.command is not None)
        samples = self.evidence.candidates[self.candidate.currentIndex()].samples
        sample = samples[source_index] if source_index is not None and source_index < len(samples) else None
        if sample is not None and not self.clip.source_start <= sample < self.clip.source_end:
            sample = None
        self.audition.bind_selection(sample, self.command)

    def accept_review(self):
        if self.command is not None:
            self.accept()
