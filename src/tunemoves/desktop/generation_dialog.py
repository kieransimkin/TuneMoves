"""Native local generation dialog; paths and prompts never enter the web bridge."""
from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QVBoxLayout,
)

from tunemoves.desktop.generation import GenerationJob
from tunemoves.integrations.local_music import MusicRequest
from tunemoves.integrations.stable_music import StableAudioRequest


class GenerationDialog(QDialog):
    def __init__(self, parent=None, *, previous=None, output_parent=None):
        super().__init__(parent)
        self.setWindowTitle("Generate local audio")
        self.setMinimumWidth(570)
        self.setup_by_family = dict(previous or {})
        self.job = None
        self.family = None
        box = QVBoxLayout(self)
        notice = QLabel("Uses an installed local model. No downloads or hosted services.")
        notice.setWordWrap(True)
        box.addWidget(notice)
        form = QFormLayout()
        box.addLayout(form)
        self.profile = QComboBox()
        for label, value in (
            ("ACE-Step 1.5 Turbo — music", "ace"),
            ("Stable Audio 3 Small — sound effects", "small-sfx"),
            ("Stable Audio 3 Small — instrumental music", "small-music"),
        ):
            self.profile.addItem(label, value)
        form.addRow("Model", self.profile)

        self.python = QLineEdit()
        self.root = QLineEdit()
        self.parent_folder = QLineEdit(str(output_parent or ""))
        form.addRow("Model Python", self.path_row(self.python, self.choose_python))
        form.addRow("Model files", self.path_row(self.root, lambda: self.choose_directory(self.root)))
        form.addRow("Save takes under", self.path_row(
            self.parent_folder, lambda: self.choose_directory(self.parent_folder)
        ))
        self.name = QLineEdit(f"take-{uuid4().hex[:8]}")
        self.name.setMaxLength(80)
        form.addRow("New take folder", self.name)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("Describe the music or sound")
        self.prompt.setMaximumHeight(90)
        form.addRow("Prompt", self.prompt)
        self.lyrics = QPlainTextEdit()
        self.lyrics.setPlaceholderText("Optional; leave blank for instrumental")
        self.lyrics.setMaximumHeight(75)
        form.addRow("ACE-Step lyrics", self.lyrics)
        self.seconds = QSpinBox()
        self.seconds.setRange(10, 120)
        self.seconds.setValue(15)
        self.seconds.setSuffix(" s")
        form.addRow("Duration", self.seconds)
        self.seed = QLineEdit("42")
        self.seed.setMaxLength(10)
        form.addRow("Seed", self.seed)
        self.device = QComboBox()
        self.device.addItem("GPU (CUDA)", "cuda")
        self.device.addItem("CPU", "cpu")
        form.addRow("Device", self.device)
        self.place = QCheckBox("Place on a new track only if this project is unchanged")
        form.addRow(self.place)
        self.tick = QLineEdit("0")
        self.tick.setMaxLength(16)
        self.tick.setEnabled(False)
        self.place.toggled.connect(self.tick.setEnabled)
        form.addRow("Start tick", self.tick)
        self.profile.currentIndexChanged.connect(self.profile_changed)
        self.profile_changed()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Generate")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)

    @staticmethod
    def path_row(field, callback):
        row = QHBoxLayout()
        row.addWidget(field)
        button = QPushButton("Browse…")
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        row.addWidget(button)
        return row

    def choose_python(self):
        file, _ = QFileDialog.getOpenFileName(self, "Choose model Python", self.python.text())
        if file:
            self.python.setText(file)

    def choose_directory(self, field):
        path = QFileDialog.getExistingDirectory(self, "Choose folder", field.text())
        if path:
            field.setText(path)

    def profile_changed(self):
        family = "ace" if self.profile.currentData() == "ace" else "stable"
        if self.family is not None:
            self.setup_by_family[self.family] = (self.python.text(), self.root.text())
        prefix = "TUNEMOVES_ACE" if family == "ace" else "TUNEMOVES_STABLE"
        root_key = "_ROOT" if family == "ace" else "_CACHE"
        python, root = self.setup_by_family.get(
            family, (os.environ.get(prefix + "_PYTHON", ""), os.environ.get(prefix + root_key, ""))
        )
        self.python.setText(python)
        self.root.setText(root)
        self.root.setPlaceholderText("ACE-Step checkout" if family == "ace" else "Hugging Face Hub cache")
        self.lyrics.setEnabled(family == "ace")
        self.seconds.setMinimum(10 if family == "ace" else 1)
        self.family = family

    def accept(self):
        try:
            prompt = self.prompt.toPlainText().strip()
            device = self.device.currentData()
            seed = int(self.seed.text())
            model = self.profile.currentData()
            seconds = self.seconds.value()
            if model == "ace":
                request = MusicRequest(prompt, self.lyrics.toPlainText(), seconds, seed,
                                       device=device, offload_dit=(device == "cuda"))
            else:
                request = StableAudioRequest(prompt, model, seconds, seed=seed, device=device)
            name = self.name.text().strip()
            if (not name or name in {".", ".."} or name[-1] in ". "
                    or any(ch in '/\\:*?"<>|' or ord(ch) < 32 for ch in name)):
                raise ValueError("Use a simple new folder name without separators.")
            python, root, parent = (box.text().strip() for box in
                                    (self.python, self.root, self.parent_folder))
            if not (python and root and parent):
                raise ValueError("Choose the model Python, model files and a take destination.")
            job = GenerationJob(request, Path(python).expanduser().absolute(),
                                Path(root).expanduser().absolute(),
                                Path(parent).expanduser().absolute() / name,
                                int(self.tick.text()) if self.place.isChecked() else None)
            job.validate()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Generation settings", str(error))
            return
        self.setup_by_family[self.family] = (python, root)
        self.job = job
        super().accept()
