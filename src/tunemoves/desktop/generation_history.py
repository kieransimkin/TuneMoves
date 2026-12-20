"""Browse the local generation ledger without blocking the Qt event loop."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from tunemoves.integrations.generation_history import default_history


class GenerationHistoryDialog(QDialog):
    PAGE_SIZE = 40
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Local generation history")
        self.resize(880, 430)
        self.receipt: Path | None = None
        self.rows: list[dict] = []
        self.offset = 0
        self.has_older = False
        self.history = default_history()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-history")
        self.operation = None
        self.future = None
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["Started (UTC)", "Model", "Status", "Take folder", "Details"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for column in (0, 1, 2, 4):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.note = QLabel("Loading local jobs…")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_button = QPushButton("Refresh")
        self.newer = QPushButton("Newer jobs")
        self.older = QPushButton("Older jobs")
        self.import_button = QPushButton("Import selected take")
        self.import_button.setEnabled(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        for button in (self.refresh_button, self.newer, self.older):
            buttons.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(self.import_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        self.refresh_button.clicked.connect(self.refresh)
        self.older.clicked.connect(lambda: self.page(1))
        self.newer.clicked.connect(lambda: self.page(-1))
        self.import_button.clicked.connect(self.verify_selected)
        self.table.itemSelectionChanged.connect(self.update_actions)
        layout = QVBoxLayout(self)
        layout.addWidget(self.note)
        layout.addWidget(self.table)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.refresh()

    def row(self):
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def update_actions(self):
        row = self.row()
        self.refresh_button.setEnabled(self.future is None)
        self.newer.setEnabled(self.future is None and self.offset > 0)
        self.older.setEnabled(self.future is None and self.has_older)
        self.import_button.setEnabled(self.future is None and row is not None and row["state"] == "complete")

    def start(self, operation, task, *args):
        if self.future is not None:
            return
        self.operation = operation
        self.future = self.pool.submit(task, *args)
        self.update_actions()
        self.timer.start(60)

    def refresh(self):
        self.note.setText("Checking local generation history…")
        self.start("list", partial(self.history.recent, limit=self.PAGE_SIZE + 1, offset=self.offset))

    def page(self, direction):
        if self.future is None:
            self.offset = max(0, self.offset + direction * self.PAGE_SIZE)
            self.refresh()

    def verify_selected(self):
        row = self.row()
        if row is not None and row["state"] == "complete":
            self.note.setText("Verifying the take before import…")
            self.start("verify", self.history.verified_receipt, dict(row))

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            result = future.result()
        except (OSError, ValueError, RuntimeError) as error:
            self.note.setText(str(error))
            self.update_actions()
            return
        if self.operation == "verify":
            self.receipt = result
            self.accept()
            return
        self.has_older = len(result) > self.PAGE_SIZE
        result = result[:self.PAGE_SIZE]
        old = self.row()
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.rows = result
        self.table.setRowCount(len(result))
        for index, row in enumerate(result):
            values = (row["started"][:19].replace("T", " "), row["model"], row["state"].title(),
                      row["output"], row["detail"] or "")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 3:
                    item.setToolTip(value)
                self.table.setItem(index, column, item)
            if old and row["id"] == old["id"]:
                self.table.selectRow(index)
        if result:
            self.note.setText(f"Jobs {self.offset + 1}–{self.offset + len(result)}. No job restarts automatically.")
        else:
            self.note.setText("No jobs on this page." if self.offset else "No local generation jobs recorded yet.")
        self.update_actions()

    def done(self, status):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
