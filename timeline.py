"""Compact frame timeline with draggable playhead and per-part key markers."""
from __future__ import annotations

from i18n import tr

import math
from pathlib import Path
from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from baker import audio_rms_per_frame
from models import SLOT_PARENTS, Project, slot_label


class TimelineWidget(QWidget):
    frameChanged = pyqtSignal(int)
    trackSelected = pyqtSignal(str, str)
    audioClipMoved = pyqtSignal(str, int)

    LABEL_W = 188
    HEADER_H = 28
    ROW_H = 27
    STEP = 13
    AUDIO_H = 66
    _wave_cache: dict[tuple[str, int, int], list[float]] = {}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = Project()
        self.characters = {}
        self.frame = 0
        self.selected: tuple[str, str] | None = None
        self.rows: list[tuple[str, str, str]] = []
        self._audio_drag = None
        self._audio_preview_starts: dict[str, int] = {}
        self.setMouseTracking(True)
        self.setMinimumHeight(self.HEADER_H + self.ROW_H)
        self.update_data(self.project, {}, 0, None)

    def update_data(self, project: Project, characters: dict, frame: int,
                    selected: tuple[str, str] | None) -> None:
        self.project = project
        self.characters = characters
        self.frame = max(0, min(project.frame_count-1, int(frame)))
        self.selected = selected
        self.rows = []
        for instance in project.instances:
            character = characters.get(instance.character_folder)
            slots = character.parts if character else SLOT_PARENTS
            for slot in slots:
                self.rows.append((instance.id, slot, instance.name))
        for obj in project.scene_objects:
            label_key = "scene.layer_background" if obj.kind == "background" else "scene.layer_prop"
            self.rows.append((obj.id, "prop", tr(label_key, name=obj.name)))
        width = self.LABEL_W + project.frame_count * self.STEP + 32
        height = self.HEADER_H + max(1, len(self.rows)) * self.ROW_H + self._audio_lane_height()
        self.setFixedSize(width, height)
        self.update()

    def sizeHint(self):
        return self.size()

    def _audio_lane_height(self) -> int:
        clip_count = sum(1 for instance in self.project.instances
                         if instance.audio_path and Path(instance.audio_path).is_file())
        return max(self.AUDIO_H, min(240, 4 + clip_count*24))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#171a20"))
        painter.setFont(self.font())
        width = self.width()
        painter.fillRect(0, 0, width, self.HEADER_H, QColor("#20242c"))
        painter.setPen(QPen(QColor("#a8b0be")))
        painter.drawText(10, 19, tr("timeline.layer_character_header"))
        for frame in range(0, self.project.frame_count, 10):
            x = self.LABEL_W + frame*self.STEP
            painter.setPen(QPen(QColor("#8a93a2")))
            painter.drawText(x-4, 18, str(frame))
            painter.setPen(QPen(QColor("#303540"), 1))
            painter.drawLine(x, self.HEADER_H, x, self.height())
        painter.setPen(QPen(QColor("#303540"), 1))
        painter.drawLine(0, self.HEADER_H, width, self.HEADER_H)
        row_lookup = {inst.id: inst for inst in self.project.instances}
        object_lookup = {obj.id: obj for obj in self.project.scene_objects}
        for index, (instance_id, slot, instance_name) in enumerate(self.rows):
            y = self.HEADER_H + index*self.ROW_H
            selected = self.selected == (instance_id, slot)
            painter.fillRect(0, y, width, self.ROW_H,
                             QColor("#29243a") if selected else QColor("#1b1e25") if index % 2 else QColor("#191c22"))
            painter.setPen(QPen(QColor("#a68cff" if selected else "#7e8796")))
            label = f"{instance_name}  ›  {slot_label(slot) if slot != 'prop' else tr('scene.prop')}"
            painter.drawText(10, y+18, label[:28])
            instance = row_lookup.get(instance_id)
            obj = object_lookup.get(instance_id)
            track = instance.tracks.get(slot) if instance else obj.track if obj else None
            if track:
                for frame in track.keys:
                    x = self.LABEL_W + frame*self.STEP
                    cy = y + self.ROW_H/2
                    painter.save()
                    painter.translate(QPointF(x, cy))
                    painter.rotate(45)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor("#b8a4ff" if selected else "#8d79c9"))
                    painter.drawRect(-4, -4, 8, 8)
                    painter.restore()
                for frame in track.sprite_keys:
                    x = self.LABEL_W + frame*self.STEP
                    cy = y + self.ROW_H/2
                    painter.setPen(QPen(QColor("#13161c"), 1))
                    painter.setBrush(QColor("#57cbbb" if selected else "#398f87"))
                    painter.drawEllipse(QPointF(x, cy), 4.2, 4.2)
            painter.setPen(QPen(QColor("#2b3039"), 1))
            painter.drawLine(0, y+self.ROW_H, width, y+self.ROW_H)
        self._paint_audio_lane(painter)
        play_x = self.LABEL_W + self.frame*self.STEP
        painter.setPen(QPen(QColor("#f0d081"), 2))
        painter.drawLine(play_x, 0, play_x, self.height())
        painter.setBrush(QColor("#f0d081"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(play_x-5, 0), QPointF(play_x+5, 0), QPointF(play_x, 8)]))
        painter.end()

    def _audio_clips(self):
        clips = []
        for instance in self.project.instances:
            if not instance.audio_path or not Path(instance.audio_path).is_file(): continue
            try:
                resolved = Path(instance.audio_path).resolve()
                key = (str(resolved), resolved.stat().st_mtime_ns, self.project.fps)
            except OSError:
                continue
            if key not in self._wave_cache:
                try: self._wave_cache[key] = audio_rms_per_frame(instance.audio_path, self.project.fps)
                except (OSError, RuntimeError, ValueError, ImportError): self._wave_cache[key] = []
                if len(self._wave_cache) > 64: self._wave_cache.pop(next(iter(self._wave_cache)))
            start = self._audio_preview_starts.get(instance.id, instance.audio_start_frame)
            clips.append((instance, self._wave_cache[key], start))
        return clips

    def _paint_audio_lane(self, painter: QPainter) -> None:
        lane_y = self.HEADER_H + max(1, len(self.rows))*self.ROW_H
        lane_height = self._audio_lane_height()
        painter.fillRect(0, lane_y, self.width(), lane_height, QColor("#141c22"))
        painter.setPen(QPen(QColor("#6fc9bb")))
        painter.drawText(10, lane_y+19, tr("timeline.audio_channel"))
        clips = self._audio_clips()
        if not clips:
            painter.setPen(QPen(QColor("#71808c")))
            painter.drawText(self.LABEL_W, lane_y+21, tr("ui.timeline.d9add2fee197"))
        if clips:
            strip_h = max(12.0, (lane_height-4)/len(clips))
            colors = (QColor("#285f62"), QColor("#394f79"), QColor("#68513a"), QColor("#624265"))
            for index, (instance, values, start) in enumerate(clips):
                y = lane_y+2+index*strip_h
                width_frames = max(1, math.ceil(instance.audio_duration_sec*self.project.fps)) if instance.audio_duration_sec > 0 else max(2, len(values))
                x0 = self.LABEL_W+start*self.STEP
                clip_left = max(self.LABEL_W, x0)
                clip_right = min(self.width(), x0+width_frames*self.STEP)
                if clip_right <= clip_left: continue
                painter.fillRect(int(clip_left), int(y), int(clip_right-clip_left), int(strip_h-2), colors[index%len(colors)])
                painter.setPen(QPen(QColor("#7ccfc3"), 1))
                painter.drawRect(int(clip_left), int(y), int(clip_right-clip_left), int(strip_h-2))
                painter.setPen(QPen(QColor("#e4f3ef")))
                painter.drawText(int(clip_left+4), int(y+12), Path(instance.audio_path).name[:18])
                center_y = y+strip_h*.61
                painter.setPen(QPen(QColor("#a9e6dc"), 1))
                for frame_offset, amplitude in enumerate(values):
                    x = x0+(frame_offset+.5)*self.STEP
                    if x < clip_left or x > clip_right: continue
                    half = max(1.0, min((strip_h-17)*.5, amplitude*(strip_h-17)*.5))
                    painter.drawLine(QPointF(x, center_y-half), QPointF(x, center_y+half))
        painter.setPen(QPen(QColor("#303540"), 1))
        painter.drawLine(0, lane_y+lane_height-1, self.width(), lane_y+lane_height-1)

    def _seek_from_event(self, event) -> None:
        frame = round((event.position().x()-self.LABEL_W)/self.STEP)
        frame = max(0, min(self.project.frame_count-1, frame))
        row_index = int((event.position().y()-self.HEADER_H)//self.ROW_H)
        if 0 <= row_index < len(self.rows):
            instance_id, slot, _ = self.rows[row_index]
            self.selected = (instance_id, slot)
            self.trackSelected.emit(instance_id, slot)
        self.frame = frame
        self.update()
        self.frameChanged.emit(frame)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            lane_y = self.HEADER_H + max(1, len(self.rows))*self.ROW_H
            if event.position().y() >= lane_y:
                clips = self._audio_clips()
                if clips:
                    strip_h = max(12.0, (self._audio_lane_height()-4)/len(clips))
                    x = event.position().x()
                    y = event.position().y()
                    for index, (instance, values, start) in enumerate(clips):
                        current_start = self._audio_preview_starts.get(instance.id, instance.audio_start_frame)
                        duration = max(1, math.ceil(instance.audio_duration_sec*self.project.fps)) if instance.audio_duration_sec > 0 else max(2, len(values))
                        left = self.LABEL_W+current_start*self.STEP
                        top = lane_y+2+index*strip_h
                        if top <= y <= top+strip_h-2 and left <= x <= left+duration*self.STEP:
                            self._audio_drag = {"instance_id": instance.id, "offset": round((x-self.LABEL_W)/self.STEP)-current_start,
                                                "old_start": current_start, "new_start": current_start}
                            self.grabMouse(); event.accept(); return
            self.grabMouse()
            self._seek_from_event(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            if self._audio_drag:
                frame = round((event.position().x()-self.LABEL_W)/self.STEP)
                self._audio_drag["new_start"] = max(0, min(self.project.frame_count-1,
                    frame-self._audio_drag["offset"]))
                self._audio_preview_starts[self._audio_drag["instance_id"]] = self._audio_drag["new_start"]
                self.update(); event.accept(); return
            self._seek_from_event(event)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.releaseMouse()
            if self._audio_drag:
                drag = self._audio_drag; self._audio_drag = None
                self._audio_preview_starts.pop(drag["instance_id"], None)
                if drag["new_start"] != drag["old_start"]:
                    self.audioClipMoved.emit(drag["instance_id"], drag["new_start"])
                self.update(); event.accept(); return
        super().mouseReleaseEvent(event)

