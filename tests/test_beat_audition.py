"""Bounded and sample-aligned A/B review, independent of speaker hardware."""
from array import array
from io import BytesIO
import sys
import wave

import pytest

from test_arrangement import session_with_clip, wav
from test_stemlab_beat_grid import review as review
from tunemoves.core.arrangement import track_clips
from tunemoves.core.beat_audition import render_audition
from tunemoves.integrations.stemlab_beat_grid import preview_grid, read_evidence
from tunemoves.platform.process import ProcessCancelled


def decode(payload):
    with wave.open(BytesIO(payload), "rb") as source:
        shape = source.getframerate(), source.getnchannels(), source.getnframes()
        samples = array("h", source.readframes(source.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    return shape, samples


def test_comparison_renders_identical_window_and_measured_click_positions(review):
    session, track, clip, report, _, path = review
    project = session.project
    original = path.read_bytes()
    evidence = read_evidence(project, track, clip, report)
    _, command = preview_grid(project, track, clip, evidence, 0, 1, 1)
    dry = render_audition(project, track, clip, 800, "source")
    current = render_audition(project, track, clip, 800, "current")
    proposal = render_audition(project, track, clip, 800, "proposed", command)
    for result in (dry, current, proposal):
        assert (result.first_source_sample, result.frames) == (800, 19200)
        assert decode(result.wav)[0] == (8000, 1, 19200)
    assert dry.click_samples == ()
    assert current.click_samples == (0, 4000, 8000, 12000, 16000)
    assert proposal.click_samples == (0, 4000, 7840, 12000, 16160)
    dry_samples, old_samples, new_samples = [decode(item.wav)[1] for item in (dry, current, proposal)]
    assert dry_samples[7850] == old_samples[7850] == 0
    assert new_samples[7850] != 0
    assert new_samples[8000:8030] != old_samples[8000:8030]
    assert path.read_bytes() == original
    assert session.project.to_dict() == project.to_dict()


def test_audition_window_and_source_gain_are_bounded(tmp_path):
    source = wav(tmp_path / "long.wav", [10000] * 120_000, rate=8000)
    session, track = session_with_clip(source)
    clip, = track_clips(session.project.tracks[0])
    project = session.apply({"type": "update_audio_clip", "track_id": track, "clip_id": clip.id,
                             "changes": {"sample_anchor": {"sample": 0, "sample_rate": 48000},
                                         "source_start": 1600, "source_end": 110_000}}, session.revision)
    result = render_audition(project, track, clip.id, 48_000, "source")
    assert (result.first_source_sample, result.frames) == (32_000, 64_000)
    shape, values = decode(result.wav)
    assert shape == (8000, 1, 64000)
    assert values[0] == values[-1] == 0 and max(values) == 6300


def test_audition_rejects_incorrect_or_changed_source_and_can_cancel(review):
    session, track, clip, _, _, path = review
    project = session.project
    with pytest.raises(ValueError, match="audition event sample"):
        render_audition(project, track, clip, 799, "current")
    with pytest.raises(ValueError, match="valid proposal"):
        render_audition(project, track, clip, 800, "proposed",
                        {"track_id": track, "clip_id": clip, "source_samples": [801]})

    def cancel():
        raise ProcessCancelled("stopped")

    with pytest.raises(ProcessCancelled):
        render_audition(project, track, clip, 800, "current", check=cancel)
    path.write_bytes(path.read_bytes()[:-1] + b"x")
    with pytest.raises(ValueError, match="changed"):
        render_audition(project, track, clip, 800, "source")


def test_desktop_audition_switch_stop_and_close_without_edit(review, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    import time

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from tunemoves.desktop import beat_audition
    from tunemoves.desktop.beat_grid_review import BeatGridDialog

    class Playback:
        def __init__(self, _parent, _finished):
            self.busy = False
            self.played = []

        def require_output(self):
            pass

        def play(self, wav_bytes):
            self.busy = True
            self.played.append(wav_bytes)

        def stop(self):
            self.busy = False

    monkeypatch.setattr(beat_audition, "QtBeatPlayback", Playback)
    app = QApplication.instance() or QApplication([])
    session, track, clip, report, _, _ = review
    project = session.project
    evidence = read_evidence(project, track, clip, report)
    dialog = BeatGridDialog(None, project, track, clip, evidence)
    player = dialog.audition

    def await_play(count):
        expiry = time.monotonic() + 5
        while len(player.playback.played) < count:
            assert time.monotonic() < expiry, player.note.text()
            QTest.qWait(20)

    try:
        player.buttons["current"].click()
        await_play(1)
        assert player.stop_button.isEnabled()
        player.buttons["proposed"].click()
        await_play(2)
        assert player.playback.played[0] != player.playback.played[1]
        dialog.quarter.setValue(0)
        assert not player.playback.busy and not player.buttons["proposed"].isEnabled()
        assert player.buttons["source"].isEnabled()
        player.buttons["source"].click()
        await_play(3)
        player.stop_button.click()
        assert not player.playback.busy
        player.buttons["current"].click()
        assert player.future is not None
    finally:
        dialog.reject()
    QTest.qWait(100)
    assert player.closed and player.future is None and len(player.playback.played) == 3
    assert session.project.to_dict() == project.to_dict()
    assert app is QApplication.instance()
