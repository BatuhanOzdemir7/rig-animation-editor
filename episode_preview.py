"""Interactive episode preview and target handles."""
from __future__ import annotations

import copy
import json
import math
import shutil
import tempfile
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QBrush, QFont, QPainter, QPen, QPixmap, QPolygonF
from audio_engine import (QAudio, QAudioFormat, QAudioOutput, QAudioSource,
                          QMediaDevices, QMediaPlayer, load_audio_mono, process_audio_file)
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPixmapItem,
    QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene, QGraphicsTextItem,
    QFrame, QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from baker import bake_blinks, bake_transform_cycle, find_variant
from canvas import STAGE_RECT
from exporter import (ExportCancelledError, ExportWorker, _render_scene,
                      _run_cancellable, export_project)
from models import Pose, Project, SceneInstance, SceneObject


from models import Project, SceneInstance

class _TargetHandle(QGraphicsEllipseItem):
    def __init__(self, owner, line: ScriptLine):
        super().__init__(-8,-8,16,16)
        self.owner=owner; self.line_data=line
        self.setBrush(QBrush(QColor("#ffd36a"))); self.setPen(QPen(QColor("#312710"),2))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges,True)
        self.setZValue(1800); self.setCursor(Qt.CursorShape.SizeAllCursor)

    def itemChange(self, change, value):
        result=super().itemChange(change,value)
        if change==QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.owner._target_dragged(self.line_data,self.scenePos())
        return result

    def mouseReleaseEvent(self,event):
        super().mouseReleaseEvent(event)
        self.owner._target_dropped(self.line_data)


