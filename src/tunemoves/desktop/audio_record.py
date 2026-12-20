"""Explicit Qt Multimedia input, private WAV draft and review controls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioOutput, QAudioSource, QMediaDevices, QMediaPlayer, QtAudio
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core.arrangement import protect_audio_source
from tunemoves.core.audio_recording import MAX_SECONDS, PcmDraft, recording_command


def choose_format(device: QAudioDevice, project_rate):
    """Select a supported PCM16 input format without hidden resampling."""
    preferred = device.preferredFormat()
    channels = preferred.channelCount() if preferred.channelCount() in (1, 2) else 1
    for rate in dict.fromkeys((project_rate, preferred.sampleRate(), 48000, 44100)):
        if not 8000 <= rate <= 96000:
            continue
        for count in (channels, 3 - channels):
            fmt = QAudioFormat()
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            fmt.setSampleRate(rate)
            fmt.setChannelCount(count)
            if device.isFormatSupported(fmt):
                return fmt
    raise ValueError("The chosen input does not support mono/stereo PCM16 at a usable sample rate.")


class AudioRecordDialog(QDialog):
    def __init__(self, parent, project, *, base_folder=None, can_insert=lambda: True):
        super().__init__(parent)
        self.project, self.can_insert = project, can_insert
        self.base_folder = Path(base_folder) if base_folder else Path.home()
        self.command = None
        self.draft = self.source = self.reader = self.future = None
        self.devices = []
        self.phase = "idle"
        self.last_data = 0.0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-audio-save")
        self.setWindowTitle("Record audio take")
        self.resize(650, 405)

        self.device = QComboBox()
        self.target = QLineEdit()
        self.target.setReadOnly(True)
        self.choose = QPushButton("Choose WAV…")
        self.refresh_button = QPushButton("Refresh inputs")
        self.name = QLineEdit("Audio take")
        self.name.setMaxLength(128)
        self.start_tick = QSpinBox()
        self.start_tick.setRange(0, 2**31 - 1)
        self.seconds = QSpinBox()
        self.seconds.setRange(1, MAX_SECONDS)
        self.seconds.setValue(120)
        self.seconds.setSuffix(" s")
        self.peak = QProgressBar()
        self.peak.setRange(0, 32768)
        self.peak.setValue(0)
        self.peak.setTextVisible(False)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.record = QPushButton("Record")
        self.stop_button = QPushButton("Stop recording")
        self.audition = QPushButton("Play review")
        self.stop_review_button = QPushButton("Stop review")
        self.save_button = QPushButton("Save WAV")
        self.discard_button = QPushButton("Discard draft")
        self.insert = QPushButton("Insert saved take")

        self.player = QMediaPlayer(self)
        self.player.errorOccurred.connect(lambda _code, details: self.note.setText(f"Review unavailable: {details}"))
        self.speaker = QAudioOutput(self)
        self.player.setAudioOutput(self.speaker)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(75)

        form = QFormLayout()
        form.addRow("Audio input", self.row(self.device, self.refresh_button))
        form.addRow("Destination", self.row(self.target, self.choose))
        form.addRow("Track name", self.name)
        form.addRow("Place at project tick", self.start_tick)
        form.addRow("Time limit", self.seconds)
        form.addRow("Recorded peak", self.peak)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(self.row(self.record, self.stop_button, self.audition, self.stop_review_button))
        layout.addLayout(self.row(self.save_button, self.insert, self.discard_button))
        layout.addWidget(self.note)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.device.currentIndexChanged.connect(self.update_actions)
        self.choose.clicked.connect(self.choose_file)
        self.refresh_button.clicked.connect(self.refresh)
        self.record.clicked.connect(self.start_capture)
        self.stop_button.clicked.connect(lambda: self.end_capture())
        self.audition.clicked.connect(self.play_review)
        self.stop_review_button.clicked.connect(self.stop_review)
        self.save_button.clicked.connect(self.save_take)
        self.discard_button.clicked.connect(self.discard_draft)
        self.insert.clicked.connect(self.insert_take)
        self.refresh()

    @staticmethod
    def row(*widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        return row

    def refresh(self):
        self.devices = list(QMediaDevices.audioInputs())
        self.device.clear()
        self.device.addItem("Choose an input", None)
        for index, device in enumerate(self.devices):
            self.device.addItem(device.description(), index)
        self.note.setText("Choose a device and WAV destination. The microphone is not opened until Record."
                          if self.devices else "No audio inputs found. Connect an input and refresh.")
        self.update_actions()

    def update_actions(self):
        ready = self.phase == "idle"
        for widget in (self.device, self.refresh_button, self.seconds):
            widget.setEnabled(ready)
        self.choose.setEnabled(self.phase in {"idle", "review"})
        self.record.setEnabled(ready and self.device.currentData() is not None and bool(self.target.text()))
        self.stop_button.setEnabled(self.phase == "recording")
        self.audition.setEnabled(self.phase in {"review", "saved"})
        self.stop_review_button.setEnabled(self.phase in {"review", "saved"})
        self.save_button.setEnabled(self.phase == "review")
        self.discard_button.setEnabled(self.phase == "review")
        self.insert.setEnabled(self.phase == "saved")

    def choose_file(self):
        output, _ = QFileDialog.getSaveFileName(self, "Choose recording destination",
                                               str(self.base_folder / "Audio take.wav"), "PCM WAV (*.wav)")
        if output:
            path = Path(output)
            if path.suffix.lower() != ".wav":
                path = path.with_name(path.name + ".wav")
            if self.phase == "review":
                try:
                    self.draft.set_destination(path)
                except (ValueError, OSError) as error:
                    self.note.setText(str(error))
                    return
            self.target.setText(str(path))
            self.base_folder = path.parent
        self.update_actions()

    def start_capture(self):
        index = self.device.currentData()
        if self.phase != "idle" or index is None or not self.target.text():
            return
        try:
            device = self.devices[index]
            fmt = choose_format(device, self.project.sample_rate)
            protect_audio_source(self.project, self.target.text())
            self.draft = PcmDraft(self.target.text(), rate=fmt.sampleRate(),
                                  channels=fmt.channelCount(), seconds=self.seconds.value())
            self.peak.setValue(0)
            self.source = QAudioSource(device, fmt, self)
            self.source.setBufferSize(65536)
            self.reader = self.source.start()
            if self.reader is None or self.source.error() != QtAudio.Error.NoError:
                raise RuntimeError("The selected audio input did not open. Check its availability and microphone permissions.")
            self.phase = "recording"
            self.last_data = monotonic()
            self.reader.readyRead.connect(self.drain_from_signal)
            self.source.stateChanged.connect(self.on_state)
            self.update_actions()
            self.drain()
        except (OSError, ValueError, RuntimeError) as error:
            self.fail_capture(error)

    def on_state(self, state):
        if self.phase == "recording" and state == QtAudio.State.StoppedState:
            self.end_capture("Input stopped unexpectedly; review the captured portion before saving.",
                             drain_pending=False)

    def drain(self, *, ending=False):
        if self.reader is None or self.draft is None:
            return
        for _ in range(16):  # Do not monopolise the GUI if the backend is backed up.
            available = self.reader.bytesAvailable()
            if available <= 0:
                break
            block = bytes(self.reader.read(min(65536, available)))
            if not block:
                break
            self.last_data = monotonic()
            if self.draft.append(block):
                if not ending:
                    self.end_capture("Time limit reached.")
                break

    def drain_from_signal(self):
        try:
            self.drain()
        except (OSError, ValueError, RuntimeError) as error:
            self.fail_capture(error)

    def release_input(self):
        source, self.source, self.reader = self.source, None, None
        if source is not None:
            source.stop()
            source.deleteLater()

    def fail_capture(self, error):
        self.phase = "idle"
        self.release_input()
        draft, self.draft = self.draft, None
        if draft is not None:
            try:
                draft.discard()
            except OSError as cleanup_error:
                self.note.setText(f"{error}\nCould not discard the temporary draft: {cleanup_error}")
                self.update_actions()
                return
        self.note.setText(str(error))
        self.update_actions()

    def end_capture(self, detail="", *, drain_pending=True):
        if self.phase != "recording":
            return
        self.phase = "finishing"
        try:
            if drain_pending:
                self.drain(ending=True)
            self.release_input()
            self.draft.finish()
            self.phase = "review"
            draft = self.draft
            self.note.setText(f"{detail} Review: {draft.frames / draft.rate:.2f} s · {draft.rate} Hz · "
                              f"{draft.channels} channel(s). Not saved or inserted.".strip())
            self.update_actions()
        except (OSError, ValueError, RuntimeError) as error:
            self.fail_capture(f"{detail} {error}".strip())

    def play_review(self):
        if self.phase not in {"review", "saved"}:
            return
        path = self.draft.destination if self.phase == "saved" else self.draft.path
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def stop_review(self):
        self.player.stop()
        self.player.setSource(QUrl())

    def save_take(self):
        if self.phase != "review":
            return
        self.stop_review()
        self.phase = "saving"
        self.note.setText("Verifying the WAV and saving without replacing any files…")
        self.future = self.executor.submit(self.draft.publish)
        self.update_actions()

    def poll(self):
        if self.phase == "recording":
            self.drain_from_signal()
            if self.phase == "recording":
                draft = self.draft
                self.peak.setValue(draft.peak)
                self.note.setText(f"Recording · {draft.frames / draft.rate:.2f} s · {draft.rate} Hz")
                if monotonic() - self.last_data > 4:
                    self.end_capture("Input stopped delivering data; review the captured portion before saving.")
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                asset = future.result()
            except (OSError, ValueError, RuntimeError) as error:
                self.phase = "review"
                self.note.setText(f"The draft was not published: {error}")
            else:
                self.phase = "saved"
                self.note.setText(f"WAV saved: {asset.path}. It has not been inserted into the project.")
            self.update_actions()

    def insert_take(self):
        if self.phase != "saved":
            return
        if not self.can_insert():
            self.note.setText("The score changed. The WAV is safe; import it separately into the current project.")
            return
        try:
            self.command = recording_command(self.draft.asset, self.start_tick.value(), self.name.text())
        except ValueError as error:
            self.note.setText(str(error))
            return
        self.accept()

    def discard_draft(self):
        if self.phase != "review":
            return
        self.stop_review()
        if QMessageBox.question(self, "Discard draft", "Discard this unsaved recording?") != QMessageBox.StandardButton.Yes:
            return
        self.fail_capture("Draft discarded. Choose Record to start another take.")

    def reject(self):
        if self.phase == "saving":
            return
        if self.phase == "recording":
            self.end_capture()
        if self.phase == "review" and QMessageBox.question(
                self, "Unsaved recording", "Close and discard the unsaved recording?"
        ) != QMessageBox.StandardButton.Yes:
            return
        super().reject()

    def done(self, status):
        self.timer.stop()
        self.release_input()
        self.stop_review()
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.draft is not None:
            try:
                self.draft.discard()
            except OSError as error:
                QMessageBox.warning(self, "Recording cleanup", str(error))
        super().done(status)
