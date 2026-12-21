"""Explicit, bounded headphone playback for the recorder; never routes live input."""
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QtAudio


class QtBackingOutput:
    def __init__(self, parent, device, cue):
        fmt = QAudioFormat()
        fmt.setSampleRate(cue.rate)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            raise ValueError("The selected output cannot play stereo PCM16 at the preview rate.")
        self.buffer = QBuffer(parent)
        self.buffer.setData(QByteArray(cue.pcm))
        if not self.buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            self.buffer.deleteLater()
            raise RuntimeError("Could not open the prepared backing audio.")
        self.sink = QAudioSink(device, fmt, parent)
        self.sink.setVolume(.25)

    def start(self):
        self.sink.start(self.buffer)
        if self.sink.error() != QtAudio.Error.NoError:
            raise RuntimeError("The selected backing output could not start.")

    def status(self):
        if self.sink.error() != QtAudio.Error.NoError or self.sink.state() == QtAudio.State.StoppedState:
            return "failed"
        if self.sink.state() == QtAudio.State.IdleState and self.buffer.atEnd():
            return "finished"
        return "playing"

    def stop(self):
        try:
            self.sink.stop()
        finally:
            self.buffer.close()
            self.sink.deleteLater()
            self.buffer.deleteLater()
