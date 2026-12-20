"""Explicit, local-only StemLab launch form for the native desktop."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QLabel, QPushButton, QSpinBox,
)

from tunemoves.integrations.stemlab_job import MODELS, StemlabJob, stemlab_argv


class StemlabJobDialog(QDialog):
    def __init__(self, parent, *, folder: Path | None = None, runtime: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Transcribe audio with StemLab")
        self.job = None
        self.source = None
        self.folder = folder if folder and folder.is_dir() else None
        self.runtime = runtime
        form = QFormLayout(self)
        self.source_button = QPushButton("Choose source audio...")
        self.source_button.clicked.connect(self.pick_source)
        form.addRow("Source", self.source_button)
        self.folder_button = QPushButton(str(self.folder) if self.folder else "Choose a folder for results...")
        self.folder_button.clicked.connect(self.pick_folder)
        form.addRow("Save a new job in", self.folder_button)
        self.runtime_button = QPushButton(
            str(runtime) if runtime else "Use configured StemLab (or choose executable...)",
        )
        self.runtime_button.clicked.connect(self.pick_runtime)
        form.addRow("Trusted local runtime", self.runtime_button)
        self.model = QComboBox()
        for slug, label in MODELS.items():
            self.model.addItem(label, slug)
        form.addRow("Installed model", self.model)
        self.timeout = QSpinBox(minimum=15, maximum=1800, value=900)
        self.timeout.setSuffix(" s")
        form.addRow("Time limit", self.timeout)
        self.message = QLabel("Transcription stays local. The model must already be installed. "
                              "TuneMoves won't download weights or change the score.")
        self.message.setWordWrap(True)
        form.addRow(self.message)
        start = QPushButton("Run transcription")
        start.clicked.connect(self.launch)
        close = QPushButton("Cancel")
        close.clicked.connect(self.reject)
        form.addRow(start, close)

    def pick_source(self):
        name, _ = QFileDialog.getOpenFileName(self, "Select audio for transcription",
                                              str(self.folder or Path.home()),
                                              "Audio (*.wav *.flac *.aif *.aiff *.mp3 *.ogg *.m4a)")
        if name:
            self.source = Path(name)
            self.source_button.setText(self.source.name)
            if self.folder is None:
                self.folder = self.source.parent
                self.folder_button.setText(str(self.folder))

    def pick_folder(self):
        name = QFileDialog.getExistingDirectory(self, "Choose a folder for a new StemLab job",
                                                 str(self.folder or Path.home()))
        if name:
            self.folder = Path(name)
            self.folder_button.setText(name)

    def pick_runtime(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose a trusted StemLab Python or launcher",
                                             str(self.runtime.parent if self.runtime else Path.home()),
                                             "StemLab Python or launcher (python* *.ps1);;All files (*)")
        if name:
            self.runtime = Path(name)
            self.runtime_button.setText(name)

    def launch(self):
        try:
            if self.source is None or self.folder is None:
                raise ValueError("Choose the source audio and a destination folder.")
            launcher = self.runtime if self.runtime and self.runtime.suffix.lower() == ".ps1" else None
            python = self.runtime if self.runtime and launcher is None else None
            stemlab_argv(python=python, launcher=launcher)
            self.job = StemlabJob(self.source, self.folder / f"stemlab-midi-{uuid4().hex[:12]}",
                                  model=self.model.currentData(), timeout_seconds=self.timeout.value(),
                                  python=python, launcher=launcher)
        except (OSError, ValueError) as error:
            self.message.setText(str(error))
            return
        self.accept()
