"""Manage one cancellable, in-memory beat audition in a review dialog."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, Qt, QTimer, QUrl
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tunemoves.core.beat_audition import render_audition
from tunemoves.platform.process import ProcessCancelled


class BeatAuditionControls(QWidget):
    def __init__(self, parent, project, track_id, clip_id):
        super().__init__(parent)
        self.context = project, track_id, clip_id
        self.sample = self.command = None
        self.future = self.cancelled = self.playback = None
        self.closed = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-beat-audition")
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.poll)
        row = QHBoxLayout()
        self.buttons = {}
        for mode, title in (("source", "Source only"), ("current", "Current grid"), ("proposed", "Proposed grid")):
            button = QPushButton(title)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, mode=mode: self.start(mode))
            row.addWidget(button)
            self.buttons[mode] = button
        self.stop_button = QPushButton("Stop")
        self.stop_button.setAutoDefault(False)
        self.stop_button.clicked.connect(lambda: self.stop("Audition stopped."))
        row.addWidget(self.stop_button)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        self.meter_clicks = QCheckBox("Follow time signatures and accent bar starts")
        self.meter_clicks.toggled.connect(lambda _enabled: self.stop(self.idle_note))
        layout.addWidget(self.meter_clicks)
        self.grouped_clicks = QCheckBox("Click authored groups instead of every written unit")
        self.grouped_clicks.setEnabled(False)
        self.meter_clicks.toggled.connect(self.grouped_clicks.setEnabled)
        self.grouped_clicks.toggled.connect(lambda _enabled: self.stop(self.idle_note))
        layout.addWidget(self.grouped_clicks)
        layout.addWidget(self.note)
        self.idle_note = "Listen up to 2 s before and 6 s after the selected event."
        self.note.setText(self.idle_note)
        self.update_buttons()

    def bind_selection(self, sample, command):
        if (sample, command) != (self.sample, self.command):
            self.stop(self.idle_note)
        self.sample, self.command = sample, command
        self.update_buttons()

    def update_buttons(self):
        for mode, button in self.buttons.items():
            button.setEnabled(not self.closed and self.sample is not None
                              and (mode != "proposed" or self.command is not None))
        self.stop_button.setEnabled(not self.closed and (
            self.future is not None or (self.playback is not None and self.playback.busy)))

    def start(self, mode):
        if not self.buttons[mode].isEnabled():
            return
        self.stop("Preparing audition…")
        try:
            if self.playback is None:
                self.playback = QtBeatPlayback(self, self.play_finished)
            self.playback.require_output()
        except (ImportError, RuntimeError, ValueError) as error:
            self.note.setText(f"Audio playback unavailable: {error}")
            return
        cancelled = self.cancelled = Event()

        def check():
            if cancelled.is_set():
                raise ProcessCancelled("Beat audition stopped.")

        self.mode = mode
        self.future = self.pool.submit(render_audition, *self.context, self.sample, mode, self.command,
                                       meter_clicks=self.meter_clicks.isChecked(),
                                       grouped_clicks=self.meter_clicks.isChecked() and self.grouped_clicks.isChecked(),
                                       check=check)
        self.timer.start()
        self.update_buttons()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        try:
            rendered = future.result()
            label = self.buttons[self.mode].text()
            duration = rendered.frames / rendered.sample_rate
            count = len(rendered.click_samples)
            if self.mode == "source":
                suffix = ""
            elif self.meter_clicks.isChecked():
                unit = "group" if self.grouped_clicks.isChecked() else "meter"
                suffix = f"; {count} {unit} clicks, {len(rendered.accented_samples)} bar starts"
            else:
                suffix = f"; {count} quarter clicks"
            self.note.setText(f"Playing {label.lower()} ({duration:.2f} s{suffix}).")
            self.playback.play(rendered.wav)
        except (ValueError, OSError, RuntimeError) as error:
            self.note.setText(f"Audition unavailable: {error}")
        self.update_buttons()

    def play_finished(self, message):
        if not self.closed:
            self.note.setText(message)
            self.update_buttons()

    def stop(self, message):
        self.timer.stop()
        if self.cancelled is not None:
            self.cancelled.set()
            self.cancelled = None
        if self.future is not None:
            self.future.cancel()
            self.future = None
        if self.playback is not None:
            self.playback.stop()
        self.note.setText(message)
        self.update_buttons()

    def dispose(self, _result):
        if not self.closed:
            self.closed = True
            self.stop("")
            self.pool.shutdown(wait=False, cancel_futures=True)


class QtBeatPlayback(QObject):
    def __init__(self, parent, finished):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

        self.devices = QMediaDevices
        self.status = QMediaPlayer.MediaStatus
        self.finished = finished
        self.buffer = None
        self.output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.errorOccurred.connect(self.media_error)

    @property
    def busy(self):
        return self.buffer is not None

    def require_output(self):
        device = self.devices.defaultAudioOutput()
        if device.isNull():
            raise ValueError("No default audio output device.")
        self.output.setDevice(device)

    def play(self, wav):
        self.stop()
        self.buffer = QBuffer(self)
        self.buffer.setData(QByteArray(wav))
        if not self.buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            self.stop()
            raise RuntimeError("Could not open the in-memory audition.")
        self.player.setSourceDevice(self.buffer, QUrl("beat-audition.wav"))
        if self.busy:
            self.player.play()

    def stop(self):
        old, self.buffer = self.buffer, None
        if old is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            old.close()
            old.deleteLater()

    def media_status(self, status):
        if self.busy and status == self.status.EndOfMedia:
            self.stop()
            self.finished("Audition finished.")

    def media_error(self, _error, detail):
        if self.busy:
            self.stop()
            self.finished(f"Playback unavailable: {detail}")
