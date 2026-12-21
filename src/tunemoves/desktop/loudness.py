"""Display and optionally save a read-only WAV delivery report."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QLabel, QPlainTextEdit, QVBoxLayout,
)

from tunemoves.platform.files import write_json_atomic


class LoudnessDialog(QDialog):
    def __init__(self, parent, report):
        super().__init__(parent)
        self.report = report
        self.setWindowTitle("WAV loudness check")
        self.resize(700, 450)
        layout = QVBoxLayout(self)
        options = QFormLayout()
        self.use_target = QCheckBox("Compare against a loudness target")
        self.target = QDoubleSpinBox(decimals=2, minimum=-70, maximum=0, value=-14)
        self.target.setSuffix(" LUFS")
        self.use_ceiling = QCheckBox("Compare against a true-peak ceiling")
        self.ceiling = QDoubleSpinBox(decimals=2, minimum=-30, maximum=0, value=-1)
        self.ceiling.setSuffix(" dBTP")
        options.addRow(self.use_target, self.target)
        options.addRow(self.use_ceiling, self.ceiling)
        layout.addLayout(options)
        self.summary = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.summary, 1)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        save = buttons.addButton("Save JSON report", QDialogButtonBox.ButtonRole.ActionRole)
        save.clicked.connect(self.save_report)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for button in (self.use_target, self.use_ceiling):
            button.toggled.connect(self.refresh)
        for control in (self.target, self.ceiling):
            control.valueChanged.connect(self.refresh)
        self.refresh()

    def report_data(self):
        return self.report.to_dict(target_lufs=self.target.value() if self.use_target.isChecked() else None,
                                   ceiling_dbtp=self.ceiling.value() if self.use_ceiling.isChecked() else None)

    def refresh(self):
        self.target.setEnabled(self.use_target.isChecked())
        self.ceiling.setEnabled(self.use_ceiling.isChecked())
        comparison = self.report_data().get("comparison", {})
        lines = [self.report.display()]
        if "estimated_gain_to_target_db" in comparison:
            lines.append(f"Estimated linear gain to target: {comparison['estimated_gain_to_target_db']:+.2f} dB")
        if "estimated_peak_headroom_db" in comparison:
            lines.append(f"Current headroom to ceiling: {comparison['estimated_peak_headroom_db']:+.2f} dB")
        if comparison.get("gain_would_exceed_ceiling"):
            lines.append("Estimated gain-only change would exceed the selected true-peak ceiling.")
        self.summary.setPlainText((chr(10) * 2).join(lines))

    def save_report(self):
        suggested = Path(self.report.source).with_suffix(".loudness.json")
        name, _ = QFileDialog.getSaveFileName(self, "Save loudness report", str(suggested), "JSON (*.json)")
        if not name:
            return
        try:
            destination = Path(name)
            if destination.suffix.lower() != ".json":
                destination = destination.with_name(destination.name + ".json")
            write_json_atomic(destination, self.report_data(), overwrite=False)
        except (ValueError, OSError) as error:
            self.note.setText(f"Report not saved: {error}")
        else:
            self.note.setText(f"Saved {destination}")
