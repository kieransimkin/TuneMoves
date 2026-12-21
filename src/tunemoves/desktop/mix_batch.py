"""Native preview and one-transaction batch editing of an existing mix curve."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from tunemoves.core.mix_batch import curve_points, plan_automation_batch
from tunemoves.core.sections import sections

MAX_PREVIEW_ROWS = 512


class MixAutomationBatchDialog(QDialog):
    def __init__(self, parent, current_project, apply, target, title):
        super().__init__(parent)
        self.current_project, self.apply, self.target = current_project, apply, dict(target)
        self.setWindowTitle("Batch edit automation points")
        self.resize(670, 455)
        self.prepared = None
        self.operation = QComboBox()
        self.operation.addItem("Adjust ticks and values", "adjust")
        self.operation.addItem("Remove points", "remove")
        project = self.current_project()
        points = curve_points(project, self.target["target"], self.target["parameter"],
                              **{key: value for key, value in self.target.items() if key.endswith("_id")})
        first, last = (points[0].tick, points[-1].tick + 1) if points else (0, 1)
        self.first = QLineEdit(str(first))
        self.end = QLineEdit(str(last))
        self.shift = QLineEdit("0")
        self.level = QLineEdit("0")
        self.sections = QComboBox()
        self.sections.addItem("Manual range", None)
        for section in sections(project):
            self.sections.addItem(section.name, (section.start_tick, section.end_tick))
        self.section_notice = QLabel()
        self.section_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.rows = QTableWidget(0, 4)
        self.rows.setHorizontalHeaderLabels(["Before tick", "Before value", "After tick", "After value"])
        self.rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview = QPushButton("Preview changes")
        self.apply_button = QPushButton("Apply batch")
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.preview, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.ButtonRole.ApplyRole)
        buttons.rejected.connect(self.reject)
        header = QLabel(title)
        header.setTextFormat(Qt.TextFormat.PlainText)
        form = QFormLayout()
        form.addRow("Fill range from section", self.sections)
        form.addRow("Start tick (inclusive)", self.first)
        form.addRow("End tick (exclusive)", self.end)
        form.addRow("Operation", self.operation)
        form.addRow("Tick shift (+/−)", self.shift)
        form.addRow("Level offset (dB)" if target["parameter"] == "gain" else "Balance offset (+/−)", self.level)
        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addLayout(form)
        layout.addWidget(self.section_notice)
        layout.addWidget(self.rows)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.sections.currentIndexChanged.connect(self.use_section)
        self.operation.currentIndexChanged.connect(self.reset_preview)
        for field in (self.first, self.end, self.shift, self.level):
            field.textChanged.connect(self.reset_preview)
        self.preview.clicked.connect(self.preview_changes)
        self.apply_button.clicked.connect(self.apply_preview)
        self.reset_preview()

    def use_section(self):
        span = self.sections.currentData()
        if span is not None:
            self.first.setText(str(span[0]))
            self.end.setText(str(span[1]))
        self.reset_preview()

    def reset_preview(self):
        self.prepared = None
        self.rows.setRowCount(0)
        self.apply_button.setEnabled(False)
        adjust = self.operation.currentData() == "adjust"
        self.shift.setEnabled(adjust)
        self.level.setEnabled(adjust)
        self.section_notice.setText(f"Selected ticks [{self.first.text()}, {self.end.text()}) · end excluded")
        self.status.setText("Preview before applying. Other points and mixer settings stay unchanged.")

    @staticmethod
    def whole(field, name):
        try:
            return int(field.text().strip())
        except ValueError as error:
            raise ValueError(f"{name} must be a whole tick.") from error

    def preview_changes(self):
        self.reset_preview()
        try:
            command = {"type": "batch_mix_automation", **self.target,
                       "start_tick": self.whole(self.first, "Start"),
                       "end_tick": self.whole(self.end, "End"),
                       "operation": self.operation.currentData()}
            if command["operation"] == "adjust":
                command["tick_delta"] = self.whole(self.shift, "Tick shift")
                try:
                    command["value_delta"] = float(self.level.text().strip())
                except ValueError as error:
                    raise ValueError("Level offset must be a finite number.") from error
            plan = plan_automation_batch(self.current_project(), command)
        except ValueError as error:
            self.status.setText(str(error))
            return
        displayed = plan.changes[:MAX_PREVIEW_ROWS]
        self.rows.setRowCount(len(displayed))
        for index, change in enumerate(displayed):
            cells = (change.before.tick, change.before.value,
                     change.after.tick if change.after else "Removed",
                     change.after.value if change.after else "")
            for column, value in enumerate(cells):
                self.rows.setItem(index, column, QTableWidgetItem(str(value)))
        selected = len(plan.changes)
        tail = f" Showing the first {len(displayed)} affected points." if len(displayed) < selected else ""
        self.status.setText(f"{selected} affected, {plan.curve_total - selected} unchanged."
                            f" The curve will contain {len(plan.result)} points.{tail}")
        self.prepared = (command, plan.revision)
        self.apply_button.setEnabled(True)

    def apply_preview(self):
        if self.prepared is None:
            return
        command, revision = self.prepared
        if self.current_project().revision != revision:
            self.reset_preview()
            self.status.setText("The score changed. Preview again before applying.")
            return
        try:
            if self.apply(command, revision):
                self.accept()
        except (ValueError, RuntimeError, TypeError) as error:
            self.status.setText(str(error))
