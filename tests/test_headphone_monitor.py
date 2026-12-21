"""Bounded PCM foldback and push output, using no physical audio devices."""
from array import array
from types import SimpleNamespace

import pytest

from tunemoves.core.headphone_monitor import HeadphoneMix
from tunemoves.render.overdub import BackingCue


def pcm(*samples):
    return array("h", samples).tobytes()


def test_split_mono_frames_mix_to_stereo_without_delaying_backing():
    mixer = HeadphoneMix(pcm(1000, -1000) * 3, 8000, 1, 25)
    dry = pcm(400, -800)
    mixer.feed(dry[:1])
    mixer.feed(dry[1:])
    assert mixer.render(1) == pcm(350, -150)
    assert mixer.render(2) == pcm(50, -450, 250, -250)
    assert mixer.exhausted and mixer.missing == 1


def test_backpressure_discards_old_frames_and_keeps_stereo_headroom():
    mixer = HeadphoneMix(pcm(32767, -32768) * 400, 8000, 2, 40)
    mixer.feed(pcm(100, 100) * 80 + pcm(32767, -32768) * 320)
    assert mixer.dropped == 80
    assert mixer.render(1) == pcm(21299, -21299)
    assert mixer.render(320)[-4:] == pcm(8192, -8192) and mixer.missing == 1


def test_push_output_keeps_partial_bytes_in_order_then_stops(monkeypatch):
    pytest.importorskip("PySide6.QtMultimedia")
    from PySide6.QtCore import QObject
    from PySide6.QtMultimedia import QtAudio
    from tunemoves.desktop import headphone_output

    class Sink(QObject):
        def __init__(self, device, fmt, parent):
            super().__init__(parent)
            assert fmt.channelCount() == 2 and fmt.sampleRate() == 8000
            self.bytes = bytearray()
            self.closed = False

        def setBufferSize(self, size):
            assert size == 800

        def setVolume(self, volume):
            assert volume == 1

        def start(self):
            return self

        def write(self, part):
            self.bytes.extend(part[:3])
            return len(part[:3])

        def bufferSize(self):
            return 800

        def bytesFree(self):
            return 800

        def state(self):
            return QtAudio.State.IdleState

        def error(self):
            return QtAudio.Error.NoError

        def stop(self):
            self.closed = True

    monkeypatch.setattr(headphone_output, "QAudioSink", Sink)
    cue = BackingCue(0, 8000, 2, pcm(1000, -1000, 2000, 2000))
    output = headphone_output.QtHeadphoneOutput(None, SimpleNamespace(isFormatSupported=lambda fmt: True), cue, 1, 25)
    output.feed(pcm(400, 800))
    output.start()
    assert output.status() == "playing"
    output.pump()
    output.pump()
    assert bytes(output.sink.bytes) == pcm(350, -150, 700, 700)
    assert output.status() == "finished"
    output.stop()
    assert output.sink.closed
