"""Native spatial-object editor. Project edits are committed by the caller."""
from __future__ import annotations

from dataclasses import replace
import math

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QMessageBox, QPushButton, QSlider,
    QVBoxLayout, QWidget,
)

from tunemoves.core.spatial import SpatialSettings, object_position
from tunemoves.core.timing import TempoMap


class PositionMap(QWidget):
    """Top-down view: drag the object azimuth, with elevation edited separately."""

    changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 240)
        self.setAccessibleName("Top-down spatial position")
        self.position = None
        self.dragging = False
        self.preview_only = False

    def geometry_values(self):
        return QPointF(self.width() / 2, self.height() / 2), min(self.width(), self.height()) / 2 - 25

    def paintEvent(self, event):
        center, radius = self.geometry_values()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().mid().color(), 1))
        painter.drawEllipse(center, radius, radius)
        for label, direction in (("F", 0), ("R", 90), ("B", 180), ("L", 270)):
            rad = math.radians(direction)
            x, y = math.sin(rad), -math.cos(rad)
            edge = center + QPointF(x * radius, y * radius)
            painter.drawLine(center, edge)
            painter.setPen(self.palette().text().color())
            painter.drawText(edge + QPointF(x * 12 - 4, y * 12 + 4), label)
            painter.setPen(QPen(self.palette().mid().color(), 1))
        if self.position is None:
            return
        for side, size, color in ((-1, 4, "#44aacc"), (1, 4, "#44aacc"), (0, 7, "#eaa34e")):
            azimuth, _ = object_position(self.position, side)
            rad = math.radians(azimuth)
            point = center + QPointF(math.sin(rad), -math.cos(rad)) * (radius * .82)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(point, size, size)

    def move_to(self, point):
        center, _ = self.geometry_values()
        offset = point - center
        if math.hypot(offset.x(), offset.y()) >= 5:
            self.changed.emit(round(math.degrees(math.atan2(offset.x(), -offset.y())), 1))

    def mousePressEvent(self, event):
        if not self.preview_only and event.button() == Qt.MouseButton.LeftButton:
            self.dragging = True
            self.move_to(event.position())

    def mouseMoveEvent(self, event):
        if self.dragging:
            self.move_to(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.dragging:
                self.move_to(event.position())
            self.dragging = False


class SpatialEditor(QDialog):
    def __init__(self, track_name: str, settings: SpatialSettings, ticks_per_beat: int,
                 parent=None, *, tempo_map=None, sample_rate=48000):
        super().__init__(parent)
        self.setWindowTitle(f"Spatial position: {track_name}")
        self.frames = list(settings.keyframes)
        self.ticks_per_beat = ticks_per_beat
        self.tempo_map = tempo_map or TempoMap(ticks_per_beat=ticks_per_beat)
        self.sample_rate = sample_rate
        outer = QVBoxLayout(self)
        outer.addWidget(QLabel("Drag the orange point to pan. Blue points show stereo spread."))
        content = QHBoxLayout()
        outer.addLayout(content)
        self.map = PositionMap()
        content.addWidget(self.map, 1)
        right = QVBoxLayout()
        content.addLayout(right, 1)
        self.list = QListWidget()
        self.list.setAccessibleName("Spatial keyframes")
        right.addWidget(self.list)
        actions = QHBoxLayout()
        self.add_button = QPushButton("Add keyframe…")
        self.move_button = QPushButton("Move to tick…")
        self.remove_button = QPushButton("Remove")
        for button in (self.add_button, self.move_button, self.remove_button):
            button.setAutoDefault(False)
            actions.addWidget(button)
        right.addLayout(actions)

        form = QFormLayout()
        right.addLayout(form)
        self.controls = {}
        for name, label, lo, hi, step in (
            ("azimuth", "Azimuth (°)", -180, 180, 1),
            ("elevation", "Elevation (°)", -90, 90, 1),
            ("spread", "Stereo spread (°)", 0, 180, 1),
            ("gain_db", "Spatial gain (dB)", -96, 12, .1),
        ):
            control = QDoubleSpinBox()
            control.setRange(lo, hi)
            control.setDecimals(6)
            control.setSingleStep(step)
            control.valueChanged.connect(lambda value, k=name: self.change_value(k, value))
            self.controls[name] = control
            form.addRow(label, control)

        self.mode = QComboBox()
        self.mode.addItems(["off", "near", "mid", "far"])
        self.mode.setCurrentText(settings.binaural_mode)
        self.mode.setToolTip("Authoring intent only. This does not enable HRTF playback.")
        form.addRow("Binaural intent", self.mode)

        self.motion = QSlider(Qt.Orientation.Horizontal)
        self.motion.setAccessibleName("Preview authored motion without editing")
        self.motion.setToolTip("Read-only preview across the existing keyframes")
        self.motion.setRange(0, 10000)
        self.motion_label = QLabel()
        outer.addWidget(self.motion_label)
        outer.addWidget(self.motion)
        self.motion.valueChanged.connect(self.preview_motion)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.map.changed.connect(self.controls["azimuth"].setValue)
        self.list.currentRowChanged.connect(self.show_frame)
        self.list.itemClicked.connect(lambda _: self.show_frame(self.list.currentRow()))
        self.add_button.clicked.connect(self.add_frame)
        self.move_button.clicked.connect(self.move_frame)
        self.remove_button.clicked.connect(self.remove_frame)
        self.rebuild(0)

    def settings(self):
        return SpatialSettings(tuple(self.frames), self.mode.currentText())

    def rebuild(self, tick: int):
        self.frames.sort(key=lambda frame: frame.tick)
        self.list.clear()
        for frame in self.frames:
            beat = frame.tick / self.ticks_per_beat
            self.list.addItem(f"Tick {frame.tick}  /  beat {beat:.3f}")
        self.list.setCurrentRow(next(i for i, frame in enumerate(self.frames) if frame.tick == tick))

    def show_frame(self, index: int):
        self.move_button.setEnabled(index > 0)
        self.remove_button.setEnabled(index > 0)
        self.add_button.setEnabled(len(self.frames) < 10000)
        if index < 0:
            return
        self.map.preview_only = False
        self.map.position = self.frames[index]
        self.map.update()
        end = self.tempo_map.to_samples(self.frames[-1].tick, self.sample_rate)
        self.motion.setEnabled(end > 0)
        with_position = self.tempo_map.to_samples(self.frames[index].tick, self.sample_rate)
        previous = self.motion.blockSignals(True)
        self.motion.setValue(round(10000 * with_position / end) if end else 0)
        self.motion.blockSignals(previous)
        self.motion_label.setText(f"Motion preview: {with_position / self.sample_rate:.3f} s")
        for field, control in self.controls.items():
            was_blocked = control.blockSignals(True)
            control.setValue(getattr(self.frames[index], field))
            control.blockSignals(was_blocked)

    def preview_motion(self, step: int):
        curve = self.settings().sample_curve(self.tempo_map, self.sample_rate)
        sample = round(curve.samples[-1] * step / 10000)
        position = curve.at(sample)
        self.map.preview_only = True
        self.map.position = position
        self.map.update()
        self.motion_label.setText(
            f"Motion preview: {sample / self.sample_rate:.3f} s · "
            f"{position.azimuth:.1f}° azimuth, {position.elevation:.1f}° elevation "
            "(select a keyframe to edit)"
        )

    def change_value(self, field: str, value: float):
        index = self.list.currentRow()
        if index >= 0:
            self.frames[index] = replace(self.frames[index], **{field: value})
            self.show_frame(index)

    def request_tick(self, title: str, suggested: int, original=None):
        text, accepted = QInputDialog.getText(self, title, "MIDI tick (first beat = 0):", text=str(suggested))
        if not accepted:
            return None
        try:
            tick = int(text)
            if not (0 < tick <= 9_007_199_254_740_991):
                raise ValueError
            if tick != original and any(frame.tick == tick for frame in self.frames):
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, title, "Enter a unique positive whole tick within the workspace range.")
            return None
        return tick

    def add_frame(self):
        index = self.list.currentRow()
        if index < 0 or len(self.frames) >= 10000:
            return
        candidate = self.frames[-1].tick + self.ticks_per_beat
        tick = self.request_tick("Add spatial keyframe", candidate)
        if tick is not None:
            self.frames.append(replace(self.frames[index], tick=tick))
            self.rebuild(tick)

    def move_frame(self):
        index = self.list.currentRow()
        if index <= 0:
            return
        frame = self.frames[index]
        tick = self.request_tick("Move spatial keyframe", frame.tick, frame.tick)
        if tick is not None:
            self.frames[index] = replace(frame, tick=tick)
            self.rebuild(tick)

    def remove_frame(self):
        index = self.list.currentRow()
        if index > 0:
            self.frames.pop(index)
            self.rebuild(self.frames[index - 1].tick)
