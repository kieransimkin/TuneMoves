"""Explicit Qt Multimedia input, private WAV draft and review controls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from math import ceil
from pathlib import Path
from threading import Event
from time import monotonic, monotonic_ns

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioOutput, QAudioSource, QMediaDevices, QMediaPlayer, QtAudio
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)

from tunemoves.core.arrangement import AudioClip, protect_audio_source
from tunemoves.core.audio_recording import MAX_SECONDS, PcmDraft, recording_command
from tunemoves.core.headphone_monitor import MAX_MONITOR_PERCENT
from tunemoves.core.latency import CAPTURE_MS, measure_loopback, probe_pcm
from tunemoves.core.sections import sections
from tunemoves.desktop.backing_output import QtBackingOutput
from tunemoves.desktop.beat_audition import QtBeatPlayback
from tunemoves.desktop.headphone_output import QtHeadphoneOutput
from tunemoves.platform.process import ProcessCancelled
from tunemoves.render.overdub import (
    BackingCue, MAX_CUE_SECONDS, MAX_PUNCH_LEAD_SECONDS, audition_overdub,
    prepare_backing_cue, prepare_punch_cue, usable_backing,
)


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
    def __init__(self, parent, project, *, base_folder=None, can_insert=lambda: True, backing=None):
        super().__init__(parent)
        self.project, self.can_insert = project, can_insert
        self.base_folder = Path(base_folder) if base_folder else Path.home()
        self.command = None
        self.backing = backing if usable_backing(project, backing) else None
        self.preview = self.preview_future = self.preview_cancel = None
        self.draft = self.source = self.reader = self.future = None
        self.cue_future = self.cue_cancel = self.cue_output = None
        self.capture_origin = None
        self.punch_window = None
        self.outputs = []
        self.measure_future = self.measure_cancel = self.measure_data = None
        self.calibrated_offset = self.calibrated_format = None
        self.devices = []
        self.phase = "idle"
        self.last_data = 0.0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunemoves-audio-save")
        self.setWindowTitle("Record audio take")
        self.resize(650, 405)

        self.device = QComboBox()
        self.with_backing = QCheckBox("Play stereo backing while recording")
        self.with_backing.setToolTip("Use headphones; no live input is sent to this output. Up to 30 seconds.")
        self.output_device = QComboBox()
        self.with_monitor = QCheckBox("Monitor live input in headphones")
        self.with_monitor.setToolTip("Off by default. Use closed-back headphones and turn off hardware direct monitoring.")
        self.monitor_level = QSpinBox(minimum=0, maximum=MAX_MONITOR_PERCENT, value=15)
        self.monitor_level.setSuffix(" %")
        self.monitor_mute = QPushButton("Mute input")
        self.calibrate = QPushButton("Measure loopback…")
        self.calibrate.setToolTip("Requires a direct line or interface loopback, not speakers or a microphone.")
        self.target = QLineEdit()
        self.target.setReadOnly(True)
        self.choose = QPushButton("Choose WAV…")
        self.refresh_button = QPushButton("Refresh inputs")
        self.name = QLineEdit("Audio take")
        self.name.setMaxLength(128)
        self.start_tick = QSpinBox()
        self.start_tick.setRange(0, 2**31 - 1)
        self.anchor = QComboBox()
        self.anchor.addItem("Manual project tick", None)
        self.section_choices = sections(project)
        for item in self.section_choices:
            self.anchor.addItem(f"{item.name} (tick {item.start_tick})", item.start_tick)
        self.punch = QCheckBox("Punch into selected section")
        self.punch.setToolTip("Record through the cue, then insert only the part inside the section.")
        self.punch_lead = QSpinBox(minimum=0, maximum=MAX_PUNCH_LEAD_SECONDS, value=2)
        self.punch_lead.setSuffix(" s")
        self.punch_only = QCheckBox("Insert only the punch window")
        self.punch_only.setVisible(False)
        self.lock_to_samples = QCheckBox("Keep take fixed in time when tempo changes")
        self.offset = QDoubleSpinBox()
        self.offset.setRange(-2000, 2000)
        self.offset.setDecimals(3)
        self.offset.setSuffix(" ms")
        self.offset.setSingleStep(1)
        self.offset.setToolTip("Negative moves the take earlier. Positive moves it later.")
        self.placement = QLabel()
        self.placement.setTextFormat(Qt.TextFormat.PlainText)
        self.placement.setWordWrap(True)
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
        self.backing_only = QPushButton("Backing only")
        self.with_take = QPushButton("Backing + take")
        hint = ("Compare the same short window around the proposed placement."
                if self.backing else "Render a current stereo preview before opening Record to compare against the mix.")
        self.backing_only.setToolTip(hint)
        self.with_take.setToolTip(hint)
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
        self.monitor_timer = QTimer(self)
        self.monitor_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.monitor_timer.setInterval(5)
        self.monitor_timer.timeout.connect(self.pump_monitor)

        form = QFormLayout()
        form.addRow("Audio input", self.row(self.device, self.refresh_button))
        form.addRow(self.with_backing)
        form.addRow("Backing output", self.row(self.output_device, self.calibrate))
        form.addRow(self.with_monitor)
        form.addRow("Headphone input level", self.row(self.monitor_level, self.monitor_mute))
        form.addRow("Destination", self.row(self.target, self.choose))
        form.addRow("Track name", self.name)
        form.addRow("Placement reference", self.anchor)
        form.addRow(self.punch)
        form.addRow("Punch pre-roll", self.punch_lead)
        form.addRow(self.punch_only)
        form.addRow("Manual project tick", self.start_tick)
        form.addRow(self.lock_to_samples)
        form.addRow("Timing offset (negative is earlier)", self.offset)
        form.addRow("Proposed placement", self.placement)
        form.addRow("Time limit", self.seconds)
        form.addRow("Recorded peak", self.peak)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(self.row(self.record, self.stop_button, self.audition, self.stop_review_button))
        layout.addLayout(self.row(self.backing_only, self.with_take))
        layout.addLayout(self.row(self.save_button, self.insert, self.discard_button))
        layout.addWidget(self.note)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.device.currentIndexChanged.connect(self.update_actions)
        self.with_backing.toggled.connect(self.update_actions)
        self.output_device.currentIndexChanged.connect(self.update_actions)
        self.device.currentIndexChanged.connect(self.clear_calibration)
        self.with_backing.toggled.connect(self.clear_calibration)
        self.output_device.currentIndexChanged.connect(self.clear_calibration)
        self.calibrate.clicked.connect(self.start_calibration)
        self.with_monitor.toggled.connect(self.clear_calibration)
        self.with_monitor.toggled.connect(self.update_actions)
        self.monitor_level.valueChanged.connect(self.update_monitor_level)
        self.monitor_mute.clicked.connect(lambda: self.monitor_level.setValue(0))
        self.choose.clicked.connect(self.choose_file)
        self.refresh_button.clicked.connect(self.refresh)
        self.record.clicked.connect(self.start_capture)
        self.stop_button.clicked.connect(self.stop_capture)
        self.audition.clicked.connect(self.play_review)
        self.stop_review_button.clicked.connect(self.stop_review)
        self.backing_only.clicked.connect(lambda: self.play_alignment(False))
        self.with_take.clicked.connect(lambda: self.play_alignment(True))
        self.name.textChanged.connect(self.update_actions)
        self.start_tick.valueChanged.connect(self.placement_changed)
        self.anchor.currentIndexChanged.connect(self.placement_changed)
        self.punch.toggled.connect(self.update_actions)
        self.punch_only.toggled.connect(self.placement_changed)
        self.lock_to_samples.toggled.connect(self.placement_changed)
        self.offset.valueChanged.connect(self.placement_changed)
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
        self.outputs = list(QMediaDevices.audioOutputs()) if self.backing is not None else []
        self.output_device.clear()
        self.output_device.addItem("Choose headphones", None)
        for index, output in enumerate(self.outputs):
            self.output_device.addItem(output.description(), index)
        self.note.setText("Choose a device and WAV destination. The microphone is not opened until Record."
                          if self.devices else "No audio inputs found. Connect an input and refresh.")
        self.update_actions()

    def update_actions(self):
        ready = self.phase == "idle"
        for widget in (self.device, self.refresh_button, self.seconds):
            widget.setEnabled(ready)
        backed = self.with_backing.isChecked()
        punch = backed and self.punch.isChecked()
        self.punch.setEnabled(ready and backed and bool(self.section_choices))
        self.punch_lead.setEnabled(ready and punch)
        self.punch_only.setVisible(self.punch_window is not None)
        self.punch_only.setEnabled(self.phase == "saved" and self.punch_window is not None)
        self.seconds.setEnabled(ready and not punch)
        self.with_backing.setEnabled(ready and bool(self.outputs) and self.backing is not None
                                     and self.backing.wav_encoding == "pcm16")
        self.output_device.setEnabled(ready and backed)
        self.seconds.setMaximum(MAX_CUE_SECONDS if backed else MAX_SECONDS)
        self.choose.setEnabled(self.phase in {"idle", "review"})
        self.record.setEnabled(ready and self.device.currentData() is not None and bool(self.target.text())
                               and (not backed or self.output_device.currentData() is not None)
                               and (not punch or self.anchor.currentIndex() > 0))
        monitor = backed and self.with_monitor.isChecked()
        self.with_monitor.setEnabled(ready and backed)
        self.monitor_level.setEnabled(monitor and self.phase in {"idle", "recording"})
        self.monitor_mute.setEnabled(monitor and self.phase == "recording")
        self.calibrate.setEnabled(ready and backed and not monitor and self.measure_future is None
                                  and self.device.currentData() is not None and self.output_device.currentData() is not None)
        self.stop_button.setEnabled(self.phase in {"preparing", "recording", "calibrating", "measuring"})
        self.audition.setEnabled(self.phase in {"review", "saved"})
        self.stop_review_button.setEnabled(self.phase in {"review", "saved"})
        self.save_button.setEnabled(self.phase == "review")
        self.discard_button.setEnabled(self.phase == "review")
        placed = self.preview_placement()
        self.insert.setEnabled(self.phase == "saved" and placed)
        compare = self.phase == "saved" and placed and self.backing is not None and self.preview_future is None
        self.backing_only.setEnabled(compare)
        self.with_take.setEnabled(compare)

    def clear_calibration(self):
        before, self.calibrated_offset = self.calibrated_offset, None
        self.calibrated_format = None
        if before is not None and self.offset.value() == before:
            self.offset.setValue(0)
            self.note.setText("Loopback correction cleared because the audio route changed.")

    def start_input(self, device, fmt, *, stamp=False):
        self.source = QAudioSource(device, fmt, self)
        self.source.setBufferSize(65536)
        requested = monotonic_ns() if stamp else None
        self.reader = self.source.start()
        if self.reader is None or self.source.error() != QtAudio.Error.NoError:
            raise RuntimeError("The selected audio input did not open. Check its availability and permissions.")
        return requested

    def start_calibration(self):
        if not self.calibrate.isEnabled():
            return
        if QMessageBox.question(
            self, "Measure loopback latency",
            "Connect the selected output directly to the selected line input (first channel), "
            "or enable interface loopback. Disconnect speakers or turn them down. "
            "Play three short test pulses and measure the return?",
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            device = self.devices[self.device.currentData()]
            fmt = choose_format(device, self.project.sample_rate)
            rate = self.backing.sample_rate
            if rate != fmt.sampleRate():
                raise ValueError("Loopback calibration needs matching input and backing rates.")
            pcm, frames, _ = probe_pcm(rate)
            self.measure_format = rate, fmt.channelCount()
            self.measure_data = bytearray()
            self.cue_output = QtBackingOutput(self, self.outputs[self.output_device.currentData()],
                                             BackingCue(0, rate, frames, pcm))
            start = self.start_input(device, fmt, stamp=True)
            self.measure_host_gap = monotonic_ns() - start
            self.cue_output.start()
            self.measure_deadline = monotonic() + 3.2
            self.phase = "calibrating"
            self.note.setText("Measuring the loopback return. No calibration audio will be saved.")
            self.update_actions()
        except (OSError, ValueError, RuntimeError) as error:
            self.end_calibration(f"Loopback unavailable: {error}")

    def end_calibration(self, notice):
        if self.measure_cancel is not None:
            self.measure_cancel.set()
        self.phase = "idle"
        self.measure_data = None
        self.release_input()
        self.note.setText(notice)
        self.update_actions()

    def poll_calibration(self):
        if self.phase == "calibrating":
            try:
                rate, channels = self.measure_format
                limit = round(Fraction(CAPTURE_MS * rate, 1000)) * 2 * channels
                remaining = limit - len(self.measure_data)
                ready = min(int(self.reader.bytesAvailable()), remaining, 65536)
                if ready > 0:
                    self.measure_data.extend(bytes(self.reader.read(ready)))
                if self.source.error() != QtAudio.Error.NoError or self.cue_output.status() == "failed":
                    raise RuntimeError("The calibration input or output stopped.")
                if len(self.measure_data) >= limit:
                    self.release_input()
                    samples = bytes(self.measure_data)
                    self.measure_data = None
                    cancel = self.measure_cancel = Event()

                    def check():
                        if cancel.is_set():
                            raise ProcessCancelled("Loopback measurement cancelled.")

                    self.measure_future = self.executor.submit(
                        measure_loopback, samples, rate, channels, self.measure_host_gap, check=check
                    )
                    self.phase = "measuring"
                elif monotonic() >= self.measure_deadline:
                    raise RuntimeError("No complete calibration capture arrived in time.")
            except (OSError, ValueError, RuntimeError) as error:
                self.end_calibration(f"Loopback not applied: {error}")
        if self.measure_future is not None and self.measure_future.done():
            future, self.measure_future = self.measure_future, None
            cancel, self.measure_cancel = self.measure_cancel, None
            if cancel.is_set():
                self.update_actions()
                return
            try:
                measurement = future.result()
            except (ValueError, RuntimeError) as error:
                self.end_calibration(f"Loopback not applied: {error}")
            else:
                self.phase = "idle"
                self.calibrated_format = self.measure_format
                self.calibrated_offset = -measurement.offset_us / 1000
                self.lock_to_samples.setChecked(True)
                self.offset.setValue(self.calibrated_offset)
                self.note.setText(f"Loopback correction: {self.calibrated_offset:+.3f} ms "
                                  f"(three pulses; spread {measurement.spread_us / 1000:.3f} ms).")
                self.update_actions()

    def selected_tick(self):
        tick = self.anchor.currentData()
        return self.start_tick.value() if tick is None else tick

    def planned_command(self):
        tick = self.selected_tick()
        locked = self.lock_to_samples.isChecked() or self.capture_origin is not None
        adjustment = round(Fraction(str(self.offset.value())) * 1000) if locked else 0
        return recording_command(self.draft.asset, tick, self.name.text(), project=self.project if locked else None,
                                 offset_us=adjustment, anchor_seconds=self.capture_origin,
                                 window=self.punch_window if self.punch_only.isChecked() else None)

    def preview_placement(self):
        editable = self.phase in ("idle", "review", "saved")
        manual_origin = editable and self.capture_origin is None
        self.anchor.setEnabled(manual_origin)
        self.start_tick.setEnabled(manual_origin and self.anchor.currentData() is None)
        self.lock_to_samples.setEnabled(manual_origin)
        self.offset.setEnabled(editable and (self.lock_to_samples.isChecked() or self.capture_origin is not None))
        if self.phase != "saved":
            self.placement.setText("Save the WAV to review its placement before inserting.")
            return False
        try:
            clip = AudioClip.from_dict(self.planned_command()["clip"])
        except ValueError as error:
            self.placement.setText(str(error))
            return False
        if clip.sample_anchor is None:
            text = f"Tick {clip.start_tick:,} (follows project tempo)."
        else:
            text = (f"{float(clip.sample_anchor.seconds):.6f} s, sample {clip.sample_anchor.sample:,} "
                    f"at {clip.sample_anchor.sample_rate:,} Hz (fixed in time).")
            if clip.source_start:
                text += f" Skips {clip.source_start:,} source samples before project zero; WAV is unchanged."
        if self.punch_window is not None and self.punch_only.isChecked():
            text += f" Punch uses source frames {clip.source_start:,}–{clip.source_end:,} (end excluded)."
            first, last = self.punch_window
            clock = self.project.tempo_map
            asset = self.draft.asset
            tolerance = Fraction(1, asset.sample_rate)
            if clip.start_seconds(clock) > first + tolerance or clip.end_seconds(clock, asset) < last - tolerance:
                text += " This take covers only part of the punch window."
        if self.capture_origin is not None:
            text += " Based on playback start; use the timing offset to correct device latency."
        self.placement.setText(text)
        return True

    def placement_changed(self):
        self.stop_review()
        self.update_actions()

    def play_alignment(self, with_take):
        if (self.phase != "saved" or self.preview_future is not None or self.backing is None
                or not self.can_insert()):
            return
        self.stop_review()
        try:
            clip = AudioClip.from_dict(self.planned_command()["clip"])
            if self.preview is None:
                self.preview = QtBeatPlayback(self, self.note.setText)
            self.preview.require_output()
        except (ImportError, RuntimeError, ValueError) as error:
            self.note.setText(f"Alignment review unavailable: {error}")
            return
        cancel = self.preview_cancel = Event()

        def check():
            if cancel.is_set():
                raise ProcessCancelled("Alignment review stopped.")

        self.preview_future = self.executor.submit(
            audition_overdub, self.project, self.backing, self.draft.asset, clip, with_take=with_take, check=check
        )
        self.note.setText("Preparing a short alignment preview.")
        self.update_actions()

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
        if self.phase != "idle" or not self.record.isEnabled():
            return
        if self.with_backing.isChecked() and self.with_monitor.isChecked() and QMessageBox.question(
            self, "Enable live input monitoring",
            "Use headphones, not speakers. Turn off your interface's direct monitoring if it is enabled. "
            "Start recording with live input in the selected headphone output?",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.capture_origin = None
        self.punch_window = None
        self.punch_only.setChecked(False)
        if self.with_backing.isChecked():
            self.phase = "preparing"
            self.note.setText("Preparing verified backing. No audio devices have opened.")
            cancel = self.cue_cancel = Event()

            def check():
                if cancel.is_set():
                    raise ProcessCancelled("Backing preparation cancelled.")

            if self.punch.isChecked():
                section = self.section_choices[self.anchor.currentIndex() - 1]
                self.cue_future = self.executor.submit(
                    prepare_punch_cue, self.project, self.backing, section, self.punch_lead.value(), check=check
                )
            else:
                self.cue_future = self.executor.submit(
                    prepare_backing_cue, self.project, self.backing, self.selected_tick(), self.seconds.value(), check=check
                )
            self.update_actions()
        else:
            self.open_capture()

    def stop_capture(self):
        if self.phase == "preparing":
            self.cue_cancel.set()
            self.note.setText("Cancelling backing preparation.")
        elif self.phase in {"calibrating", "measuring"}:
            self.end_calibration("Loopback measurement cancelled.")
        else:
            self.end_capture()

    def open_capture(self, cue=None):
        try:
            device = self.devices[self.device.currentData()]
            fmt = choose_format(device, self.project.sample_rate)
            if cue is not None:
                if not self.can_insert():
                    raise ValueError("The project changed. Render a fresh backing and try again.")
                output = self.outputs[self.output_device.currentData()]
                if self.with_monitor.isChecked():
                    if cue.rate != fmt.sampleRate():
                        raise ValueError("Live monitoring requires input and backing at the same sample rate.")
                    self.cue_output = QtHeadphoneOutput(self, output, cue, fmt.channelCount(), self.monitor_level.value())
                else:
                    self.cue_output = QtBackingOutput(self, output, cue)
            if self.calibrated_format is not None and (
                cue is None or self.calibrated_format != (fmt.sampleRate(), fmt.channelCount())
                or cue.rate != fmt.sampleRate()
            ):
                self.clear_calibration()
            protect_audio_source(self.project, self.target.text())
            self.punch_window = cue.punch if cue is not None else None
            limit = ceil(Fraction(cue.frames, cue.rate)) + 1 if self.punch_window is not None else self.seconds.value()
            self.draft = PcmDraft(self.target.text(), rate=fmt.sampleRate(),
                                  channels=fmt.channelCount(), seconds=limit)
            self.peak.setValue(0)
            input_requested = self.start_input(device, fmt, stamp=cue is not None)
            if cue is not None:
                playback_requested = monotonic_ns()
                self.cue_output.start()
                self.capture_origin = cue.seconds - Fraction(playback_requested - input_requested, 1_000_000_000)
                self.lock_to_samples.setChecked(True)
                self.punch_only.setChecked(self.punch_window is not None)
            self.phase = "recording"
            if cue is not None and self.with_monitor.isChecked():
                self.monitor_timer.start()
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
            if not ending and self.cue_output is not None and self.with_monitor.isChecked():
                self.cue_output.feed(block)
            if self.draft.append(block):
                if not ending:
                    self.end_capture("Time limit reached.")
                break

    def drain_from_signal(self):
        try:
            self.drain()
        except (OSError, ValueError, RuntimeError) as error:
            self.fail_capture(error)

    def update_monitor_level(self, level):
        if self.phase == "recording" and self.cue_output is not None and self.with_monitor.isChecked():
            self.cue_output.set_level(level)

    def pump_monitor(self):
        if self.phase != "recording" or self.cue_output is None:
            return
        try:
            self.cue_output.pump()
        except (OSError, ValueError, RuntimeError):
            self.end_capture("Headphone monitoring stopped unexpectedly; review the captured portion.")

    def release_input(self):
        self.monitor_timer.stop()
        source, self.source, self.reader = self.source, None, None
        backing, self.cue_output = self.cue_output, None
        try:
            if source is not None:
                source.stop()
                source.deleteLater()
        finally:
            if backing is not None:
                backing.stop()

    def fail_capture(self, error):
        self.phase = "idle"
        self.capture_origin = None
        self.punch_window = None
        self.punch_only.setChecked(False)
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
        self.stop_review()
        path = self.draft.destination if self.phase == "saved" else self.draft.path
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def stop_review(self):
        if self.preview_cancel is not None:
            self.preview_cancel.set()
        if self.preview is not None:
            self.preview.stop()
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
        self.poll_calibration()
        if self.cue_future is not None and self.cue_future.done():
            future, self.cue_future = self.cue_future, None
            cancel, self.cue_cancel = self.cue_cancel, None
            try:
                cue = future.result()
                if cancel.is_set():
                    raise ProcessCancelled("Backing preparation cancelled.")
                self.open_capture(cue)
            except (OSError, ValueError, RuntimeError, ProcessCancelled) as error:
                self.fail_capture(error)
        if self.preview_future is not None and self.preview_future.done():
            future, self.preview_future = self.preview_future, None
            cancel, self.preview_cancel = self.preview_cancel, None
            try:
                payload = future.result()
                if not cancel.is_set() and self.can_insert():
                    self.preview.play(payload)
                    self.note.setText("Playing alignment preview.")
            except ProcessCancelled:
                self.note.setText("Alignment review stopped.")
            except (OSError, ValueError, RuntimeError) as error:
                if not cancel.is_set():
                    self.note.setText(f"Alignment review unavailable: {error}")
            self.update_actions()
        if self.phase == "recording":
            self.drain_from_signal()
            if self.phase == "recording":
                draft = self.draft
                self.peak.setValue(draft.peak)
                self.note.setText(f"Recording · {draft.frames / draft.rate:.2f} s · {draft.rate} Hz")
                backing_state = self.cue_output.status() if self.cue_output is not None else None
                if backing_state == "failed":
                    self.end_capture("Backing output stopped unexpectedly; review the captured portion before saving.")
                elif backing_state == "finished":
                    self.end_capture("Backing finished.")
                elif monotonic() - self.last_data > 4:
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
            self.command = self.planned_command()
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
        if self.phase == "preparing":
            self.cue_cancel.set()
        if self.phase in {"calibrating", "measuring"}:
            self.end_calibration("Loopback measurement cancelled.")
        if self.phase == "recording":
            self.end_capture()
        if self.phase == "review" and QMessageBox.question(
                self, "Unsaved recording", "Close and discard the unsaved recording?"
        ) != QMessageBox.StandardButton.Yes:
            return
        super().reject()

    def done(self, status):
        self.timer.stop()
        if self.cue_cancel is not None:
            self.cue_cancel.set()
        self.release_input()
        self.stop_review()
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.draft is not None:
            try:
                self.draft.discard()
            except OSError as error:
                QMessageBox.warning(self, "Recording cleanup", str(error))
        super().done(status)
