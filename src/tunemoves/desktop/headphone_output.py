"""Push bounded mixed blocks through one explicitly selected Qt audio output."""
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QtAudio

from tunemoves.core.headphone_monitor import HeadphoneMix

TARGET_MS = 25


class QtHeadphoneOutput:
    def __init__(self, parent, device, cue, channels, gain_percent):
        fmt = QAudioFormat()
        fmt.setSampleRate(cue.rate)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            raise ValueError("The selected headphones cannot play stereo PCM16 at the capture rate.")
        self.mix = HeadphoneMix(cue.pcm, cue.rate, channels, gain_percent)
        self.capacity = (cue.rate * TARGET_MS // 1000) * 4
        self.sink = QAudioSink(device, fmt, parent)
        self.sink.setBufferSize(self.capacity)
        # Headroom for each stream is set in the mixer, not again here.
        self.sink.setVolume(1.0)
        self.writer = None
        self.pending = b""

    def failed(self):
        states = {QtAudio.Error.NoError, getattr(QtAudio.Error, "UnderrunError", QtAudio.Error.NoError)}
        return self.sink.error() not in states or self.sink.state() == QtAudio.State.StoppedState

    def start(self):
        self.writer = self.sink.start()
        if self.writer is None or self.failed():
            raise RuntimeError("The selected headphone output could not start.")
        self.pump()

    def feed(self, data):
        self.mix.feed(data)

    def set_level(self, gain_percent):
        self.mix.gain = gain_percent / 100

    def pump(self):
        if self.writer is None or self.failed():
            return
        free = max(0, self.sink.bytesFree())
        buffered = max(0, self.sink.bufferSize() - free)
        allowed = min(free, max(0, self.capacity - buffered))
        if not allowed:
            return
        if not self.pending:
            self.pending = self.mix.render(min(4096, allowed // 4))
        if not self.pending:
            return
        # A QIODevice may accept only a prefix. Keep the remainder in order.
        part = self.pending[:allowed]
        accepted = self.writer.write(part)
        if not 0 <= accepted <= len(part):
            raise RuntimeError("Writing to the headphone output failed.")
        self.pending = self.pending[accepted:]

    def status(self):
        if self.failed():
            return "failed"
        if self.mix.exhausted and not self.pending and self.sink.state() == QtAudio.State.IdleState:
            return "finished"
        return "playing"

    def stop(self):
        self.writer = None
        self.pending = b""
        self.sink.stop()
        self.sink.deleteLater()
