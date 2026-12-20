"""Native review of completed StemLab MIDI evidence. No analysis is launched here."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from tunemoves.integrations.stemlab_midi import report_candidates, review


class StemlabReviewDialog(QDialog):
    def __init__(self, parent: QWidget, project, report: Path, *, can_insert, source: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Review StemLab transcription")
        self.resize(620, 470)
        self.command = None
        self.project, self.report, self.can_insert = project, report, can_insert
        self.report_sha, candidates = report_candidates(report)
        self.reviewed = None
        self.future = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.timer = QTimer(self, interval=75)
        self.timer.timeout.connect(self.poll)
        outer = QVBoxLayout(self)
        form = QFormLayout()
        outer.addLayout(form)
        self.choice = QComboBox()
        self.choice.addItem("Choose a model candidate", None)
        for item in candidates:
            self.choice.addItem(f"{item.index}: {item.model} / {item.stem} ({item.notes:,} notes)", item.index)
        form.addRow("Candidate", self.choice)
        self.audio = QPushButton("Choose the exact source audio...")
        self.audio.clicked.connect(self.select_audio)
        form.addRow("Source audio", self.audio)
        self.source = source
        if source is not None:
            self.audio.setText(source.name)
        if len(candidates) == 1:
            self.choice.setCurrentIndex(1)
        self.start = QLineEdit("0")
        form.addRow("Place original audio time zero at project tick", self.start)
        self.verify = QPushButton("Verify source and review notes")
        self.verify.clicked.connect(self.start_review)
        outer.addWidget(self.verify)
        self.summary = QLabel("Transcription estimates only. The score is not changed until you insert.")
        self.summary.setWordWrap(True)
        outer.addWidget(self.summary)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Verified note positions will appear here.")
        outer.addWidget(self.preview)
        self.insert = QPushButton("Insert reviewed MIDI")
        self.insert.clicked.connect(self.insert_reviewed)
        outer.addWidget(self.insert)
        close = QPushButton("Close without inserting")
        close.clicked.connect(self.reject)
        outer.addWidget(close)
        self.choice.currentIndexChanged.connect(self.invalidate)
        self.actions()

    def actions(self):
        idle = self.future is None
        self.choice.setEnabled(idle)
        self.audio.setEnabled(idle)
        self.verify.setEnabled(idle and self.source is not None and self.choice.currentData() is not None)
        self.insert.setEnabled(idle and self.reviewed is not None)

    def invalidate(self):
        self.reviewed = None
        self.preview.clear()
        self.summary.setText("Verify this selection before inserting.")
        self.actions()

    def select_audio(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose the unchanged StemLab source audio",
                                              str(self.report.parent), "Audio (*.wav *.flac *.aif *.aiff *.mp3 *.ogg *.m4a);;All files (*)")
        if name:
            self.source = Path(name)
            self.audio.setText(self.source.name)
            self.invalidate()

    def start_review(self):
        if not self.verify.isEnabled():
            return
        self.invalidate()
        self.future = self.pool.submit(review, self.report, self.source, self.choice.currentData(),
                                       expected_report=self.report_sha)
        self.summary.setText("Verifying source and decoding candidate...")
        self.actions()
        self.timer.start()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            self.reviewed = future.result()
            performance = self.reviewed.performance
            clock = performance.tempo_map
            rows = ["Start (s)     End (s)    MIDI note    Velocity    Track"]
            for track in performance.tracks:
                for note in track.notes():
                    if len(rows) == 201:
                        break
                    rows.append(f"{clock.to_seconds(note.start_tick):9.3f}   "
                                f"{clock.to_seconds(note.end_tick):9.3f}   "
                                f"{note.pitch:9d}   {note.velocity:8d}    {track.name}")
            self.preview.setPlainText(chr(10).join(rows))
            self.summary.setText(
                f"Verified {self.reviewed.note_count:,} notes. "
                + ("Showing the first 200. " if self.reviewed.note_count > 200 else "")
                + ("Some events extend beyond source audio. " if self.reviewed.extends_source else "")
                + "Your tempo map stays unchanged. Listen and correct notes in the score after inserting."
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.summary.setText(str(error))
        self.actions()

    def insert_reviewed(self):
        if self.reviewed is None or self.future is not None:
            return
        if not self.can_insert():
            self.summary.setText("The score changed. Reopen the review to place this candidate.")
            return
        try:
            self.command = self.reviewed.command(self.project, int(self.start.text()))
        except ValueError as error:
            self.summary.setText(str(error))
            return
        self.accept()

    def done(self, status):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(status)
