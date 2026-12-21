"""Test split PCM frames, safe publication and real Qt controls with a fake input."""
from array import array
import json
from pathlib import Path
import struct
import time
from types import SimpleNamespace
import wave

import pytest
from jsonschema import Draft202012Validator

from tunemoves.core import new_project, save_project
from tunemoves.core.arrangement import track_clips
from tunemoves.core.audio_recording import PcmDraft, recording_command
from tunemoves.core.commands import ProjectSession, RevisionConflictError
from tunemoves.render import render_project


def test_split_frames_and_concurrent_destination_never_overwrite(tmp_path):
    output = tmp_path / "recording.wav"
    bytes_in = struct.pack("<hhhh", -100, 200, -32768, 5)
    draft = PcmDraft(output, rate=8000, channels=2, seconds=1)
    try:
        assert not draft.append(bytes_in[:3])
        assert draft.frames == 0
        assert not draft.append(bytes_in[3:6])
        assert draft.frames == 1
        assert not draft.append(bytes_in[6:] + b"x")
        assert draft.frames == 2 and draft.peak == 32768
        staged = draft.finish()
        assert not output.exists()
        with wave.open(str(staged), "rb") as wav:
            assert wav.getparams()[:4] == (2, 2, 8000, 2)
            assert wav.readframes(3) == bytes_in
        output.write_bytes(b"other owner")
        with pytest.raises(FileExistsError):
            draft.publish()
        assert output.read_bytes() == b"other owner" and staged.is_file()
        alternative = tmp_path / "saved-new.wav"
        draft.set_destination(alternative)
        asset = draft.publish()
        assert asset.path == str(alternative) and asset.frames == 2
    finally:
        draft.discard()
    assert alternative.is_file() and output.read_bytes() == b"other owner"
    assert not list(tmp_path.glob("tm-record-*"))


def test_cap_no_empty_wave_and_low_disk_guard(tmp_path, monkeypatch):
    blank = PcmDraft(tmp_path / "blank.wav", rate=8000, channels=1, seconds=1)
    try:
        with pytest.raises(ValueError, match="No complete"):
            blank.finish()
        with pytest.raises(ValueError, match="nonempty"):
            blank.publish()
    finally:
        blank.discard()
    assert not (tmp_path / "blank.wav").exists()
    capped = PcmDraft(tmp_path / "cap.wav", rate=8000, channels=1, seconds=1)
    try:
        assert capped.append(b"\x01\x02" * 8300)
        capped.finish()
        assert capped.publish().frames == 8000
    finally:
        capped.discard()
    monkeypatch.setattr("tunemoves.core.audio_recording.shutil.disk_usage",
                        lambda folder: SimpleNamespace(free=1024))
    with pytest.raises(OSError, match="Not enough space"):
        PcmDraft(tmp_path / "small.wav", rate=8000, channels=1, seconds=1)


def test_recorded_take_renders_at_exact_offset_and_is_one_undo_step(tmp_path):
    draft = PcmDraft(tmp_path / "take.wav", rate=8000, channels=2, seconds=1)
    original = struct.pack("<hh", 1000, -900) * 80
    try:
        draft.append(original)
        draft.finish()
        asset = draft.publish()
    finally:
        draft.discard()
    project = new_project("Source project")
    project_path = save_project(project, tmp_path / "original.tunemoves.json")
    previous = project_path.read_bytes()
    command = recording_command(asset, 480, "Take A")
    schema = Path(__file__).resolve().parents[1] / "schemas/command.schema.json"
    Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).validate(command)
    session = ProjectSession(project)
    with pytest.raises(RevisionConflictError):
        session.apply(command, expected_revision=1)
    placed = session.apply(command, expected_revision=0)
    assert placed.tracks[0].metadata["recorded_audio"] == {"sample_rate": 8000, "channels": 2, "frames": 80}
    result = render_project(placed, tmp_path / "mix.wav", cache_dir=tmp_path / "cache", sample_rate=8000, tail_seconds=0)
    with wave.open(str(result.path), "rb") as mix:
        assert mix.getnframes() == 4080
        assert mix.readframes(4000) == b"\0" * 16000
        assert mix.readframes(80) == original
    assert not session.undo(expected_revision=1).tracks
    assert project_path.read_bytes() == previous and Path(asset.path).is_file()


@pytest.mark.parametrize("mode", ["normal", "disconnect", "alignment", "backed", "output-failed", "cancel-prep",
                                   "calibrated", "monitor", "monitor-denied", "punch"])
