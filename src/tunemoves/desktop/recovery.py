"""Local recovery picker: open an unsaved copy or explicitly discard a checkpoint."""
from datetime import UTC, datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QVBoxLayout,
)


class RecoveryDialog(QDialog):
    def __init__(self, parent, store, generation):
        super().__init__(parent)
        self.store, self.generation = store, generation
        self.result_record = None
        self.rows = []
        self.setWindowTitle("Recover unsaved project")
        self.resize(590, 340)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.select)
        layout.addWidget(self.list)
        self.origin = QLabel()
        self.origin.setWordWrap(True)
        self.origin.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.origin)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.restore = QPushButton("Open recovered copy")
        self.restore.clicked.connect(self.pick)
        tools.addWidget(self.restore)
        self.discard = QPushButton("Discard checkpoint")
        self.discard.clicked.connect(self.delete)
        tools.addWidget(self.discard)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        tools.addWidget(close)
        self.refresh()

    def refresh(self):
        self.rows, unreadable = self.store.list(exclude=self.generation)
        self.list.blockSignals(True)
        self.list.clear()
        for row in self.rows:
            timestamp = datetime.fromtimestamp(row.written_ns / 1e9, UTC).astimezone()
            self.list.addItem(f"{row.title} | revision {row.revision} | {timestamp:%d %b %Y %H:%M:%S}")
        self.list.setCurrentRow(0 if self.rows else -1)
        self.list.blockSignals(False)
        self.summary.setText(
            ("Recovery opens an unsaved copy. It never replaces the original project. "
             if self.rows else "No previous unsaved checkpoints. ")
            + (f"Unreadable checkpoints left untouched: {unreadable}." if unreadable else "")
        )
        self.select(self.list.currentRow())

    def selected(self):
        index = self.list.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def select(self, _):
        row = self.selected()
        self.restore.setEnabled(row is not None)
        self.discard.setEnabled(row is not None)
        self.origin.setText(f"Original: {row.original or 'Untitled'}" if row else "")

    def pick(self):
        self.result_record = self.selected()
        if self.result_record is not None:
            self.accept()

    def delete(self):
        row = self.selected()
        if row is None:
            return
        result = QMessageBox.question(self, "Discard checkpoint",
                                      "Remove this local recovery checkpoint? Saved projects are not changed.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if result == QMessageBox.StandardButton.Yes:
            try:
                self.store.discard(row.session_id, expected_sha=row.sha256)
                self.refresh()
            except (OSError, ValueError) as error:
                self.summary.setText(str(error))
