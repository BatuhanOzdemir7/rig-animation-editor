"""Episode scene node graph widgets."""
from __future__ import annotations

from i18n import tr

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


from episode_models import EpisodeScene

class _GraphPort(QGraphicsEllipseItem):
    def __init__(self, graph, scene_id: str, output: bool):
        super().__init__(-7, -7, 14, 14)
        self.graph = graph
        self.scene_id = scene_id
        self.output = output
        color = QColor("#c8b2ff" if output else "#86d8c7")
        self.setBrush(QBrush(color)); self.setPen(QPen(QColor("#151820"), 2))
        self.setZValue(4); self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setToolTip(tr("episode_graph.output_port") if output else tr("episode_graph.input_port"))

    def mousePressEvent(self, event) -> None:
        if self.output and event.button() == Qt.MouseButton.LeftButton:
            self.graph.begin_connection(self.scene_id, event.scenePos())
            event.accept(); return
        event.ignore()

    def mouseMoveEvent(self, event) -> None:
        self.graph.move_connection(event.scenePos()); event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.graph.finish_connection(event.scenePos()); event.accept()


class _SceneNode(QGraphicsRectItem):
    WIDTH = 250
    HEIGHT = 108

    def __init__(self, graph, scene: EpisodeScene, index: int, callback, active: bool):
        super().__init__(QRectF(0, 0, self.WIDTH, self.HEIGHT))
        self.scene_id = scene.id
        self.callback = callback
        self.graph = graph
        self.setPos(25 + index*300, 24)
        self.setBrush(QBrush(QColor("#403451" if active else "#252b35")))
        self.setPen(QPen(QColor("#c4aaff" if active else "#566173"), 2 if active else 1.2))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        background = next((x for x in scene.project.scene_objects if x.kind == "background"), None)
        thumb = QPixmap(background.path) if background and Path(background.path).is_file() else QPixmap()
        if thumb.isNull():
            placeholder = QGraphicsRectItem(9, 14, 66, 76, self)
            placeholder.setBrush(QBrush(QColor("#15191f"))); placeholder.setPen(QPen(QColor("#4d5665")))
            no_bg = QGraphicsTextItem(tr("ui.episode_graph.3dc22fd469eb"), placeholder)
            no_bg.setDefaultTextColor(QColor("#8993a1")); no_bg.setPos(7, 22)
        else:
            thumb_item = QGraphicsPixmapItem(thumb.scaled(66, 76, Qt.AspectRatioMode.KeepAspectRatio,
                                                           Qt.TransformationMode.SmoothTransformation), self)
            thumb_item.setPos(9, 14)
        title = QGraphicsTextItem(scene.name, self)
        title.setDefaultTextColor(QColor("#f1edfa")); title.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        title.setTextWidth(155); title.setPos(84, 12)
        fps = max(1, scene.project.fps)
        summary = QGraphicsTextItem(tr("ui.episode_graph.f6094e70957c", value0=scene.project.frame_count/fps, frame_count=scene.project.frame_count), self)
        summary.setDefaultTextColor(QColor("#c3cad4")); summary.setPos(84, 41)
        count = QGraphicsTextItem(tr("ui.episode_graph.1f1a30e91e79", value0=len(scene.lines)), self)
        count.setDefaultTextColor(QColor("#9da8b7")); count.setPos(84, 66)
        self.input_port = _GraphPort(graph, scene.id, False); self.input_port.setParentItem(self); self.input_port.setPos(0, self.HEIGHT/2)
        self.output_port = _GraphPort(graph, scene.id, True); self.output_port.setParentItem(self); self.output_port.setPos(self.WIDTH, self.HEIGHT/2)

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        QTimer.singleShot(0, lambda scene_id=self.scene_id: self.callback(scene_id))


class EpisodeGraph(QGraphicsView):
    sceneActivated = pyqtSignal(str)
    connectionCreated = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.graph = QGraphicsScene(self); self.setScene(self.graph)
        self.setMinimumHeight(160); self.setMaximumHeight(200)
        self.setBackgroundBrush(QBrush(QColor("#12151b")))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nodes: dict[str, _SceneNode] = {}
        self._pending_connection: tuple[str, QGraphicsLineItem] | None = None

    def redraw(self, scenes: list[EpisodeScene], active_id: str,
               connections: list[tuple[str, str]]) -> None:
        self.graph.clear(); self._nodes.clear(); self._pending_connection = None
        width = max(560, 60+max(1, len(scenes))*300)
        self.graph.setSceneRect(0, 0, width, 165)
        node_x = {scene.id: 25+index*300 for index, scene in enumerate(scenes)}
        for source, target in connections:
            if source not in node_x or target not in node_x: continue
            x1=node_x[source]+_SceneNode.WIDTH+7; x2=node_x[target]-7
            edge=QGraphicsLineItem(x1, 78, x2, 78); edge.setPen(QPen(QColor("#8893a3"), 2))
            edge.setZValue(-2); self.graph.addItem(edge)
            arrow=QGraphicsPolygonItem(QPolygonF([QPointF(x2-7,72),QPointF(x2,78),QPointF(x2-7,84)]))
            arrow.setBrush(QBrush(QColor("#a8b2c0"))); arrow.setPen(QPen(Qt.PenStyle.NoPen)); arrow.setZValue(-1)
            self.graph.addItem(arrow)
        for index, scene in enumerate(scenes):
            node = _SceneNode(self, scene, index, self.sceneActivated.emit, scene.id == active_id)
            self._nodes[scene.id] = node; self.graph.addItem(node)
            if index:
                transition = QGraphicsTextItem(tr("episode_graph.fade") if scene.transition_in == "fade" else tr("episode_graph.cut"))
                transition.setDefaultTextColor(QColor("#929dad")); transition.setPos(node_x[scene.id], 137)
                self.graph.addItem(transition)

    def begin_connection(self, scene_id: str, point: QPointF) -> None:
        line = QGraphicsLineItem(point.x(), point.y(), point.x(), point.y())
        line.setPen(QPen(QColor("#c4aaff"), 2, Qt.PenStyle.DashLine)); line.setZValue(3)
        self.graph.addItem(line); self._pending_connection=(scene_id,line)

    def move_connection(self, point: QPointF) -> None:
        if self._pending_connection:
            line = self._pending_connection[1]
            line.setLine(line.line().x1(), line.line().y1(), point.x(), point.y())

    def finish_connection(self, point: QPointF) -> None:
        if not self._pending_connection: return
        source, line = self._pending_connection; target = ""
        item = self.itemAt(self.mapFromScene(point))
        while item is not None:
            if isinstance(item, _GraphPort) and not item.output:
                target = item.scene_id; break
            item = item.parentItem()
        self.graph.removeItem(line); self._pending_connection = None
        if target and target != source: self.connectionCreated.emit(source, target)


