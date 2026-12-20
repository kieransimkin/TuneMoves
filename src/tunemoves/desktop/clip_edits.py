"""Native clip split and crossfade inspector backed by project commands."""
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from tunemoves.core.arrangement import audio_assets, track_clips
from tunemoves.core.crossfades import CURVES, project_overlap, track_crossfades


class ClipEditDialog(QDialog):
    def __init__(self, parent, current, apply):
        super().__init__(parent)
        self.setWindowTitle("Clip splits and crossfades")
        self.resize(600, 320)
        self.current, self.apply = current, apply
        outer = QVBoxLayout(self)
        form = QFormLayout()
        outer.addLayout(form)
        self.track = QComboBox()
        self.outgoing = QComboBox()
        self.incoming = QComboBox()
        self.tick = QLineEdit()
        self.tick.setMaxLength(16)
        self.curve = QComboBox()
        for curve, label in zip(CURVES, ("Linear (constant gain)", "Equal power"), strict=True):
            self.curve.addItem(label, curve)
        self.curve.setCurrentIndex(1)
        form.addRow("Audio track", self.track)
        form.addRow("Clip to split / outgoing clip", self.outgoing)
        form.addRow("Split at project tick", self.tick)
        form.addRow("Incoming clip", self.incoming)
        form.addRow("Crossfade curve", self.curve)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        outer.addWidget(self.preview)
        row = QHBoxLayout()
        outer.addLayout(row)
        self.split_button = QPushButton("Split clip")
        self.crossfade_button = QPushButton("Set crossfade")
        self.remove_button = QPushButton("Remove crossfade")
        done = QPushButton("Done")
        for button, slot in ((self.split_button, self.split), (self.crossfade_button, self.set_crossfade),
                             (self.remove_button, self.remove_crossfade), (done, self.accept)):
            button.clicked.connect(slot)
            row.addWidget(button)
        done.setDefault(True)
        self.status = QLabel("Edits are undoable. Source WAVs stay unchanged.")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.track.currentIndexChanged.connect(self.refresh_clips)
        self.outgoing.currentIndexChanged.connect(self.pick_split_tick)
        self.incoming.currentIndexChanged.connect(self.describe)
        for track in current().tracks:
            if track_clips(track):
                self.track.addItem(f"{self.track.count() + 1}. {track.name}", track.id)
        self.refresh_clips()

    def get_track(self, project):
        return next((t for t in project.tracks if t.id == self.track.currentData()), None)

    def refresh_clips(self):
        project = self.current()
        track = self.get_track(project)
        old = (self.outgoing.currentData(), self.incoming.currentData())
        clock = project.tempo_map
        clips = sorted(track_clips(track), key=lambda item: item.start_seconds(clock)) if track else []
        for box, ident, default in zip((self.outgoing, self.incoming), old, (0, 1), strict=True):
            box.blockSignals(True)
            box.clear()
            for i, clip in enumerate(clips, 1):
                box.addItem(f"{i}. {clip.label}  (tick {clip.display_tick(clock)})", clip.id)
            index = box.findData(ident) if ident is not None else -1
            box.setCurrentIndex(index if index >= 0 else min(default, box.count() - 1))
            box.blockSignals(False)
        self.pick_split_tick()

    def pick_split_tick(self):
        project = self.current()
        track = self.get_track(project)
        item = next((clip for clip in track_clips(track) if clip.id == self.outgoing.currentData()),
                    None) if track else None
        if item:
            clock = project.tempo_map
            end = item.end_seconds(clock, audio_assets(project)[item.asset_id])
            self.tick.setText(str(clock.to_tick((item.start_seconds(clock) + end) / 2)))
        else:
            self.tick.clear()
        self.describe()

    def describe(self):
        project = self.current()
        track = self.get_track(project)
        clips = {clip.id: clip for clip in track_clips(track)} if track else {}
        left, right = clips.get(self.outgoing.currentData()), clips.get(self.incoming.currentData())
        rows = track_crossfades(track) if track else []
        existing = next((item for item in rows
                         if left and right and (item.outgoing_id, item.incoming_id) == (left.id, right.id)), None)
        if existing:
            self.curve.setCurrentIndex(self.curve.findData(existing.curve))
        overlap = project_overlap(project, left, right, audio_assets(project)) if left and right else None
        self.split_button.setEnabled(left is not None and not any(row.links(left.id) for row in rows))
        self.crossfade_button.setEnabled(overlap is not None)
        self.remove_button.setEnabled(existing is not None)
        if overlap:
            duration = 1000 * (overlap[1] - overlap[0]) / project.sample_rate
            self.preview.setText(f"{duration:,.2f} ms of overlap. " + (
                "This pair already has a crossfade." if existing else "Set a crossfade across the overlap."))
        elif existing:
            self.preview.setText("This link is inactive until an ordered overlap is restored.")
        else:
            self.preview.setText("For a crossfade, the incoming clip must begin inside and end after the outgoing clip.")

    def commit(self, command, message):
        project = self.current()
        track = self.get_track(project)
        if track and self.apply({"track_id": track.id, **command}, project.revision):
            self.refresh_clips()
            self.status.setText(message)
        else:
            self.status.setText("Edit not applied. Check the split position or existing links.")

    def split(self):
        raw = self.tick.text().strip()
        if not raw.isascii() or not raw.isdecimal():
            self.status.setText("Enter a nonnegative project tick.")
            return
        self.commit({"type": "split_audio_clip", "clip_id": self.outgoing.currentData(),
                     "split_tick": int(raw)}, "Clip split. Undo rejoins it without changing the WAV.")

    def set_crossfade(self):
        self.commit({"type": "set_audio_crossfade", "outgoing_id": self.outgoing.currentData(),
                     "incoming_id": self.incoming.currentData(), "curve": self.curve.currentData()},
                    "Crossfade set. Render for playback to hear it.")

    def remove_crossfade(self):
        self.commit({"type": "remove_audio_crossfade", "outgoing_id": self.outgoing.currentData(),
                     "incoming_id": self.incoming.currentData()}, "Crossfade removed.")