def test_windows_dialog_records_reviews_saves_and_inserts(tmp_path, monkeypatch, mode):
    pytest.importorskip("PySide6.QtMultimedia")
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtGui import QAction
    from PySide6.QtMultimedia import QAudioFormat, QtAudio
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

    from tunemoves.desktop.app import main
    from tunemoves.desktop import audio_record

    app = QApplication.instance() or QApplication(["audio-record-test"])
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    output = tmp_path / "take.wav"
    dry_frames = 9000 if mode == "punch" else 125
    waveform = struct.pack("<hh", 1100, -1200) * dry_frames
    source_ports = []
    cue_ports = []
    played = []
    calibrated_mode = mode == "calibrated"
    monitored = mode in {"monitor", "monitor-denied"}
    punched = mode == "punch"
    backed_mode = monitored or punched or mode in {"backed", "output-failed", "cancel-prep", "calibrated"}
    input_rate = 8000 if calibrated_mode or monitored or punched else 48000
    edited_frame = 4000 if punched else 3820 if calibrated_mode or monitored else 22920 if backed_mode else 23520

    class FakeInput:
        def description(self):
            return "PCM fixture input"

        def preferredFormat(self):
            fmt = QAudioFormat()
            fmt.setChannelCount(2)
            fmt.setSampleRate(input_rate)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            return fmt

        def isFormatSupported(self, fmt):
            return fmt.sampleRate() == input_rate and fmt.channelCount() == 2

    class Stream(QObject):
        readyRead = Signal()

        def __init__(self):
            super().__init__()
            self.data = b""

        def bytesAvailable(self):
            return len(self.data)

        def read(self, size):
            head, self.data = self.data[:size], self.data[size:]
            return head

        def feed(self, values):
            self.data += values
            self.readyRead.emit()

    class Input(QObject):
        stateChanged = Signal(object)

        def __init__(self, device, fmt, parent):
            super().__init__(parent)
            assert device.description() == "PCM fixture input" and fmt.sampleRate() == input_rate
            source_ports.append(self)
            self.stream = Stream()
            self.stopped = False

        def setBufferSize(self, size):
            assert size == 65536

        def start(self):
            return self.stream

        def stop(self):
            self.stopped = True
            self.stateChanged.emit(QtAudio.State.StoppedState)

        def error(self):
            return QtAudio.Error.NoError

    class Player(QObject):
        errorOccurred = Signal(object, str)

        def setAudioOutput(self, output):
            pass

        def setSource(self, url):
            self.source = url

        def stop(self):
            pass

        def play(self):
            played.append(self.source.toLocalFile())

    class CuePort:
        def __init__(self, parent, output, cue):
            assert output.description() == "Fixture headphones"
            if calibrated_mode and not cue_ports:
                assert (cue.rate, cue.start_frame, cue.frames) == (8000, 0, 13200)
            elif punched:
                assert (cue.rate, cue.start_frame, cue.frames) == (8000, 0, 12000)
                assert cue.pcm[-4:] == bytes(4)
            else:
                assert (cue.rate, cue.start_frame, cue.frames) == (8000, 4000, 4000)
            assert len(cue.pcm) == cue.frames * 4
            self.started = self.stopped = False
            self.state = "playing"
            cue_ports.append(self)

        def start(self):
            assert source_ports and not source_ports[-1].stopped
            self.started = True

        def status(self):
            return self.state

        def stop(self):
            self.stopped = True

    class Headphones(CuePort):
        def __init__(self, parent, output, cue, channels, level):
            super().__init__(parent, output, cue)
            assert channels == 2 and level == 15
            self.monitored = bytearray()
            self.level = level
            self.pumps = 0

        def feed(self, data):
            self.monitored.extend(data)

        def pump(self):
            self.pumps += 1

        def set_level(self, level):
            self.level = level

    def outputs():
        return [SimpleNamespace(description=lambda: "Fixture headphones")]

    taps = iter(([1_000_000_000, 1_010_000_000] if calibrated_mode else [])
                + [2_000_000_000, 2_012_500_000])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: (
        QMessageBox.StandardButton.No if mode == "monitor-denied" else QMessageBox.StandardButton.Yes
    ))
    monkeypatch.setattr(audio_record, "monotonic_ns", lambda: next(taps))
    monkeypatch.setattr(audio_record, "QtBackingOutput", CuePort)
    monkeypatch.setattr(audio_record, "QtHeadphoneOutput", Headphones)
    monkeypatch.setattr(audio_record, "QMediaDevices",
                        SimpleNamespace(audioInputs=lambda: [FakeInput()], audioOutputs=outputs))
    monkeypatch.setattr(audio_record, "QAudioSource", Input)
    monkeypatch.setattr(audio_record, "QMediaPlayer", Player)
    monkeypatch.setattr(audio_record, "QAudioOutput", lambda parent: object())
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(output), ""))
    backing = None
    previews = []
    if mode == "alignment" or backed_mode:
        from test_arrangement import wav, session_with_clip

        reference = wav(tmp_path / "backing.wav", [300] * 8000, rate=8000)
        session, _ = session_with_clip(reference)
        project = session.apply({"type": "set_section", "name": "Overdub", "start_tick": 480, "end_tick": 960},
                                session.revision)
        backing = render_project(project, tmp_path / "reference-mix.wav", cache_dir=tmp_path / "cache",
                                 sample_rate=8000, tail_seconds=0)

        class Preview:
            def __init__(self, parent, complete):
                pass

            def require_output(self):
                pass

            def stop(self):
                pass

            def play(self, payload):
                previews.append(payload)

        monkeypatch.setattr(audio_record, "QtBeatPlayback", Preview)
    else:
        project = new_project("Original score")
    path = save_project(project, tmp_path / "original.tunemoves.json")
    before = path.read_bytes()

    def wait_for(check):
        end = time.monotonic() + 8
        while not check():
            assert time.monotonic() < end, "Timed out waiting for the audio recorder"
            QTest.qWait(15)

    def dialog_exec(dialog):
        assert not source_ports and not dialog.record.isEnabled()
        dialog.device.setCurrentIndex(1)
        dialog.choose.click()
        dialog.seconds.setValue(1)
        dialog.start_tick.setValue(480)
        if backed_mode:
            dialog.anchor.setCurrentIndex(1)
            assert not dialog.with_backing.isChecked()
            dialog.with_backing.setChecked(True)
            assert not dialog.record.isEnabled()
            dialog.output_device.setCurrentIndex(1)
            if punched:
                dialog.punch.setChecked(True)
                assert not dialog.seconds.isEnabled()
            assert not dialog.with_monitor.isChecked()
            if monitored:
                dialog.with_monitor.setChecked(True)
                assert not dialog.calibrate.isEnabled()
        assert dialog.record.isEnabled() and not source_ports and not cue_ports
        if calibrated_mode:
            from test_audio_latency import loopback

            dialog.calibrate.click()
            assert dialog.phase == "calibrating"
            source_ports[0].stream.feed(loopback(rate=8000, offsets_us=(48000,) * 3))
            wait_for(lambda: dialog.phase == "idle")
            assert dialog.offset.value() == -48.0
            assert source_ports[0].stopped and cue_ports[0].stopped and not output.exists()
            assert not list(tmp_path.glob("tm-record-*"))
        before_ports = (len(source_ports), len(cue_ports))
        dialog.record.click()
        if mode == "monitor-denied":
            assert dialog.phase == "idle" and not source_ports and not cue_ports and not output.exists()
            dialog.reject()
            return 0
        if backed_mode:
            assert dialog.phase == "preparing" and (len(source_ports), len(cue_ports)) == before_ports
            if mode == "cancel-prep":
                dialog.stop_button.click()
                wait_for(lambda: dialog.phase == "idle")
                assert not source_ports and not cue_ports and not output.exists()
                dialog.reject()
                return 0
            wait_for(lambda: dialog.phase == "recording")
            assert cue_ports[-1].started
        port = source_ports[-1]
        port.stream.feed(waveform[:3])
        port.stream.feed(waveform[3:])
        if monitored:
            assert bytes(cue_ports[-1].monitored) == waveform
            wait_for(lambda: cue_ports[-1].pumps > 0)
            dialog.monitor_mute.click()
            assert cue_ports[-1].level == 0
        if mode == "disconnect":
            port.stateChanged.emit(QtAudio.State.StoppedState)
            assert "unexpectedly" in dialog.note.text()
        elif backed_mode:
            cue_ports[-1].state = "failed" if mode == "output-failed" else "finished"
            wait_for(lambda: dialog.phase == "review")
            assert cue_ports[-1].stopped
            if mode == "output-failed":
                assert "output stopped unexpectedly" in dialog.note.text()
        else:
            dialog.stop_button.click()
        assert port.stopped and dialog.phase == "review" and not dialog.monitor_timer.isActive()
        assert not output.exists() and not played
        dialog.audition.click()
        assert len(played) == 1 and Path(played[0]).name == "review.wav"
        dialog.save_button.click()
        wait_for(lambda: dialog.phase == "saved")
        with wave.open(str(output), "rb") as wav:
            assert tuple(array("h", wav.readframes(1))) == (1100, -1200)
            assert wav.getnframes() == dry_frames
        assert len(dialog.parent().controller.project.tracks) == len(project.tracks)
        if mode == "alignment" or backed_mode:
            if backed_mode:
                assert not dialog.anchor.isEnabled() and not dialog.lock_to_samples.isEnabled()
            else:
                dialog.anchor.setCurrentIndex(1)
                dialog.lock_to_samples.setChecked(True)
            if calibrated_mode:
                assert dialog.offset.value() == -48.0
                assert "sample 3,516" in dialog.placement.text()
            dialog.offset.setValue(-10.0)
            assert f"sample {edited_frame:,}" in dialog.placement.text()
            if punched:
                assert dialog.punch_only.isChecked()
                assert "4,180–8,180" in dialog.placement.text()
                dialog.punch_only.setChecked(False)
                assert dialog.planned_command()["clip"]["source_end"] == 9000
                dialog.punch_only.setChecked(True)
            dialog.backing_only.click()
            wait_for(lambda: len(previews) == 1)
            dialog.with_take.click()
            wait_for(lambda: len(previews) == 2)
            assert previews[0] != previews[1]
        else:
            assert not dialog.with_take.isEnabled()
        guard = dialog.can_insert
        dialog.can_insert = lambda: False
        dialog.insert.click()
        assert dialog.command is None and output.exists()
        assert "WAV is safe" in dialog.note.text()
        dialog.can_insert = guard
        dialog.insert.click()
        if mode == "alignment" or backed_mode:
            assert dialog.command["clip"]["sample_anchor"] == {"sample": edited_frame, "sample_rate": input_rate}
        else:
            assert dialog.command["clip"]["start_tick"] == 480
        return 1

    def app_exec(_):
        window, = [widget for widget in app.topLevelWidgets()
                   if isinstance(widget, QMainWindow) and widget.isVisible()]
        try:
            action, = [item for item in window.findChildren(QAction) if "Record audio" in item.text()]
            window.last_render = backing
            action.trigger()
            if mode in {"cancel-prep", "monitor-denied"}:
                assert window.controller.project.tracks == project.tracks and not output.exists()
                return 0
            clip, = track_clips(window.controller.project.tracks[-1])
            if punched:
                assert (clip.source_start, clip.source_end) == (4180, 8180)
            else:
                assert clip.source_end == 125
            if mode == "alignment" or backed_mode:
                assert clip.sample_anchor.sample == edited_frame
            else:
                assert clip.start_tick == 480 and clip.sample_anchor is None
            assert window.edit({"type": "undo"})
            assert window.controller.project.tracks == project.tracks
            assert path.read_bytes() == before and output.exists()
        finally:
            window.controller.open(path)
            window.close()
        return 0

    monkeypatch.setattr(audio_record.AudioRecordDialog, "exec", dialog_exec)
    monkeypatch.setattr(QApplication, "exec", app_exec)
    assert main([str(path)]) == 0


