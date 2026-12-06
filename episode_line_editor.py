"""Scenario line editor controls."""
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


from episode_models import ScriptLine

class _ResetPitchSlider(QSlider):
    doubleClicked = pyqtSignal()

    def mouseDoubleClickEvent(self, event) -> None:
        self.setValue(0); self.doubleClicked.emit(); event.accept()


class _ScriptLineEditor(QWidget):
    changed = pyqtSignal(object)
    speakerChanged = pyqtSignal(str, str, object)
    pitchApply = pyqtSignal()
    recordClicked = pyqtSignal()
    listenClicked = pyqtSignal()
    previewClicked = pyqtSignal()
    uploadClicked = pyqtSignal()
    moveRequested = pyqtSignal(int)

    ACTIONS = (("actions.dur", "dur"), ("actions.yuru", "yuru"),
               ("actions.paytak_yuru", "paytak_yuru"), ("actions.kafa_onayla", "kafa_onayla"),
               ("actions.kafa_reddet", "kafa_reddet"), ("actions.sinir_titreme", "sinir_titreme"),
               ("actions.ifade_degistir", "ifade_degistir"), ("actions.prop_show", "prop_show"),
               ("actions.prop_hide", "prop_hide"))

    def __init__(self, line: ScriptLine, characters: list[SceneInstance], definitions: dict,
                 fps: int, parent=None, scene_objects: list[SceneObject] | None = None,
                 owner=None):
        super().__init__(parent)
        self.line = line; self.definitions = definitions; self.instances = characters; self.fps = max(1, fps)
        self.owner = owner
        self.scene_objects=scene_objects or []
        outer = QVBoxLayout(self); outer.setContentsMargins(5, 5, 5, 5); outer.setSpacing(4)
        first = QHBoxLayout(); first.setSpacing(4)
        self.up = QPushButton(tr("ui.episode_line_editor.3cab9482986c")); self.down = QPushButton(tr("ui.episode_line_editor.38da799ab00d"))
        self.up.setFixedWidth(26); self.down.setFixedWidth(26)
        first.addWidget(self.up); first.addWidget(self.down)
        self.speaker = QComboBox(); self.speaker.setMinimumWidth(105); self.speaker.setMaximumWidth(135)
        self.speaker.addItem(tr("ui.episode_line_editor.a0499dba8760"), "")
        for instance in characters: self.speaker.addItem(instance.name, instance.id)
        index = self.speaker.findData(line.character_id)
        if index >= 0: self.speaker.setCurrentIndex(index)
        self.expression = QComboBox(); self.expression.setMinimumWidth(90); self.expression.setMaximumWidth(120)
        self._fill_expressions()
        expr_index=self.expression.findData(line.expression)
        if expr_index>=0: self.expression.setCurrentIndex(expr_index)
        self.action = QComboBox(); self.action.setMinimumWidth(108); self.action.setMaximumWidth(128)
        for label_key, value in self.ACTIONS: self.action.addItem(tr(label_key), value)
        action_index=self.action.findData(line.action)
        if action_index>=0: self.action.setCurrentIndex(action_index)
        self.params = QWidget(); param_layout=QHBoxLayout(self.params); param_layout.setContentsMargins(0,0,0,0); param_layout.setSpacing(3)
        self.direction=QComboBox(); self.direction.addItem(tr("ui.episode_line_editor.6d1f8fa5e185"), "right"); self.direction.addItem(tr("ui.episode_line_editor.931408b753f8"), "left")
        self.direction.setCurrentIndex(max(0,self.direction.findData(line.direction)))
        self.target_x=QDoubleSpinBox(); self.target_x.setRange(-640,640); self.target_x.setDecimals(0)
        self.target_x.setPrefix(tr("ui.episode_line_editor.42267518d284")); self.target_x.setValue(line.target_x); self.target_x.setFixedWidth(84)
        self.target_y=QDoubleSpinBox(); self.target_y.setRange(-400,400); self.target_y.setDecimals(0)
        self.target_y.setPrefix(tr("ui.episode_line_editor.bbdcb91813b5")); self.target_y.setValue(line.target_y); self.target_y.setFixedWidth(84)
        self.repeat=QSpinBox(); self.repeat.setRange(1,8); self.repeat.setPrefix(tr("ui.episode_line_editor.c4495e7ac421"))
        self.repeat.setValue(line.repeat_count); self.repeat.setFixedWidth(93)
        self.amplitude=QDoubleSpinBox(); self.amplitude.setRange(0,30); self.amplitude.setDecimals(1)
        self.amplitude.setPrefix(tr("ui.episode_line_editor.88ce06228b70")); self.amplitude.setValue(line.amplitude); self.amplitude.setFixedWidth(92)
        self.bounce_height=QDoubleSpinBox(); self.bounce_height.setRange(0,100); self.bounce_height.setDecimals(1)
        self.bounce_height.setPrefix(tr("ui.episode_line_editor.8bd65acb62af")); self.bounce_height.setValue(line.bounce_height); self.bounce_height.setFixedWidth(92)
        self.prop=QComboBox(); self.prop.setMinimumWidth(110); self.prop.addItem(tr("ui.episode_line_editor.5f230e7fe726"),"")
        for obj in self.scene_objects:
            if obj.kind=="prop": self.prop.addItem(obj.name,obj.id)
        prop_index=self.prop.findData(line.prop_id)
        if prop_index>=0:self.prop.setCurrentIndex(prop_index)
        self.duration=QDoubleSpinBox(); self.duration.setRange(.1,3600); self.duration.setDecimals(2)
        self.duration.setSingleStep(.25); self.duration.setSuffix(tr("ui.episode_line_editor.03a9689c5006")); self.duration.setFixedWidth(82)
        self.duration.setValue(max(.1, line.duration_sec or 2.0)); self.duration.setToolTip(tr("ui.episode_line_editor.e165c6d99f3d"))
        self.post_roll=QDoubleSpinBox(); self.post_roll.setRange(0,30); self.post_roll.setDecimals(1)
        self.post_roll.setSingleStep(.1); self.post_roll.setPrefix(tr("ui.episode_line_editor.a078d9c3b70c")); self.post_roll.setSuffix(tr("ui.episode_line_editor.03a9689c5006"))
        self.post_roll.setFixedWidth(90); self.post_roll.setValue(line.post_roll_sec)
        param_layout.addWidget(self.direction); param_layout.addWidget(self.target_x); param_layout.addWidget(self.target_y)
        param_layout.addWidget(self.repeat); param_layout.addWidget(self.amplitude)
        param_layout.addWidget(self.bounce_height); param_layout.addWidget(self.prop)
        self.subtitle=QCheckBox(tr("ui.episode_line_editor.c52f5c35f3bb"))
        self.subtitle.setChecked(line.subtitle_enabled)
        self.dialogue=QLineEdit(line.text); self.dialogue.setPlaceholderText(tr("ui.episode_line_editor.4945bd25e2c1"))
        self.dialogue.setMinimumWidth(90)
        first.addWidget(self.speaker); first.addWidget(self.expression); first.addWidget(self.action)
        first.addWidget(self.params); first.addWidget(self.duration); first.addWidget(self.post_roll)
        first.addWidget(self.subtitle); first.addWidget(self.dialogue,1)
        outer.addLayout(first)

        second=QHBoxLayout(); second.setSpacing(4)
        self.record=QPushButton(tr("ui.episode_line_editor.36bbede99992")); self.record.setMinimumWidth(82)
        self.elapsed=QLabel(tr("ui.episode_line_editor.c4bafbc16dc4")); self.elapsed.setMinimumWidth(58)
        self.vu=QProgressBar(); self.vu.setRange(0,100); self.vu.setValue(0); self.vu.setTextVisible(False)
        self.vu.setFixedWidth(68); self.vu.setFixedHeight(12)
        self.upload=QPushButton(tr("ui.episode_line_editor.86118b42883e")); self.upload.setToolTip(tr("ui.episode_line_editor.63d36a13673a"))
        self.listen=QPushButton(tr("ui.episode_line_editor.66979d04d1de")); self.listen.setEnabled(bool(line.audio_path))
        self.pitch=_ResetPitchSlider(Qt.Orientation.Horizontal); self.pitch.setRange(-12,12)
        self.pitch.setValue(line.pitch_semitones); self.pitch.setFixedWidth(82)
        pitch_value = f"{line.pitch_semitones:+d}" if line.pitch_semitones else "0"
        self.pitch_label=QLabel(tr("audio.pitch_value", value=pitch_value))
        self.timing=QLabel(tr("ui.episode_line_editor.d2d396eeef72"))
        self.preview_button=QPushButton(tr("ui.episode_line_editor.bab73968ba25"))
        second.addWidget(self.record); second.addWidget(self.elapsed); second.addWidget(self.vu)
        second.addWidget(self.upload); second.addWidget(self.listen); second.addWidget(QLabel(tr("ui.episode_line_editor.f6be5e2387d0")))
        second.addWidget(self.pitch); second.addWidget(self.pitch_label); second.addWidget(self.timing)
        second.addStretch(1); second.addWidget(self.preview_button); outer.addLayout(second)
        self.setStyleSheet("_ScriptLineEditor { border:1px solid #363e4a; border-radius:6px; background:#1d222b; }")

        self._update_parameter_visibility()
        self.speaker.currentIndexChanged.connect(self._speaker_changed)
        self.action.currentIndexChanged.connect(self._action_changed)
        self.expression.currentIndexChanged.connect(self._sync)
        self.dialogue.textChanged.connect(self._sync)
        self.subtitle.toggled.connect(self._sync)
        self.direction.currentIndexChanged.connect(self._direction_changed)
        self.target_x.valueChanged.connect(self._sync)
        self.target_y.valueChanged.connect(self._sync)
        self.repeat.valueChanged.connect(self._sync)
        self.amplitude.valueChanged.connect(self._sync)
        self.bounce_height.valueChanged.connect(self._sync)
        self.prop.currentIndexChanged.connect(self._sync)
        self.duration.valueChanged.connect(self._duration_changed)
        self.post_roll.valueChanged.connect(self._sync)
        self.pitch.valueChanged.connect(self._pitch_changed)
        self.pitch.sliderReleased.connect(self._apply_pitch)
        self.pitch.doubleClicked.connect(self._apply_pitch)
        self.record.clicked.connect(self.recordClicked.emit); self.listen.clicked.connect(self.listenClicked.emit)
        self.upload.clicked.connect(self.uploadClicked.emit); self.preview_button.clicked.connect(self.previewClicked.emit)
        self.up.clicked.connect(lambda: self.moveRequested.emit(-1)); self.down.clicked.connect(lambda: self.moveRequested.emit(1))
        self.update_timing(line.start_frame, max(1, math.ceil((line.duration_sec+line.post_roll_sec)*self.fps)),
                           line.duration_sec+line.post_roll_sec,line.duration_sec)
        self.duration.setEnabled(not bool(line.audio_path))

    def _fill_expressions(self) -> None:
        current = self.expression.currentData() if hasattr(self, "expression") else self.line.expression
        self.expression.blockSignals(True); self.expression.clear(); self.expression.addItem(tr("ui.episode_line_editor.26eaa9151160"), "")
        instance_id=str(self.speaker.currentData() or "") if hasattr(self,"speaker") else self.line.character_id
        instance=next((x for x in self.instances if x.id==instance_id),None)
        definition=self.definitions.get(instance.character_folder) if instance else None
        names=[]
        if definition:
            for slot in ("sol_goz","sag_goz","agiz","kafa"):
                part=definition.parts.get(slot)
                if part:
                    for variant in part.variants:
                        if variant.name and variant.name not in names: names.append(variant.name)
        for name in names: self.expression.addItem(name.replace("_"," ").title(), name)
        if definition:
            for name in sorted(definition.expression_sets):
                if name not in names: self.expression.addItem(tr("ui.episode_line_editor.e519b91161d3", name=name), name)
        index=self.expression.findData(current)
        if index>=0: self.expression.setCurrentIndex(index)
        self.expression.blockSignals(False)

    def _speaker_changed(self, *_args) -> None:
        old=self.line.character_id
        self.line.character_id=str(self.speaker.currentData() or "")
        self._fill_expressions()
        self._sync()
        if old != self.line.character_id: self.speakerChanged.emit(old,self.line.character_id,self.line)

    def _action_changed(self, *_args) -> None:
        self._update_parameter_visibility(); self._sync()

    def _update_parameter_visibility(self) -> None:
        action=str(self.action.currentData() or "dur")
        walking=action in {"yuru","paytak_yuru"}
        self.direction.setVisible(walking); self.target_x.setVisible(walking); self.target_y.setVisible(walking)
        self.repeat.setVisible(action in {"kafa_onayla","kafa_reddet"})
        self.amplitude.setVisible(action in {"paytak_yuru","sinir_titreme","kafa_onayla","kafa_reddet"})
        self.bounce_height.setVisible(action == "paytak_yuru")
        self.prop.setVisible(action in {"prop_show","prop_hide"})

    def _sync(self, *_args) -> None:
        self.line.action=str(self.action.currentData() or "dur")
        self.line.text=self.dialogue.text(); self.line.expression=str(self.expression.currentData() or "")
        self.line.subtitle_enabled=self.subtitle.isChecked()
        self.line.direction=str(self.direction.currentData() or "right")
        self.line.target_x=float(self.target_x.value()); self.line.repeat_count=int(self.repeat.value())
        self.line.target_y=float(self.target_y.value())
        self.line.amplitude=float(self.amplitude.value()); self.line.bounce_height=float(self.bounce_height.value())
        self.line.prop_id=str(self.prop.currentData() or "")
        self.line.post_roll_sec=max(0.0,float(self.post_roll.value()))
        self.changed.emit(self.line)

    def _direction_changed(self, *_args) -> None:
        instance = self.owner._speaker_instance(self.line) if self.owner else None
        start_x, _ = self.owner.line_start_position(self.line, instance) if self.owner and instance else (0.0, 0.0)
        delta = abs(float(self.line.target_x) - start_x)
        target = start_x - delta if self.direction.currentData() == "left" else start_x + delta
        self.target_x.blockSignals(True); self.target_x.setValue(target); self.target_x.blockSignals(False)
        self._sync()
        if self.owner:
            self.owner.preview.update_target_line(self.line)

    def _duration_changed(self, value: float) -> None:
        if self.line.audio_path: return
        self.line.duration_sec = max(.1, float(value))
        self.changed.emit(self.line)

    def _pitch_changed(self, value: int) -> None:
        self.line.pitch_semitones=value
        pitch_value = f"{value:+d}" if value else "0"
        self.pitch_label.setText(tr("audio.pitch_value", value=pitch_value))
        self.changed.emit(self.line)

    def _apply_pitch(self) -> None:
        if self.line.audio_path: self.pitchApply.emit()

    def update_timing(self, start_frame: int, frames: int, duration: float,
                      manual_duration: float | None = None) -> None:
        self.timing.setText(tr("ui.episode_line_editor.37c94856f94f", frames=frames, duration=duration))
        self.timing.setToolTip(tr("ui.episode_line_editor.b737a005b37b", start_frame=start_frame))
        self.duration.setEnabled(not bool(self.line.audio_path))
        manual_duration=duration if manual_duration is None else manual_duration
        if not self.line.audio_path and abs(self.duration.value()-max(.1,manual_duration or 2.0))>.01:
            self.duration.blockSignals(True); self.duration.setValue(max(.1,manual_duration or 2.0)); self.duration.blockSignals(False)

    def set_recording(self, active: bool) -> None:
        self.record.setText(tr("audio.stop") if active else tr("audio.record"))
        self.record.setStyleSheet("background:#a52d3b;border-color:#e05261;color:white;font-weight:700" if active else "")
        if not active: self.set_meter(0.0,0)
        for control in (self.speaker,self.expression,self.action,self.dialogue,self.subtitle,
                        self.direction,self.target_x,self.target_y,self.repeat,self.prop,self.post_roll,self.upload,self.listen,self.pitch,
                        self.preview_button,self.up,self.down): control.setEnabled(not active)

    def set_meter(self, elapsed_sec: float, level: int) -> None:
        minutes=int(elapsed_sec//60); seconds=elapsed_sec%60
        self.elapsed.setText(tr("ui.episode_line_editor.3cb5ee1c4428", minutes=minutes, seconds=seconds)); self.vu.setValue(max(0,min(100,int(level))))