class EpisodePreviewView(QGraphicsView):
    """Full-stage preview with selectable, draggable character root positions."""

    def __init__(self, owner, parent=None):
        self.owner=owner
        super().__init__(parent)
        self.graphics=QGraphicsScene(self); self.setScene(self.graphics)
        self.setSceneRect(STAGE_RECT)
        self.graphics.setSceneRect(STAGE_RECT)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setBackgroundBrush(QBrush(QColor("#101319")))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumSize(360,240)
        self._pixmap_item=QGraphicsPixmapItem(); self._pixmap_item.setOffset(-640,-400)
        self._pixmap_item.setZValue(-10); self.graphics.addItem(self._pixmap_item)
        self._hit_items: dict[str,QGraphicsRectItem]={}
        self._subtitle_items: list[QGraphicsItem]=[]
        self._target_line=QGraphicsLineItem(); self._target_line.setPen(QPen(QColor("#ffd36a"),2,Qt.PenStyle.DashLine))
        self._target_line.setZValue(1799); self.graphics.addItem(self._target_line)
        self._target_arrow=QGraphicsPolygonItem()
        self._target_arrow.setBrush(QBrush(QColor("#ffd36a"))); self._target_arrow.setPen(QPen(Qt.PenStyle.NoPen))
        self._target_arrow.setZValue(1800); self.graphics.addItem(self._target_arrow)
        self._target_handle: _TargetHandle | None=None
        self._drag=None
        self._camera_mode="full"
        self._camera_rect_current: QRectF | None=None
        self._camera_target_rect: QRectF | None=None
        self._camera_animation=QVariantAnimation(self)
        self._camera_animation.setDuration(320)
        self._camera_animation.valueChanged.connect(self._apply_camera_rect)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def set_camera_mode(self, mode: str) -> None:
        self._camera_mode=mode if mode in {"static","cut","soft"} else ("speaker" if mode=="speaker" else "full")
        self.fit_camera()
        self.owner.mark_preview_dirty()

    def fit_camera(self) -> None:
        rect=self.owner.camera_rect(self._camera_mode)
        if self._camera_mode=="soft" and self._camera_rect_current is not None:
            if self._camera_target_rect and all(abs(a-b)<.5 for a,b in zip(
                    (rect.x(),rect.y(),rect.width(),rect.height()),
                    (self._camera_target_rect.x(),self._camera_target_rect.y(),
                     self._camera_target_rect.width(),self._camera_target_rect.height()))):
                return
            start=self._camera_rect_current
            self._camera_target_rect=QRectF(rect)
            self._camera_animation.stop()
            self._camera_animation.setStartValue(start)
            self._camera_animation.setEndValue(rect)
            self._camera_animation.start()
            return
        self._camera_animation.stop()
        self._camera_target_rect=QRectF(rect)
        self._apply_camera_rect(rect)

    def _apply_camera_rect(self, value) -> None:
        rect=QRectF(value)
        self._camera_rect_current=rect
        if self.viewport().width()>0 and self.viewport().height()>0:
            self.fitInView(rect,Qt.AspectRatioMode.KeepAspectRatio)
            self.centerOn(rect.center())

    def update_frame_image(self, image, project: Project, subtitle: str, selected_id: str="") -> None:
        self._pixmap_item.setPixmap(QPixmap.fromImage(image))
        for item in self._hit_items.values(): self.graphics.removeItem(item)
        self._hit_items.clear()
        order=[item.id for item in project.instances]
        if project.layer_order:
            order=[object_id for object_id in project.layer_order if any(i.id==object_id for i in project.instances)]
            order.extend(i.id for i in project.instances if i.id not in order)
        for instance in project.instances:
            if not instance.visible: continue
            box=QGraphicsRectItem(QRectF(-115,-190,230,380))
            world_x,world_y=instance.x,instance.y
            character=self.owner.main_window.characters.get(instance.character_folder)
            body=character.parts.get("govde") if character else None
            if body:
                frame=self.owner.main_window.current_frame
                interpolation=project.interpolation
                pose=instance.tracks.get("govde")
                if pose:
                    evaluated=pose.evaluate(frame,interpolation)
                    root=instance.tracks.get("__root__")
                    flip=root.evaluate(frame,interpolation).flip_x if root else False
                    world_x+=(evaluated.x-body.x)*(-1.0 if flip else 1.0)
                    world_y+=evaluated.y-body.y
            box.setPos(world_x,world_y); box.setBrush(QBrush(QColor(255,255,255,1)))
            box.setPen(QPen(QColor("#c7b7ff"),1.5,Qt.PenStyle.DashLine)
                       if instance.id==selected_id else QPen(Qt.PenStyle.NoPen))
            box.setZValue(1000+len(order)-order.index(instance.id))
            self.graphics.addItem(box); self._hit_items[instance.id]=box
        for item in self._subtitle_items:
            self.graphics.removeItem(item)
        self._subtitle_items.clear()
        if subtitle:
            text=QGraphicsTextItem(subtitle)
            text.setDefaultTextColor(QColor("#ffffff")); text.setFont(QFont("Segoe UI",20,QFont.Weight.DemiBold))
            text.setTextWidth(1120); text.setPos(-560,325); text.setZValue(2000)
            text.setDefaultTextColor(QColor("#ffffff"))
            back=QGraphicsRectItem(text.boundingRect().adjusted(-14,-8,14,8))
            back.setPos(text.pos()); back.setBrush(QBrush(QColor(0,0,0,190))); back.setPen(QPen(Qt.PenStyle.NoPen))
            back.setZValue(1999)
            self.graphics.addItem(back); self.graphics.addItem(text)
            self._subtitle_items.extend((back,text))
        self._sync_target_gizmo(project)
        self.graphics.setSceneRect(STAGE_RECT)

    def _sync_target_gizmo(self, project: Project) -> None:
        line=self.owner.script_line_at_frame(self.owner.main_window.current_frame)
        instance=next((x for x in project.instances if line and x.id==line.character_id),None)
        if not line or line.action not in {"yuru","paytak_yuru"} or not instance:
            self._target_line.setVisible(False)
            self._target_arrow.setVisible(False)
            if self._target_handle:
                self.graphics.removeItem(self._target_handle); self._target_handle=None
            return
        if self._target_handle and self._target_handle.line_data is not line:
            self.graphics.removeItem(self._target_handle); self._target_handle=None
        if self._target_handle is None:
            self._target_handle=_TargetHandle(self.owner,line); self.graphics.addItem(self._target_handle)
        start=QPointF(*self.owner.line_start_position(line,instance)); end=QPointF(line.target_x,line.target_y)
        self._target_line.setLine(start.x(),start.y(),end.x(),end.y())
        self._target_line.setVisible(True)
        self._set_target_arrow(start,end)
        if not self._target_handle.isUnderMouse(): self._target_handle.setPos(end)

    def _set_target_arrow(self, start: QPointF, end: QPointF) -> None:
        dx=end.x()-start.x(); dy=end.y()-start.y(); length=math.hypot(dx,dy)
        if length<1:
            self._target_arrow.setVisible(False); return
        ux,uy=dx/length,dy/length; px,py=-uy,ux
        base=QPointF(end.x()-ux*13,end.y()-uy*13)
        points=QPolygonF([end,QPointF(base.x()+px*6,base.y()+py*6),
                          QPointF(base.x()-px*6,base.y()-py*6)])
        self._target_arrow.setPolygon(points); self._target_arrow.setVisible(True)

    def update_target_line(self, line: ScriptLine) -> None:
        instance=next((x for x in self.owner.main_window.project.instances if x.id==line.character_id),None)
        if instance:
            start=QPointF(*self.owner.line_start_position(line,instance)); end=QPointF(line.target_x,line.target_y)
            self._target_line.setLine(start.x(),start.y(),end.x(),end.y())
            self._set_target_arrow(start,end)

    def resizeEvent(self,event) -> None:
        super().resizeEvent(event)
        target=self.owner.camera_rect(self._camera_mode)
        self._camera_target_rect=QRectF(target)
        self._camera_animation.stop()
        self._apply_camera_rect(target)

    def mousePressEvent(self,event) -> None:
        if event.button()==Qt.MouseButton.LeftButton:
            world=self.mapToScene(event.position().toPoint())
            project=self.owner.main_window.project
            front_to_back=[object_id for object_id in project.layer_order
                           if object_id in self._hit_items]
            front_to_back.extend(i.id for i in project.instances if i.id in self._hit_items and i.id not in front_to_back)
            instance=next((next(x for x in project.instances if x.id==object_id)
                           for object_id in front_to_back
                           if self._hit_items[object_id].sceneBoundingRect().contains(world)),None)
            if instance and not instance.locked:
                self._drag=(instance.id,world,QPointF(instance.x,instance.y))
                self.owner.begin_preview_move(instance.id)
                self.setCursor(Qt.CursorShape.ClosedHandCursor); event.accept(); return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event) -> None:
        if self._drag:
            object_id,origin,initial=self._drag
            point=self.mapToScene(event.position().toPoint())
            instance=next((item for item in self.owner.main_window.project.instances if item.id==object_id),None)
            if instance:
                instance.x=initial.x()+point.x()-origin.x()
                instance.y=initial.y()+point.y()-origin.y()
                self.owner.refresh_preview()
            event.accept(); return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event) -> None:
        if self._drag and event.button()==Qt.MouseButton.LeftButton:
            self._drag=None; self.setCursor(Qt.CursorShape.ArrowCursor)
            self.owner.finish_preview_move(); event.accept(); return
        super().mouseReleaseEvent(event)