def test_backing_output_uses_bounded_pcm_and_closes_on_end(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtMultimedia")
    from PySide6.QtCore import QObject
    from PySide6.QtMultimedia import QAudioFormat, QtAudio
    from PySide6.QtWidgets import QApplication
    from tunemoves.desktop import backing_output
    from tunemoves.render.overdub import BackingCue

    app = QApplication.instance() or QApplication([])
    seen = []

    class Sink(QObject):
        def __init__(self, device, fmt, parent):
            super().__init__(parent)
            assert fmt.sampleRate() == 48000 and fmt.channelCount() == 2
            assert fmt.sampleFormat() == QAudioFormat.SampleFormat.Int16
            self._state = QtAudio.State.StoppedState
            seen.append(self)

        def setVolume(self, volume):
            assert volume == .25

        def state(self):
            return self._state

        def error(self):
            return QtAudio.Error.NoError

        def start(self, buffer):
            assert buffer.isOpen()
            self._state = QtAudio.State.ActiveState

        def stop(self):
            self._state = QtAudio.State.StoppedState

    monkeypatch.setattr(backing_output, "QAudioSink", Sink)
    cue = BackingCue(0, 48000, 10, b"\x01\x00\x02\x00" * 10)
    with pytest.raises(ValueError, match="selected output cannot play"):
        backing_output.QtBackingOutput(app, SimpleNamespace(isFormatSupported=lambda fmt: False), cue)
    assert not seen
    output = backing_output.QtBackingOutput(app, SimpleNamespace(isFormatSupported=lambda fmt: True), cue)
    output.start()
    assert output.status() == "playing"
    assert bytes(output.buffer.readAll()) == cue.pcm
    seen[0]._state = QtAudio.State.IdleState
    assert output.status() == "finished"
    output.stop()
    assert not output.buffer.isOpen()
