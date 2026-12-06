"""Episode-level orchestration and multi-scene rendering."""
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
from models import Pose, Project, SceneInstance, SceneObject, slugify_ascii


from episode_models import EpisodeScene, ScriptLine
from episode_graph import EpisodeGraph
from episode_line_editor import _ResetPitchSlider, _ScriptLineEditor
from episode_preview import EpisodePreviewView
from i18n import tr
from undo_commands import EpisodeSnapshotCommand

class EpisodeStudioWidget(QWidget):
    """Episode scene graph and line-based dubbing tools for the active project."""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.scenes: list[EpisodeScene] = [EpisodeScene(tr("episode.scene_name", number=1), copy.deepcopy(main_window.project))]
        self.active_scene_id = self.scenes[0].id
        self._episode_state_cache = None
        self._recording_line: ScriptLine | None = None
        self._recording_before = None
        self._audio_source = None
        self._audio_device = None
        self._audio_chunks: list[bytes] = []
        self._record_started_playback = False
        self._record_started_at = 0.0
        self._vu_level = 0.0
        self._stopping_recording=False
        self._players: dict[str, tuple[QMediaPlayer, QAudioOutput]] = {}
        self._row_preview_player: QMediaPlayer | None = None
        self._row_preview_timer = QTimer(self); self._row_preview_timer.setSingleShot(True)
        self._row_preview_timer.timeout.connect(self._finish_row_preview)
        self._preview_move_before = None
        self._preview_moving_id = ""
        self._pending_bake_line: ScriptLine | None = None
        self._line_editors: dict[int, _ScriptLineEditor] = {}
        self._base_audio: dict[tuple[str, str], tuple[str, int, str, int, float]] = {}
        self._passive_pose_backup: dict[tuple[str,str,int], Pose | None] = {}
        self._passive_sprite_backup: dict[tuple[str,str,int], str | None] = {}
        self.connections: list[tuple[str,str]] = []
        self.structure_dirty = False
        self.episode_path = ""
        self._preview_dirty = True
        self._last_preview_signature: tuple | None = None
        self.preview_timer = QTimer(self); self.preview_timer.setSingleShot(True); self.preview_timer.setInterval(16)
        self.preview_timer.timeout.connect(self._render_preview_if_dirty)
        self._build_ui()
        self._refresh_all()
        self._episode_state_cache = self._capture_episode_state()
        self.record_ui_timer=QTimer(self); self.record_ui_timer.setInterval(80)
        self.record_ui_timer.timeout.connect(self._update_record_ui)
        self.line_bake_timer=QTimer(self); self.line_bake_timer.setSingleShot(True)
        self.line_bake_timer.setInterval(280); self.line_bake_timer.timeout.connect(self._bake_edited_line)

    @property
    def active_scene(self) -> EpisodeScene:
        return next((scene for scene in self.scenes if scene.id == self.active_scene_id), self.scenes[0])

    def _build_ui(self) -> None:
        root = QVBoxLayout(self); root.setContentsMargins(10, 9, 10, 9); root.setSpacing(7)
        bar_host=QWidget(); bar=QHBoxLayout(bar_host); bar.setContentsMargins(2,2,2,2); bar.setSpacing(5)
        self.add_scene_button = QPushButton(tr("episode.new_scene"))
        self.move_left_button = QPushButton(tr("episode.move_left"))
        self.move_right_button = QPushButton(tr("episode.move_right"))
        self.transition = QComboBox(); self.transition.addItem(tr("episode.cut"), "cut"); self.transition.addItem(tr("episode.fade"), "fade")
        self.save_button = QPushButton(tr("episode.save"))
        self.open_button = QPushButton(tr("episode.open"))
        self.export_button = QPushButton(tr("episode.render"))
        self.passive_idle = QCheckBox(tr("episode.passive_idle")); self.passive_idle.setChecked(True)
        self.background_button=QPushButton(tr("episode.background"))
        for widget in (self.add_scene_button, self.move_left_button, self.move_right_button,
                       self.transition, self.background_button, self.save_button, self.open_button,
                       self.export_button, self.passive_idle): bar.addWidget(widget)
        bar.addStretch(1)
        bar_scroll=QScrollArea(); bar_scroll.setWidgetResizable(True)
        bar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        bar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        bar_scroll.setFrameShape(QFrame.Shape.NoFrame); bar_scroll.setFixedHeight(46); bar_scroll.setWidget(bar_host)
        root.addWidget(bar_scroll)
        self.graph = EpisodeGraph(); self.graph.sceneActivated.connect(self.activate_scene)
        self.graph.connectionCreated.connect(self._connection_created)
        root.addWidget(self.graph)
        split = QSplitter(Qt.Orientation.Horizontal)
        script_panel = QWidget(); script_layout = QVBoxLayout(script_panel); script_layout.setContentsMargins(0,0,0,0)
        script_header = QHBoxLayout(); self.script_header_label = QLabel(tr("episode.script_lines")); script_header.addWidget(self.script_header_label); script_header.addStretch(1)
        self.add_line_button = QPushButton(tr("episode.add_line_button")); self.remove_line_button = QPushButton(tr("episode.remove_line_button"))
        for button in (self.add_line_button, self.remove_line_button): script_header.addWidget(button)
        script_layout.addLayout(script_header)
        self.lines_host = QWidget(); self.lines_layout = QVBoxLayout(self.lines_host)
        self.lines_layout.setContentsMargins(0,0,0,0); self.lines_layout.setSpacing(3)
        lines_scroll = QScrollArea(); lines_scroll.setWidgetResizable(True); lines_scroll.setWidget(self.lines_host)
        script_layout.addWidget(lines_scroll, 1)
        split.addWidget(script_panel)
        preview_panel = QWidget(); preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0,0,0,0)
        self.preview_header_label = QLabel(tr("episode.live_preview"))
        preview_layout.addWidget(self.preview_header_label)
        self.preview=EpisodePreviewView(self)
        preview_layout.addWidget(self.preview,1)
        playback = QHBoxLayout(); self.preview_play = QPushButton(tr("episode.preview_toggle"))
        self.camera=QComboBox()
        self.camera.addItem(tr("episode.camera_full"), "full")
        self.camera.addItem(tr("episode.camera_static"), "static")
        self.camera.addItem(tr("episode.camera_cut"), "cut")
        self.camera.addItem(tr("episode.camera_soft"), "soft")
        self.preview_frame = QLabel(tr("episode.frame", frame=0))
        playback.addWidget(self.preview_play); playback.addWidget(self.camera); playback.addWidget(self.preview_frame); playback.addStretch(1)
        preview_layout.addLayout(playback); split.addWidget(preview_panel); split.setSizes([860, 500])
        root.addWidget(split, 1)
        self.add_scene_button.clicked.connect(self.add_scene)
        self.move_left_button.clicked.connect(lambda: self.reorder_scene(-1))
        self.move_right_button.clicked.connect(lambda: self.reorder_scene(1))
        self.transition.currentIndexChanged.connect(self._transition_changed)
        self.save_button.clicked.connect(self.save_episode)
        self.open_button.clicked.connect(self.open_episode)
        self.export_button.clicked.connect(self.export_episode_dialog)
        self.background_button.clicked.connect(self.select_scene_background)
        self.add_line_button.clicked.connect(self.add_line)
        self.remove_line_button.clicked.connect(self.remove_line)
        self.camera.currentIndexChanged.connect(lambda _i: self.preview.set_camera_mode(str(self.camera.currentData() or "full")))
        self.preview_play.clicked.connect(self.main_window.toggle_play)
        self.passive_idle.toggled.connect(self._passive_idle_toggled)

    def _refresh_all(self) -> None:
        self.graph.redraw(self.scenes, self.active_scene_id, self.connections)
        self._rebuild_lines()
        if self.passive_idle.isChecked() and not (self._passive_pose_backup or self._passive_sprite_backup):
            self._bake_auto_idle(0,max(1,self.main_window.project.frame_count-1))
            self.main_window.scene_page.sync_scene()
        idx = self.transition.findData(self.active_scene.transition_in)
        self.transition.blockSignals(True); self.transition.setCurrentIndex(max(0, idx)); self.transition.blockSignals(False)
        self.preview.fit_camera()
        self.refresh_preview()
        self._episode_state_cache = self._capture_episode_state()

    def watch_scene_stacks(self) -> None:
        for scene in self.scenes:
            self.main_window.watch_episode_stack(scene.undo_stack)

    def _capture_episode_state(self, scene: EpisodeScene | None = None) -> dict:
        scene = scene or self.active_scene
        return {"scene_id": scene.id, "name": scene.name,
                "transition_in": scene.transition_in,
                "passive_idle": self.passive_idle.isChecked(),
                "connections": list(self.connections),
                "project": copy.deepcopy(scene.project),
                "lines": copy.deepcopy(scene.lines)}

    def _apply_episode_state(self, state: dict) -> None:
        scene = next((item for item in self.scenes if item.id == state.get("scene_id")), None)
        if scene is None:
            return
        scene.name = str(state.get("name", scene.name))
        scene.transition_in = str(state.get("transition_in", "cut"))
        scene.project = copy.deepcopy(state["project"])
        scene.lines = copy.deepcopy(state["lines"])
        self.connections = [tuple(pair) for pair in state.get("connections", [])
                            if isinstance(pair, (list, tuple)) and len(pair) == 2]
        self.passive_idle.blockSignals(True)
        self.passive_idle.setChecked(bool(state.get("passive_idle", True)))
        self.passive_idle.blockSignals(False)
        self._passive_pose_backup.clear()
        self._passive_sprite_backup.clear()
        self.graph.redraw(self.scenes, self.active_scene_id, self.connections)
        if scene.id == self.active_scene_id:
            self.main_window._applying_undo = True
            try:
                self.main_window.project = scene.project
                self.main_window.current_frame = min(self.main_window.current_frame, scene.project.frame_count - 1)
                self.main_window.scene_page.set_project(scene.project)
                self.main_window.fps_box.blockSignals(True)
                self.main_window.fps_box.setValue(scene.project.fps)
                self.main_window.fps_box.blockSignals(False)
                self.main_window.frame_count_box.blockSignals(True)
                self.main_window.frame_count_box.setValue(scene.project.frame_count)
                self.main_window.frame_count_box.blockSignals(False)
                self.transition.blockSignals(True)
                self.transition.setCurrentIndex(max(0, self.transition.findData(scene.transition_in)))
                self.transition.blockSignals(False)
                self.main_window.set_frame(self.main_window.current_frame)
                self._refresh_all()
            finally:
                self.main_window._applying_undo = False

    def _record_episode_state(self, before: dict, text: str, merge_key: str = "") -> None:
        after = self._capture_episode_state()
        if before != after:
            self.active_scene.undo_stack.push(EpisodeSnapshotCommand(
                text, self._apply_episode_state, before, after, merge_key))
        self._episode_state_cache = after

    def _apply_scene_order(self, scene_ids: list[str]) -> None:
        by_id = {scene.id: scene for scene in self.scenes}
        ordered = [by_id[scene_id] for scene_id in scene_ids if scene_id in by_id]
        ordered.extend(scene for scene in self.scenes if scene.id not in scene_ids)
        self.scenes = ordered
        self.graph.redraw(self.scenes, self.active_scene_id, self.connections)

    def retranslate_ui(self) -> None:
        self.add_scene_button.setText(tr("episode.new_scene"))
        self.move_left_button.setText(tr("episode.move_left"))
        self.move_right_button.setText(tr("episode.move_right"))
        self.transition.setItemText(0, tr("episode.cut"))
        self.transition.setItemText(1, tr("episode.fade"))
        self.save_button.setText(tr("episode.save"))
        self.open_button.setText(tr("episode.open"))
        self.export_button.setText(tr("episode.render"))
        self.passive_idle.setText(tr("episode.passive_idle"))
        self.background_button.setText(tr("episode.background"))
        self.script_header_label.setText(tr("episode.script_lines"))
        self.preview_header_label.setText(tr("episode.live_preview"))
        self.add_line_button.setText(tr("episode.add_line_button"))
        self.remove_line_button.setText(tr("episode.remove_line_button"))
        self.preview_play.setText(tr("episode.preview_toggle"))
        for index, key in enumerate(("episode.camera_full", "episode.camera_static",
                                     "episode.camera_cut", "episode.camera_soft")):
            self.camera.setItemText(index, tr(key))
        self.graph.redraw(self.scenes, self.active_scene_id, self.connections)
        self._rebuild_lines()

    def reset_project(self, project: Project) -> None:
        if self._recording_line is not None:
            self.stop_line_recording()
        self.dispose_players()
        self.scenes = [EpisodeScene(tr("episode.scene_name", number=1), copy.deepcopy(project))]
        self.active_scene_id = self.scenes[0].id
        self.episode_path = ""
        self.structure_dirty = False
        self.watch_scene_stacks()
        if self.main_window.tabs.currentIndex() == 2:
            self.main_window.set_active_episode_stack(self.active_scene.undo_stack)
        self.connections=[]
        self._base_audio.clear()
        self._refresh_all()

    def dispose_players(self, paths: set[str] | None = None) -> None:
        normalized={str(Path(path).resolve()) for path in paths} if paths else None
        for path,(player,output) in list(self._players.items()):
            if normalized is not None and str(Path(path).resolve()) not in normalized: continue
            try: player.stop(); player.setSource(QUrl()); player.deleteLater()
            except RuntimeError: pass
            try: output.deleteLater()
            except RuntimeError: pass
            self._players.pop(path,None)
        player=self._row_preview_player
        if player is not None:
            try: current=player.source().toLocalFile()
            except RuntimeError: current=""
            if normalized is None or (current and str(Path(current).resolve()) in normalized):
                self._row_preview_timer.stop()
                self.main_window.scene_page._external_recording=False
                if self.main_window.play_timer.isActive(): self.main_window.toggle_play()
                try: player.stop(); player.setSource(QUrl())
                except RuntimeError: pass
                output=player.audioOutput()
                player.deleteLater()
                if output is not None: output.deleteLater()
                self._row_preview_player=None

    def remove_generated_audio_if_unused(self, raw_path: str) -> None:
        if not raw_path: return
        path=Path(raw_path)
        resolved=str(path.resolve())
        self.dispose_players({resolved})
        self.main_window.scene_page.dispose_players({resolved})
        if not path.name.startswith(("episode_mix_","line_pitch_","processed_")): return
        referenced=set()
        for scene in self.scenes:
            for instance in scene.project.instances:
                for attribute in ("audio_path","audio_original_path"):
                    value=getattr(instance,attribute,"")
                    if value: referenced.add(str(Path(value).resolve()))
            for line in scene.lines:
                for value in (line.audio_path,line.source_audio_path):
                    if value: referenced.add(str(Path(value).resolve()))
        for instance in self.main_window.project.instances:
            for attribute in ("audio_path","audio_original_path"):
                value=getattr(instance,attribute,"")
                if value: referenced.add(str(Path(value).resolve()))
        for audio_state in self._base_audio.values():
            for value in (audio_state[0],audio_state[2]):
                if value: referenced.add(str(Path(value).resolve()))
        def collect_undo(value) -> None:
            if hasattr(value,"audio_path"):
                for attribute in ("audio_path","audio_original_path","source_audio_path"):
                    audio_path=getattr(value,attribute,"")
                    if audio_path: referenced.add(str(Path(audio_path).resolve()))
            if isinstance(value,dict):
                for nested in value.values(): collect_undo(nested)
            elif isinstance(value,(list,tuple,set)):
                for nested in value: collect_undo(nested)
        stack=self.main_window.undo_stack
        for index in range(stack.count()):
            command=stack.command(index)
            collect_undo(getattr(command,"before",None)); collect_undo(getattr(command,"after",None))
        if resolved in referenced: return
        try: path.unlink(missing_ok=True)
        except OSError: pass

    def refresh_from_project(self) -> None:
        self.active_scene.project = self.main_window.project
        self._rebuild_lines()
        if self.passive_idle.isChecked() and not (self._passive_pose_backup or self._passive_sprite_backup):
            self._bake_auto_idle(0,max(1,self.main_window.project.frame_count-1))
            self.main_window.scene_page.sync_scene()
        self.refresh_preview()

    def project_timing_changed(self) -> None:
        self.active_scene.project=self.main_window.project
        self._rebake_active_scene_lines()

    def select_scene_background(self) -> None:
        filename,_=QFileDialog.getOpenFileName(self,tr("ui.episode_studio.6b57a69d25ec"),str(self.main_window.library.root),
                                               tr("ui.episode_studio.df9c1f90463e"))
        if not filename: return
        pixmap=QPixmap(filename)
        if pixmap.isNull():
            QMessageBox.warning(self,tr("ui.episode_studio.a8a4ea3da0bb"),tr("ui.episode_studio.13d0ad13e993")); return
        before=self.main_window.capture_scene_state()
        project=self.main_window.project
        background=next((obj for obj in project.scene_objects if obj.kind=="background"),None)
        if background is None:
            background=SceneObject(Path(filename).stem,str(Path(filename).resolve()),kind="background",locked=True,fit=True)
            project.scene_objects.append(background)
            project.layer_order.append(background.id)
        else:
            background.name=Path(filename).stem; background.path=str(Path(filename).resolve())
            background.visible=True; background.locked=True; background.fit=True
        scale=min(1280/max(1,pixmap.width()),800/max(1,pixmap.height()))
        pose=background.track.evaluate(self.main_window.current_frame,project.interpolation)
        pose.x=-pixmap.width()*scale/2; pose.y=-pixmap.height()*scale/2
        pose.scale_x=pose.scale_y=scale
        background.track.set_key(self.main_window.current_frame,pose)
        project.layer_order=[x for x in project.layer_order if x!=background.id]+[background.id]
        self.main_window.scene_page.sync_scene()
        self.main_window.push_snapshot(tr("ui.episode_studio.af085b782df0"),self.main_window.apply_scene_state,
                                       before,self.main_window.capture_scene_state())
        self.graph.redraw(self.scenes,self.active_scene_id,self.connections)
        self.refresh_preview()

    def camera_rect(self, mode: str) -> QRectF:
        if mode not in {"speaker","cut","soft"}: return QRectF(STAGE_RECT)
        frame=self.main_window.current_frame; fps=max(1,self.main_window.project.fps)
        line=next((line for line in self.active_scene.lines
                   if line.character_id and line.start_frame<=frame<line.start_frame+
                   max(1,math.ceil(((line.duration_sec or 2.0)+line.post_roll_sec)*fps))),None)
        instance=next((x for x in self.main_window.project.instances if x.id==(line.character_id if line else "")),None)
        if instance is None and self.main_window.project.instances: instance=self.main_window.project.instances[0]
        if instance is None: return QRectF(STAGE_RECT)
        x,y=instance.x,instance.y
        character=self.main_window.characters.get(instance.character_folder)
        body=character.parts.get("govde") if character else None
        if body:
            track=instance.tracks.get("govde")
            if track:
                pose=track.evaluate(frame,self.main_window.project.interpolation)
                x+=pose.x-body.x; y+=pose.y-body.y
        return QRectF(x-255,y-300,510,600)

    def begin_preview_move(self,instance_id: str) -> None:
        self._preview_move_before=self.main_window.capture_scene_state()
        self._preview_moving_id=instance_id
        self.main_window.statusBar().showMessage(tr("ui.episode_studio.110a9adbcf9e"),0)

    def finish_preview_move(self) -> None:
        before=self._preview_move_before; self._preview_move_before=None
        self._preview_moving_id=""
        self.main_window.scene_page.sync_scene(); self.refresh_preview()
        if before is not None:
            self.main_window.push_snapshot(tr("ui.episode_studio.2beda5b31ab2"),self.main_window.apply_scene_state,
                                           before,self.main_window.capture_scene_state())
        self.main_window.statusBar().clearMessage()

    def _rebuild_lines(self) -> None:
        while self.lines_layout.count():
            item = self.lines_layout.takeAt(0)
            widget = item.widget()
            if widget: widget.deleteLater()
        scene = self.active_scene
        self._line_editors.clear()
        for line in scene.lines:
            editor = _ScriptLineEditor(line, self.main_window.project.instances,
                                       self.main_window.characters, self.main_window.project.fps,
                                       self.lines_host, self.main_window.project.scene_objects, self)
            self._line_editors[id(line)] = editor
            editor.changed.connect(self._line_changed)
            editor.speakerChanged.connect(self._speaker_changed)
            editor.pitchApply.connect(lambda current=line: self.apply_line_pitch(current))
            editor.recordClicked.connect(lambda current=line: self.start_line_recording(current))
            editor.listenClicked.connect(lambda current=line: self.listen_line(current))
            editor.uploadClicked.connect(lambda current=line: self.load_line_audio(current))
            editor.previewClicked.connect(lambda current=line: self.preview_line(current))
            editor.moveRequested.connect(lambda delta,current=line: self.move_line_for(current,delta))
            self.lines_layout.addWidget(editor)
        active_audio_paths={str(Path(line.audio_path).resolve()) for line in scene.lines if line.audio_path}
        stale_paths={path for path in self._players if str(Path(path).resolve()) not in active_audio_paths}
        if stale_paths: self.dispose_players(stale_paths)
        self.lines_layout.addStretch(1)
        self._set_record_controls(self._recording_line)

    def _speaker_changed(self, old_id: str, new_id: str, line: ScriptLine) -> None:
        old_instance=next((item for item in self.main_window.project.instances if item.id==old_id),None)
        self._restore_line_bake(line,old_instance)
        new_instance=next((item for item in self.main_window.project.instances if item.id==new_id),None)
        if new_instance and not old_id:
            line.target_x=new_instance.x+120.0
            line.target_y=new_instance.y
            editor=self._line_editors.get(id(line))
            if editor:
                editor.target_x.blockSignals(True); editor.target_x.setValue(line.target_x); editor.target_x.blockSignals(False)
                editor.target_y.blockSignals(True); editor.target_y.setValue(line.target_y); editor.target_y.blockSignals(False)
        self._rebake_active_scene_lines((old_id,new_id))

    def _set_record_controls(self, active_line: ScriptLine | None) -> None:
        for line in self.active_scene.lines:
            editor = self._line_editors.get(id(line))
            if not editor: continue
            active = line is active_line
            editor.set_recording(active)
            editor.record.setEnabled(active_line is None or active)

    def _update_record_ui(self) -> None:
        if self._recording_line is None: return
        elapsed=max(0.0,time.monotonic()-self._record_started_at)
        line_editor=self._line_editors.get(id(self._recording_line))
        if line_editor: line_editor.set_meter(elapsed,self._vu_level*500)
        self._vu_level*=.72

    def _line_changed(self,line: ScriptLine) -> None:
        before = self._episode_state_cache or self._capture_episode_state()
        self._reflow_lines()
        self._record_episode_state(before, tr("episode.edit_line"), "episode-line-edit")
        self.refresh_preview()
        if line.character_id or line.action in {"prop_show","prop_hide"}:
            self._pending_bake_line=line
            self.line_bake_timer.start()

    def _bake_edited_line(self) -> None:
        line=self._pending_bake_line; self._pending_bake_line=None
        if not line: return
        try:
            self._rebake_active_scene_lines()
            self._episode_state_cache = self._capture_episode_state()
            stack = self.active_scene.undo_stack
            if stack.count() and isinstance(stack.command(stack.count() - 1), EpisodeSnapshotCommand):
                command = stack.command(stack.count() - 1)
                if command.merge_key == "episode-line-edit":
                    command.after = copy.deepcopy(self._episode_state_cache)
        except (OSError,RuntimeError,ValueError,ImportError) as exc:
            self.main_window.statusBar().showMessage(tr("ui.episode_studio.d85c3d6b21ee", exc=exc),5000)

    def _rebake_active_scene_lines(self, extra_speakers=()) -> None:
        lines=list(self.active_scene.lines)
        speakers={line.character_id for line in lines if line.character_id}
        speakers.update(value for value in extra_speakers if value)
        self._clear_auto_idle()
        for line in lines:
            self._restore_line_bake(line,self._speaker_instance(line))
        self._reflow_lines()
        for line in lines:
            instance=self._speaker_instance(line)
            if instance: self._apply_line_bake(line,instance)
            elif line.action in {"prop_show","prop_hide"}: self._apply_prop_line_bake(line)
        for character_id in speakers: self._rebuild_speaker_audio(character_id)
        if self.passive_idle.isChecked():
            self._bake_auto_idle(0,max(1,self.main_window.project.frame_count-1))
        self.main_window.scene_page.sync_scene()
        self.graph.redraw(self.scenes,self.active_scene_id,self.connections)
        self.refresh_preview()

    def _transition_changed(self, _index: int) -> None:
        before = self._episode_state_cache or self._capture_episode_state()
        self.active_scene.transition_in = str(self.transition.currentData() or "cut")
        self._record_episode_state(before, tr("episode.transition_change"))
        self.graph.redraw(self.scenes, self.active_scene_id,self.connections)

    def _connection_created(self, source: str, target: str) -> None:
        if (source,target) not in self.connections:
            before = self._episode_state_cache or self._capture_episode_state()
            self.connections.append((source,target))
            self._record_episode_state(before, tr("episode.connect_scenes"))
            self.graph.redraw(self.scenes,self.active_scene_id,self.connections)

    def _current_index(self) -> int:
        return next((i for i, scene in enumerate(self.scenes) if scene.id == self.active_scene_id), 0)

    def add_scene(self) -> None:
        self.active_scene.project = self.main_window.project
        project = Project(fps=self.main_window.project.fps,
                          frame_count=self.main_window.project.frame_count,
                          loop=self.main_window.project.loop,
                          interpolation=self.main_window.project.interpolation,
                          onion_skin=self.main_window.project.onion_skin)
        scene = EpisodeScene(tr("episode.scene_name", number=len(self.scenes)+1), project)
        if self.scenes: self.connections.append((self.scenes[-1].id,scene.id))
        self.scenes.append(scene)
        self.structure_dirty = True
        self.main_window.watch_episode_stack(scene.undo_stack)
        self.activate_scene(scene.id)
        self.main_window._refresh_dirty_status()

    def activate_scene(self, scene_id: str) -> None:
        if self._recording_line is not None:
            QMessageBox.information(self, tr("ui.episode_studio.d99175e58546"), tr("ui.episode_studio.f1af00d6cbc0"))
            return
        target = next((scene for scene in self.scenes if scene.id == scene_id), None)
        if not target or scene_id == self.active_scene_id: return
        self._clear_auto_idle()
        self.active_scene.project = self.main_window.project
        if self.main_window.play_timer.isActive(): self.main_window.toggle_play()
        self.main_window.project = target.project
        self.main_window.current_frame = 0
        self.main_window.set_active_episode_stack(target.undo_stack)
        self.main_window.fps_box.blockSignals(True); self.main_window.fps_box.setValue(target.project.fps); self.main_window.fps_box.blockSignals(False)
        self.main_window.frame_count_box.blockSignals(True); self.main_window.frame_count_box.setValue(target.project.frame_count); self.main_window.frame_count_box.blockSignals(False)
        self.main_window.loop_check.blockSignals(True); self.main_window.loop_check.setChecked(target.project.loop); self.main_window.loop_check.blockSignals(False)
        self.main_window.onion_check.blockSignals(True); self.main_window.onion_check.setChecked(target.project.onion_skin); self.main_window.onion_check.blockSignals(False)
        interpolation_index = self.main_window.interpolation_box.findData(target.project.interpolation)
        self.main_window.interpolation_box.blockSignals(True)
        self.main_window.interpolation_box.setCurrentIndex(max(0, interpolation_index))
        self.main_window.interpolation_box.blockSignals(False)
        self.main_window.scene_page.selected = None
        self.main_window.scene_page.set_project(target.project)
        self.active_scene_id = scene_id
        self.main_window.set_frame(0)
        self._refresh_all()

    def reorder_scene(self, delta: int) -> None:
        index = self._current_index(); target = index+delta
        if not 0 <= target < len(self.scenes): return
        before = [scene.id for scene in self.scenes]
        self.scenes[index], self.scenes[target] = self.scenes[target], self.scenes[index]
        after = [scene.id for scene in self.scenes]
        self.active_scene.undo_stack.push(EpisodeSnapshotCommand(
            tr("episode.reorder_scene"), self._apply_scene_order, before, after))
        self.graph.redraw(self.scenes, self.active_scene_id,self.connections)

    def add_line(self) -> None:
        before = self._capture_episode_state()
        self.active_scene.lines.append(ScriptLine())
        self._reflow_lines()
        self._record_episode_state(before, tr("episode.add_line"))
        self._rebuild_lines()
        self.graph.redraw(self.scenes,self.active_scene_id,self.connections)

    def _selected_line_index(self) -> int:
        focus = self.focusWidget()
        for index in range(self.lines_layout.count()):
            widget = self.lines_layout.itemAt(index).widget()
            if widget and (widget is focus or widget.isAncestorOf(focus)):
                return index
        return max(0, len(self.active_scene.lines)-1)

    def remove_line(self) -> None:
        if not self.active_scene.lines: return
        before = self._capture_episode_state()
        index = min(self._selected_line_index(), len(self.active_scene.lines)-1)
        removed=self.active_scene.lines[index]
        owner=next((item for item in self.main_window.project.instances if item.id==removed.character_id),None)
        self._restore_line_bake(removed,owner)
        self.active_scene.lines.pop(index)
        affected = removed.character_id
        self._rebake_active_scene_lines((affected,))
        self._record_episode_state(before, tr("episode.remove_line"))
        self._rebuild_lines()

    def move_line(self, delta: int) -> None:
        index = self._selected_line_index(); target = index+delta
        if not (0 <= index < len(self.active_scene.lines) and 0 <= target < len(self.active_scene.lines)): return
        self.move_line_for(self.active_scene.lines[index],delta)

    def move_line_for(self,line: ScriptLine,delta: int) -> None:
        lines=self.active_scene.lines
        try: index=lines.index(line)
        except ValueError: return
        target=index+delta
        if not 0<=target<len(lines): return
        before = self._capture_episode_state()
        lines[index],lines[target]=lines[target],lines[index]
        self._rebake_active_scene_lines()
        self._record_episode_state(before, tr("episode.reorder_line"))
        self._rebuild_lines()

    def _reflow_lines(self) -> None:
        cursor = 0
        fps = max(1, self.main_window.project.fps)
        for line in self.active_scene.lines:
            line.start_frame = cursor
            if line.audio_path and Path(line.audio_path).is_file():
                try:
                    from audio_editor import audio_duration_ms
                    line.duration_sec = audio_duration_ms(line.audio_path)/1000.0
                except (OSError, RuntimeError, ValueError, ImportError):
                    pass
            line.duration_sec = max(.1, float(line.duration_sec or 2.0))
            duration = max(1, math.ceil((line.duration_sec+line.post_roll_sec)*fps))
            cursor += duration
            editor = self._line_editors.get(id(line))
            if editor: editor.update_timing(line.start_frame,duration,
                line.duration_sec+line.post_roll_sec,line.duration_sec)
        self.main_window.ensure_scene_frame_count(max(2,cursor))

    def load_line_audio(self,line: ScriptLine) -> None:
        filename,_=QFileDialog.getOpenFileName(self,tr("ui.episode_studio.2891f3582338"),str(self.main_window.library.root),
                                               tr("ui.episode_studio.ba3cfe06268e"))
        if not filename: return
        try:
            old_path=line.audio_path
            from audio_editor import audio_duration_ms
            duration=audio_duration_ms(filename)/1000.0
            source=Path(filename).resolve()
            line.source_audio_path=str(source)
            line.duration_sec=duration
            if line.pitch_semitones:
                output=(Path(self.main_window.project.path).parent if self.main_window.project.path
                        else self.main_window.library.root)/"audio_assets"/f"line_pitch_{self.active_scene.id}_{time.time_ns()}.wav"
                process_audio_file(source,output,pitch_semitones=line.pitch_semitones)
                line.audio_path=str(output.resolve())
            else: line.audio_path=str(source)
            self._rebake_active_scene_lines()
            self.remove_generated_audio_if_unused(old_path)
            self._rebuild_lines(); self._refresh_all()
            self.main_window.statusBar().showMessage(tr("ui.episode_studio.908b3172a9ae", duration=duration),4000)
        except (OSError,RuntimeError,ValueError,ImportError) as exc:
            QMessageBox.warning(self,tr("ui.episode_studio.f192f0dfa1db"),str(exc))

    def apply_line_pitch(self, line: ScriptLine) -> None:
        source = line.source_audio_path
        if not source or not Path(source).is_file(): return
        old_path=line.audio_path
        if line.pitch_semitones == 0:
            line.audio_path = source
        else:
            root = Path(self.main_window.project.path).parent if self.main_window.project.path else self.main_window.library.root
            output = root/"audio_assets"/f"line_pitch_{self.active_scene.id}_{time.time_ns()}.wav"
            try:
                process_audio_file(source, output, pitch_semitones=line.pitch_semitones)
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                QMessageBox.critical(self, tr("ui.episode_studio.74dfbf9bb70a"), str(exc)); return
            line.audio_path = str(output.resolve())
        self._reflow_lines()
        if line.character_id: self._rebuild_speaker_audio(line.character_id)
        self.main_window.scene_page.sync_scene()
        self.remove_generated_audio_if_unused(old_path)

    def _speaker_instance(self, line: ScriptLine) -> SceneInstance | None:
        return next((item for item in self.main_window.project.instances if item.id == line.character_id), None)

    def start_line_recording(self, line: ScriptLine) -> None:
        if self._recording_line is line:
            self.stop_line_recording(); return
        if self._recording_line is not None:
            QMessageBox.information(self, tr("ui.episode_studio.3b82fb3e42e4"), tr("ui.episode_studio.5f93742aeeb2")); return
        if self._row_preview_timer.isActive(): self._finish_row_preview()
        instance = self._speaker_instance(line)
        if not instance:
            QMessageBox.information(self, tr("ui.episode_studio.96dbe00ab39a"), tr("ui.episode_studio.450a9dc9a0d7")); return
        try:
            device=QMediaDevices.defaultAudioInput()
            if device.isNull():
                QMessageBox.warning(self,tr("ui.episode_studio.dd332c2d8435"),tr("ui.episode_studio.f2b3ad4dc11d")); return
            audio_format=QAudioFormat(); audio_format.setSampleRate(44100); audio_format.setChannelCount(1)
            audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(audio_format):
                QMessageBox.warning(self,tr("ui.episode_studio.30d4d266377e"),
                    tr("ui.episode_studio.8070310f05a0")); return
        except Exception as exc:
            QMessageBox.warning(self,tr("ui.episode_studio.4f587bc2b084"),tr("ui.episode_studio.3642541128de", exc=exc)); return
        self._reflow_lines()
        base_frame_count=self.main_window.project.frame_count
        self.main_window.ensure_scene_frame_count(line.start_frame+1)
        self.main_window.set_frame(min(line.start_frame, self.main_window.project.frame_count-1))
        captured=self.main_window.capture_scene_state()
        self._recording_before=(*captured[:4],base_frame_count)
        self.main_window.ensure_scene_frame_count(line.start_frame+max(1,self.main_window.project.fps*3))
        self._recording_line = line; self._audio_chunks.clear()
        try:
            self._audio_source = QAudioSource(device, audio_format, self)
            self._audio_device = self._audio_source.start()
            if self._audio_device is None or self._audio_source.error()!=QAudio.Error.NoError:
                raise RuntimeError(tr("ui.episode_studio.9fe141e9432e"))
            error_signal=getattr(self._audio_source,"errorChanged",None)
            if error_signal is not None: error_signal.connect(self._recording_error_changed)
        except Exception as exc:
            if self._audio_source is not None:
                try: self._audio_source.stop()
                except Exception: pass
                try: self._audio_source.deleteLater()
                except Exception: pass
            self._audio_source=None; self._audio_device=None
            self._recording_line = None; self._recording_before = None
            QMessageBox.warning(self,tr("ui.episode_studio.4f587bc2b084"),
                tr("ui.episode_studio.7dbc1f132a63", exc=exc)); return
        try:
            self._audio_device.readyRead.connect(self._read_recording)
            self._set_record_controls(line)
            self.main_window.scene_page._external_recording=True
            self.main_window.scene_page.record_btn.setEnabled(False)
            self._record_started_at=time.monotonic(); self._vu_level=0.0; self.record_ui_timer.start()
            self._record_started_playback=not self.main_window.play_timer.isActive()
            if self._record_started_playback: self.main_window.toggle_play()
            self.main_window.statusBar().showMessage(tr("ui.episode_studio.ca63451fd5cf", start_frame=line.start_frame),0)
        except Exception as exc:
            self.record_ui_timer.stop()
            self.main_window.scene_page._external_recording=False
            self.main_window.scene_page.record_btn.setEnabled(True)
            if self._record_started_playback and self.main_window.play_timer.isActive():
                try: self.main_window.toggle_play()
                except Exception: pass
            try: self._audio_source.stop()
            except Exception: pass
            try: self._audio_source.deleteLater()
            except Exception: pass
            self._audio_source=None; self._audio_device=None; self._recording_line=None
            self._recording_before=None; self._record_started_playback=False
            self._set_record_controls(None)
            QMessageBox.warning(self,tr("ui.episode_studio.e1a99fb9b91a"),tr("ui.episode_studio.97ef7cecfb4b", exc=exc))

    def _read_recording(self) -> None:
        if self._audio_device is None: return
        try:
            data=bytes(self._audio_device.readAll())
            if data:
                self._audio_chunks.append(data)
                usable=data[:len(data)-(len(data)%2)]
                if usable:
                    samples=np.frombuffer(usable,dtype="<i2").astype(np.float32)/32768.0
                    self._vu_level=float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0.0
        except Exception as exc:
            self.main_window.statusBar().showMessage(tr("ui.episode_studio.9d9a1cf827a4", exc=exc),5000)

    def _recording_error_changed(self,error) -> None:
        if error==QAudio.Error.NoError or self._recording_line is None or self._stopping_recording: return
        QMessageBox.warning(self,tr("ui.episode_studio.222340a33efb"),
            tr("ui.episode_studio.c30cfe3726d5"))
        self.stop_line_recording()

    def stop_line_recording(self) -> None:
        if self._recording_line is None: return
        self._stopping_recording=True
        try: self._read_recording()
        except Exception: pass
        source = self._audio_source
        if source:
            try: source.stop()
            except Exception as exc: self.main_window.statusBar().showMessage(tr("ui.episode_studio.e3b6572e5e28", exc=exc),4000)
        self.record_ui_timer.stop()
        if self._record_started_playback and self.main_window.play_timer.isActive(): self.main_window.toggle_play()
        self.main_window.scene_page._external_recording = False
        self.main_window.scene_page.record_btn.setEnabled(True)
        line = self._recording_line
        old_audio_path=line.audio_path
        self._recording_line = None; self._audio_source = None; self._audio_device = None
        self._stopping_recording=False
        self._record_started_playback = False
        self._set_record_controls(None)
        raw = b"".join(self._audio_chunks); raw = raw[:len(raw)-(len(raw)%2)]
        if source:
            try: source.deleteLater()
            except Exception: pass
        if not raw:
            if self._recording_before is not None:
                base_count = self._recording_before[4]
                self.main_window.project.frame_count = base_count
                self.main_window.frame_count_box.blockSignals(True)
                self.main_window.frame_count_box.setValue(base_count)
                self.main_window.frame_count_box.blockSignals(False)
                self.main_window.set_frame(min(self.main_window.current_frame, base_count-1))
            self._recording_before = None
            QMessageBox.information(self, tr("ui.episode_studio.e3ce6e4947e4"), tr("ui.episode_studio.c32ca1a26d09")); return
        root = Path(self.main_window.project.path).parent if self.main_window.project.path else self.main_window.library.root
        audio_dir = root/"audio_assets"
        original = audio_dir/f"line_{self.active_scene.id}_{time.time_ns()}.wav"
        try:
            audio_dir.mkdir(parents=True, exist_ok=True)
            with wave.open(str(original), "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(44100); wav.writeframes(raw)
            active_path = original
            if line.pitch_semitones:
                active_path = audio_dir/f"line_pitch_{self.active_scene.id}_{time.time_ns()}.wav"
                process_audio_file(original, active_path, pitch_semitones=line.pitch_semitones)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            if self._recording_before is not None:
                base_count = self._recording_before[4]
                self.main_window.project.frame_count = base_count
                self.main_window.frame_count_box.blockSignals(True)
                self.main_window.frame_count_box.setValue(base_count)
                self.main_window.frame_count_box.blockSignals(False)
                self.main_window.set_frame(min(self.main_window.current_frame, base_count-1))
            self._recording_before = None
            QMessageBox.critical(self, tr("ui.episode_studio.a7f3b7880f93"), str(exc)); return
        line.source_audio_path = str(original.resolve())
        line.duration_sec = len(raw)/(44100.0*2.0)
        line.audio_path = str(active_path.resolve())
        if self._recording_before is not None:
            base_count = self._recording_before[4]
            self.main_window.project.frame_count = base_count
            self.main_window.frame_count_box.blockSignals(True)
            self.main_window.frame_count_box.setValue(base_count)
            self.main_window.frame_count_box.blockSignals(False)
        try:
            self._rebake_active_scene_lines()
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            self.main_window.statusBar().showMessage(tr("ui.episode_studio.86040cbd65bf", exc=exc), 6000)
        self.remove_generated_audio_if_unused(old_audio_path)
        self.main_window.ensure_scene_frame_count(line.start_frame+max(1, math.ceil(
            (line.duration_sec+line.post_roll_sec)*self.main_window.project.fps)))
        self.main_window.set_frame(min(self.main_window.current_frame, self.main_window.project.frame_count-1))
        self.main_window.scene_page.sync_scene()
        self.main_window.push_snapshot(tr("ui.episode_studio.77a4d0593fdf"), self.main_window.apply_scene_state,
                                       self._recording_before, self.main_window.capture_scene_state())
        self._recording_before = None
        self._rebuild_lines(); self.graph.redraw(self.scenes,self.active_scene_id,self.connections); self.refresh_preview()
        self.main_window.statusBar().showMessage(tr("ui.episode_studio.048b38c71071", duration_sec=line.duration_sec), 4000)

    def _restore_line_bake(self,line: ScriptLine,instance: SceneInstance | None) -> None:
        for slot,frames in (line.generated_pose_keys.items() if instance else ()):
            track=instance.tracks.get(slot)
            if track is None: continue
            backup=line.pose_key_backup.get(slot,{})
            for frame in frames:
                track.keys.pop(int(frame),None)
                saved=backup.get(str(frame))
                if saved is not None: track.keys[int(frame)]=Pose.from_dict(saved)
        for slot,frames in (line.generated_sprite_keys.items() if instance else ()):
            track=instance.tracks.get(slot)
            if track is None: continue
            backup=line.sprite_key_backup.get(slot,{})
            for frame in frames:
                track.sprite_keys.pop(int(frame),None)
                if str(frame) in backup: track.sprite_keys[int(frame)]=str(backup[str(frame)])
        objects={obj.id:obj for obj in self.main_window.project.scene_objects}
        for object_id,frames in line.generated_visibility_keys.items():
            obj=objects.get(object_id)
            if not obj: continue
            backup=line.visibility_key_backup.get(object_id,{})
            for frame in frames:
                obj.visibility_keys.pop(int(frame),None)
                if str(frame) in backup: obj.visibility_keys[int(frame)]=bool(backup[str(frame)])
        line.generated_pose_keys.clear(); line.generated_sprite_keys.clear()
        line.pose_key_backup.clear(); line.sprite_key_backup.clear()
        line.generated_visibility_keys.clear(); line.visibility_key_backup.clear()

    def _apply_line_bake(self,line: ScriptLine,instance: SceneInstance) -> None:
        character=self.main_window.characters.get(instance.character_folder)
        if not character: return
        self._restore_line_bake(line,instance)
        start=max(0,line.start_frame)
        end=start+max(1,math.ceil((line.duration_sec+line.post_roll_sec)*max(1,self.main_window.project.fps)))-1
        frame_end=end+1
        before_pose={}; before_sprite={}
        for slot in list(character.parts)+["__root__"]:
            track=instance.tracks.get(slot)
            if not track: continue
            before_pose[slot]={str(frame):pose.to_dict() for frame,pose in track.keys.items()
                               if start<=frame<=frame_end}
            before_sprite[slot]={str(frame):name for frame,name in track.sprite_keys.items()
                                 if start<=frame<=frame_end}
        prop=self._line_prop(line)
        before_visibility=({str(frame):bool(value) for frame,value in prop.visibility_keys.items()
                            if start<=frame<=frame_end} if prop else {})
        self._bake_line_action(line,instance)
        for slot in list(character.parts)+["__root__"]:
            track=instance.tracks.get(slot)
            if not track: continue
            old_pose=before_pose.get(slot,{})
            new_pose={str(frame):pose.to_dict() for frame,pose in track.keys.items()
                      if start<=frame<=frame_end}
            changed_pose=sorted({int(frame) for frame in set(old_pose)|set(new_pose)
                                 if old_pose.get(frame)!=new_pose.get(frame)})
            if changed_pose:
                line.generated_pose_keys[slot]=changed_pose
                line.pose_key_backup[slot]={frame:old_pose[str(frame)] for frame in changed_pose if str(frame) in old_pose}
            old_sprite=before_sprite.get(slot,{})
            new_sprite={str(frame):name for frame,name in track.sprite_keys.items()
                        if start<=frame<=frame_end}
            changed_sprite=sorted({int(frame) for frame in set(old_sprite)|set(new_sprite)
                                   if old_sprite.get(frame)!=new_sprite.get(frame)})
            if changed_sprite:
                line.generated_sprite_keys[slot]=changed_sprite
                line.sprite_key_backup[slot]={frame:old_sprite[str(frame)] for frame in changed_sprite if str(frame) in old_sprite}
        if prop:
            old=before_visibility
            new={str(frame):bool(value) for frame,value in prop.visibility_keys.items()
                 if start<=frame<=frame_end}
            changed=sorted({int(frame) for frame in set(old)|set(new) if old.get(frame)!=new.get(frame)})
            if changed:
                line.generated_visibility_keys[prop.id]=changed
                line.visibility_key_backup[prop.id]={frame:old[str(frame)] for frame in changed if str(frame) in old}

    def _line_prop(self,line: ScriptLine) -> SceneObject | None:
        return next((obj for obj in self.main_window.project.scene_objects if obj.id==line.prop_id),None)

    def _apply_prop_line_bake(self,line: ScriptLine) -> None:
        objects={obj.id:obj for obj in self.main_window.project.scene_objects}
        for object_id,frames in line.generated_visibility_keys.items():
            obj=objects.get(object_id)
            if not obj: continue
            backup=line.visibility_key_backup.get(object_id,{})
            for frame in frames:
                obj.visibility_keys.pop(int(frame),None)
                if str(frame) in backup: obj.visibility_keys[int(frame)]=bool(backup[str(frame)])
        line.generated_visibility_keys.clear(); line.visibility_key_backup.clear()
        prop=self._line_prop(line)
        if not prop or line.action not in {"prop_show","prop_hide"}: return
        start=max(0,line.start_frame)
        end=start+max(1,math.ceil((line.duration_sec+line.post_roll_sec)*max(1,self.main_window.project.fps)))
        before={str(frame):bool(value) for frame,value in prop.visibility_keys.items()
                if start<=frame<=end}
        restore=prop.is_visible(end)
        prop.visibility_keys[start]=line.action=="prop_show"
        prop.visibility_keys[end]=restore
        changed=sorted({int(frame) for frame in set(before)|{str(start),str(end)}
                        if before.get(frame)!=prop.visibility_keys.get(int(frame))})
        if changed:
            line.generated_visibility_keys[prop.id]=changed
            line.visibility_key_backup[prop.id]={frame:before[str(frame)] for frame in changed if str(frame) in before}

    def _bake_line_action(self, line: ScriptLine, instance: SceneInstance) -> None:
        character = self.main_window.characters.get(instance.character_folder)
        if not character: return
        fps = max(1, self.main_window.project.fps)
        start = line.start_frame
        end = start+max(1, math.ceil((line.duration_sec+line.post_roll_sec)*fps))-1
        modes = {"yuru": "walk", "paytak_yuru": "waddle", "kafa_onayla": "nod_yes",
                 "kafa_reddet": "nod_no",
                 "sinir_titreme": "angry", "dur": "idle"}
        mode = modes.get(line.action)
        if mode:
            period=max(8,fps*2)
            step_width=48.0
            step_height=0.0
            in_place=True
            if line.action in {"yuru","paytak_yuru"}:
                # Continue from the last movement target for this character so
                # adjacent script lines do not jump back to the original root.
                start_x,start_y=self.line_start_position(line,instance)
                destination=float(line.target_x)
                if line.direction=="left" and destination>=start_x:
                    destination=start_x-max(1.0,abs(destination-start_x))
                elif line.direction!="left" and destination<=start_x:
                    destination=start_x+max(1.0,abs(destination-start_x))
                cycles=max(.1,(end-start)/period)
                facing_left=destination<start_x
                local_sign=-1.0 if facing_left else 1.0
                step_width=((destination-start_x)*local_sign)/cycles
                step_height=(float(line.target_y)-start_y)/cycles
                in_place=False
                body_track=instance.track("__root__")
                facing=body_track.evaluate(start,self.main_window.project.interpolation)
                facing.flip_x=facing_left
                body_track.set_key(start,facing)
                body=character.parts.get("govde")
                if body:
                    body_pose=instance.track("govde").evaluate(start,self.main_window.project.interpolation)
                    body_pose.x=body.x+(start_x-instance.x)*local_sign
                    body_pose.y=body.y+(start_y-instance.y)
                    instance.track("govde").set_key(start,body_pose)
            bake_transform_cycle(instance, character, start, max(start+1, end),
                                 self.main_window.project.interpolation, mode,
                                 period=period,step_width=step_width,in_place=in_place,
                                 repetitions=line.repeat_count, step_height=step_height,
                                 depth_scale=.0008 if line.action in {"yuru","paytak_yuru"} else 0.0,
                                 amplitude=line.amplitude, bounce_height=line.bounce_height)
        elif line.action in {"prop_show","prop_hide"}:
            prop=self._line_prop(line)
            if prop:
                restore=prop.is_visible(end+1)
                prop.visibility_keys[start]=line.action=="prop_show"
                prop.visibility_keys[end+1]=restore
        elif line.action == "ifade_degistir":
            for slot, words in (("sol_goz", ("saskin", "kizgin", "normal")),
                                ("sag_goz", ("saskin", "kizgin", "normal")),
                                ("agiz", ("saskin", "normal", "acik"))):
                variant = find_variant(character, slot, *words)
                if variant:
                    instance.track(slot).set_sprite_key(start, variant)
                    original = character.parts[slot].active_variant
                    instance.track(slot).set_sprite_key(end+1, original)
        if line.expression:
            macro=character.expression_sets.get(line.expression)
            if macro:
                for slot,variant in macro.items():
                    if slot not in character.parts or not character.parts[slot].variant(variant): continue
                    track=instance.track(slot)
                    original=track.evaluate(end+1,self.main_window.project.interpolation).variant or character.parts[slot].active_variant
                    track.set_sprite_key(start,variant); track.set_sprite_key(end+1,original)
                return
            token=line.expression.casefold().replace(" ","_")
            for slot in ("sol_goz","sag_goz","agiz","kafa"):
                part=character.parts.get(slot)
                if not part: continue
                variant=next((v.name for v in part.variants
                              if v.name.casefold()==token or token in v.name.casefold()),"")
                if variant:
                    track=instance.track(slot)
                    source=track.evaluate(end+1,self.main_window.project.interpolation).variant or part.active_variant
                    track.set_sprite_key(start,variant)
                    track.set_sprite_key(end+1,source)

    def _bake_auto_idle(self, start: int, end: int) -> None:
        if not self.passive_idle.isChecked(): return
        self._clear_auto_idle()
        before: dict[str, dict[str, tuple[dict[int,Pose],dict[int,str]]]] = {}
        for instance in self.main_window.project.instances:
            character=self.main_window.characters.get(instance.character_folder)
            if not character: continue
            before[instance.id]={slot:(
                {frame:pose.copy() for frame,pose in instance.track(slot).keys.items()},
                dict(instance.track(slot).sprite_keys)) for slot in character.parts}
        fps = max(1, self.main_window.project.fps)
        for instance in self.main_window.project.instances:
            character = self.main_window.characters.get(instance.character_folder)
            if not character: continue
            blocked = []
            for line in self.active_scene.lines:
                if line.character_id != instance.id: continue
                duration = max(1, math.ceil(((line.duration_sec or 2.0)+line.post_roll_sec)*fps))
                if duration <= 0: continue
                line_start = line.start_frame; line_end = line_start+duration-1
                if line_end >= start and line_start <= end:
                    blocked.append((max(start, line_start), min(end, line_end)))
            blocked.sort()
            merged = []
            for left_edge, right_edge in blocked:
                if merged and left_edge <= merged[-1][1]+1:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], right_edge))
                else: merged.append((left_edge, right_edge))
            gaps = []; cursor = start
            for left_edge, right_edge in merged:
                if left_edge > cursor: gaps.append((cursor, left_edge-1))
                cursor = max(cursor, right_edge+1)
            if cursor <= end: gaps.append((cursor, end))
            def closed_eye(slot: str) -> str:
                part = character.parts.get(slot)
                if not part: return ""
                return next((variant.name for variant in part.variants
                             if any(word in variant.name.casefold() for word in ("kapali", "closed", "blink"))), "")
            left = closed_eye("sol_goz"); right = closed_eye("sag_goz")
            for gap_index, (gap_start, gap_end) in enumerate(gaps):
                bake_transform_cycle(instance, character, gap_start, max(gap_start+1, gap_end),
                                     self.main_window.project.interpolation, "idle", period=max(8, fps*3))
                if left or right:
                    seed = sum(ord(char) for char in instance.id)+gap_index
                    bake_blinks(instance, character, gap_start, max(gap_start+1, gap_end), fps,
                                left, right, seed)
        for instance_id, slots in before.items():
            instance=next((x for x in self.main_window.project.instances if x.id==instance_id),None)
            if not instance: continue
            for slot,(old_pose,old_sprite) in slots.items():
                track=instance.tracks.get(slot)
                if not track: continue
                for frame in set(old_pose)|set(track.keys):
                    old=old_pose.get(frame); new=track.keys.get(frame)
                    if (old is None) != (new is None) or (old and new and old.to_dict()!=new.to_dict()):
                        self._passive_pose_backup[(instance_id,slot,frame)] = old.copy() if old else None
                for frame in set(old_sprite)|set(track.sprite_keys):
                    old=old_sprite.get(frame); new=track.sprite_keys.get(frame)
                    if old != new: self._passive_sprite_backup[(instance_id,slot,frame)] = old

    def _clear_auto_idle(self) -> None:
        instances={item.id:item for item in self.main_window.project.instances}
        for (instance_id,slot,frame),pose in self._passive_pose_backup.items():
            instance=instances.get(instance_id)
            if not instance: continue
            track=instance.tracks.get(slot)
            if not track: continue
            if pose is None: track.keys.pop(frame,None)
            else: track.keys[frame]=pose.copy()
        for (instance_id,slot,frame),variant in self._passive_sprite_backup.items():
            instance=instances.get(instance_id)
            if not instance: continue
            track=instance.tracks.get(slot)
            if not track: continue
            if variant is None: track.sprite_keys.pop(frame,None)
            else: track.sprite_keys[frame]=variant
        self._passive_pose_backup.clear(); self._passive_sprite_backup.clear()

    def _passive_idle_toggled(self, enabled: bool) -> None:
        before = self._episode_state_cache or self._capture_episode_state()
        if not enabled:
            self._clear_auto_idle()
            self.main_window.scene_page.sync_scene()
        else:
            self._bake_auto_idle(0, max(1,self.main_window.project.frame_count-1))
            self.main_window.scene_page.sync_scene()
        self._record_episode_state(before, tr("history.toggle_passive_idle"))

    def _rebuild_speaker_audio(self, character_id: str) -> None:
        instance = next((item for item in self.main_window.project.instances if item.id == character_id), None)
        if not instance: return
        previous_audio_path=instance.audio_path
        lines = [line for line in self.active_scene.lines if line.character_id == character_id
                 and line.audio_path and Path(line.audio_path).is_file()]
        key = (self.active_scene.id, character_id)
        if not lines:
            if key in self._base_audio:
                (instance.audio_path, instance.audio_start_frame, instance.audio_original_path,
                 instance.audio_original_start_frame, instance.audio_duration_sec) = self._base_audio.pop(key)
                self.main_window.scene_page._clear_audio_lipsync(instance)
                if instance.audio_path and Path(instance.audio_path).is_file():
                    self.main_window.scene_page._refresh_audio_clip(instance, rebake=True)
                else:
                    self.main_window.scene_page.sync_scene()
                self.remove_generated_audio_if_unused(previous_audio_path)
            elif Path(instance.audio_path).name.startswith("episode_mix_"):
                self.main_window.scene_page._clear_audio_lipsync(instance)
                instance.audio_path = ""; instance.audio_original_path = ""
                instance.audio_start_frame = 0; instance.audio_original_start_frame = 0
                instance.audio_duration_sec = 0.0
                self.main_window.scene_page.sync_scene()
                self.remove_generated_audio_if_unused(previous_audio_path)
            return
        self._base_audio.setdefault(key, (instance.audio_path, instance.audio_start_frame,
            instance.audio_original_path, instance.audio_original_start_frame, instance.audio_duration_sec))
        self.main_window.scene_page._clear_audio_lipsync(instance)
        sample_rate = 44100
        fps=max(1,self.main_window.project.fps)
        decoded=[]; total_samples=0
        for line in lines:
            samples, _rate = load_audio_mono(line.audio_path, sample_rate)
            offset=round(line.start_frame/fps*sample_rate)
            decoded.append((offset,samples))
            total_samples=max(total_samples,offset+len(samples))
        mix=np.zeros(max(1,total_samples),dtype=np.float32)
        for offset,samples in decoded:
            end = min(len(mix), offset+len(samples))
            if end > offset: mix[offset:end] += samples[:end-offset]
        mix = np.clip(mix, -1.0, 1.0)
        pcm = np.round(mix*32767.0).astype("<i2")
        root = Path(self.main_window.project.path).parent if self.main_window.project.path else self.main_window.library.root
        audio_dir = root/"audio_assets"; audio_dir.mkdir(parents=True, exist_ok=True)
        composite = audio_dir/f"episode_mix_{self.active_scene.id}_{character_id}_{time.time_ns()}.wav"
        with wave.open(str(composite), "wb") as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(sample_rate); wav.writeframes(pcm.tobytes())
        instance.audio_path = str(composite.resolve()); instance.audio_original_path = instance.audio_path
        instance.audio_start_frame = 0; instance.audio_original_start_frame = 0
        instance.audio_duration_sec = len(mix)/sample_rate
        self.main_window.scene_page._refresh_audio_clip(instance, rebake=True)
        self.remove_generated_audio_if_unused(previous_audio_path)

    def listen_line(self, line: ScriptLine) -> None:
        if not line.audio_path or not Path(line.audio_path).is_file():
            QMessageBox.information(self, tr("ui.episode_studio.0c6811063c28"), tr("ui.episode_studio.c643a72eece5")); return
        player_tuple = self._players.get(line.audio_path)
        if player_tuple is None:
            if len(self._players)>=24:
                oldest=next(iter(self._players))
                self.dispose_players({oldest})
            output = QAudioOutput(self); player = QMediaPlayer(self); player.setAudioOutput(output)
            player.playbackStateChanged.connect(lambda state,path=line.audio_path:self._line_playback_state(path,state))
            self._players[line.audio_path] = (player, output)
        else: player, output = player_tuple
        if player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:
            player.stop(); return
        player.setSource(QUrl.fromLocalFile(line.audio_path)); player.setPosition(0); player.play()

    def _line_playback_state(self,path: str,state: QMediaPlayer.PlaybackState) -> None:
        editor=next((self._line_editors.get(id(line)) for line in self.active_scene.lines
                     if line.audio_path==path and self._line_editors.get(id(line))),None)
        if editor: editor.listen.setText(tr("audio.stop_listening") if state==QMediaPlayer.PlaybackState.PlayingState else tr("audio.listen"))

    def preview_line(self,line: ScriptLine) -> None:
        if self.main_window.play_timer.isActive(): self.main_window.toggle_play()
        if self._row_preview_player: self._row_preview_player.stop()
        self.main_window.scene_page.stop_synced_audio()
        self.main_window.scene_page._external_recording=True
        self.main_window.set_frame(min(line.start_frame,self.main_window.project.frame_count-1))
        self.main_window.toggle_play()
        duration_ms=max(1,round(((line.duration_sec if line.audio_path else (line.duration_sec or 2.0))
                                 +line.post_roll_sec)*1000))
        if line.audio_path and Path(line.audio_path).is_file():
            if self._row_preview_player is None:
                self._row_preview_player=QMediaPlayer(self); self._row_preview_player.setAudioOutput(QAudioOutput(self))
            self._row_preview_player.setSource(QUrl.fromLocalFile(line.audio_path))
            self._row_preview_player.setPosition(0); self._row_preview_player.play()
        self._row_preview_timer.start(duration_ms)

    def _finish_row_preview(self) -> None:
        if self._row_preview_player: self._row_preview_player.stop()
        self.main_window.scene_page._external_recording=False
        if self.main_window.play_timer.isActive(): self.main_window.toggle_play()

    def refresh_preview(self) -> None:
        self.mark_preview_dirty()

    def mark_preview_dirty(self) -> None:
        self._preview_dirty = True
        if hasattr(self, "tabs") and self.main_window.tabs.currentWidget() is not self:
            return
        if self.isVisible() and not self.preview_timer.isActive():
            self.preview_timer.start()

    def _render_preview_if_dirty(self) -> None:
        if not hasattr(self, "preview"): return
        if hasattr(self.main_window, "tabs") and self.main_window.tabs.currentWidget() is not self:
            return
        active_line=self.script_line_at_frame(self.main_window.current_frame)
        selected=self._preview_moving_id or (active_line.character_id if active_line else "")
        if not selected and self.main_window.scene_page.selected:
            selected=self.main_window.scene_page.selected[0]
        signature=(self.active_scene_id,self.main_window.current_frame,selected,
                   str(self.camera.currentData() or "full"))
        if not self._preview_dirty and signature==self._last_preview_signature:
            return
        self._preview_dirty=False
        self._last_preview_signature=signature
        try:
            image = _render_scene(self.main_window.project,self.main_window.library,
                                  self.main_window.characters,1280,800,self.main_window.current_frame)
            if self.camera.currentData() in {"speaker","cut","soft"}: self.preview.fit_camera()
            self.preview.update_frame_image(image,self.main_window.project,
                self.subtitle_for_frame(self.main_window.current_frame),
                selected)
            self.preview_frame.setText(tr("ui.episode_studio.e14f8f594e21", current_frame=self.main_window.current_frame, value1=self.main_window.project.frame_count-1))
        except (OSError, RuntimeError, ValueError):
            self.preview_frame.setText(tr("ui.episode_studio.6ac9487ff9ad"))

    def script_line_at_frame(self, frame: int) -> ScriptLine | None:
        fps=max(1,self.main_window.project.fps)
        return next((line for line in self.active_scene.lines
                     if line.start_frame <= frame < line.start_frame+
                     max(1,math.ceil(((line.duration_sec or 2.0)+line.post_roll_sec)*fps))),None)

    def line_start_position(self,line: ScriptLine,instance: SceneInstance) -> tuple[float,float]:
        try: index=self.active_scene.lines.index(line)
        except ValueError: return instance.x,instance.y
        x,y=instance.x,instance.y
        for prior in self.active_scene.lines[:index]:
            if prior.character_id==instance.id and prior.action in {"yuru","paytak_yuru"}:
                x,y=prior.target_x,prior.target_y
        return x,y

    def _target_dragged(self, line: ScriptLine, point: QPointF) -> None:
        line.target_x=max(-640.0,min(640.0,point.x()))
        line.target_y=max(-400.0,min(400.0,point.y()))
        instance=self._speaker_instance(line)
        start_x,_=self.line_start_position(line,instance) if instance else (0.0,0.0)
        line.direction="left" if line.target_x < start_x else "right"
        editor=self._line_editors.get(id(line))
        if editor:
            editor.direction.blockSignals(True)
            editor.direction.setCurrentIndex(max(0,editor.direction.findData(line.direction)))
            editor.direction.blockSignals(False)
            editor.target_x.blockSignals(True); editor.target_x.setValue(line.target_x); editor.target_x.blockSignals(False)
            editor.target_y.blockSignals(True); editor.target_y.setValue(line.target_y); editor.target_y.blockSignals(False)
        self.preview.update_target_line(line)

    def _target_dropped(self, line: ScriptLine) -> None:
        self._line_changed(line)

    def subtitle_for_frame(self,frame: int) -> str:
        fps=max(1,self.main_window.project.fps)
        for line in self.active_scene.lines:
            duration=max(1,math.ceil(((line.duration_sec or 2.0)+line.post_roll_sec)*fps))
            if line.subtitle_enabled and line.text.strip() and line.start_frame<=frame<line.start_frame+duration:
                return line.text.strip()
        return ""

    def save_episode(self) -> None:
        if self._recording_line is not None: self.stop_line_recording()
        projects_root = Path.cwd() / "projects"
        projects_root.mkdir(parents=True, exist_ok=True)
        initial = Path(self.episode_path) if self.episode_path else projects_root / "episode.json"
        filename, _ = QFileDialog.getSaveFileName(self, tr("dialogs.save_episode"), str(initial), tr("ui.episode_studio.947a015f2e02"))
        if not filename: return
        path = Path(filename)
        if path.suffix.casefold() != ".json": path = path.with_suffix(".json")
        try:
            relative_path = path.resolve().relative_to(projects_root.resolve())
        except ValueError:
            relative_path = Path()
        if len(relative_path.parts) < 2:
            slug = slugify_ascii(path.stem) or "cutout-episode"
            path = projects_root / slug / "episode.json"
        else:
            path = projects_root / relative_path.parts[0] / "episode.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        for folder_name in ("audio_assets", "scene_assets", "exports"):
            (path.parent / folder_name).mkdir(parents=True, exist_ok=True)
        self.active_scene.project = self.main_window.project
        asset_root = path.parent / "scene_assets"
        audio_root = path.parent / "audio_assets"
        scenes_data = []
        try:
            library_source = self.main_window.library.root / "characters"
            library_target = path.parent / "characters"
            if library_source.is_dir() and library_source.resolve() != library_target.resolve():
                shutil.copytree(library_source, library_target, dirs_exist_ok=True)
            for scene in self.scenes:
                project = copy.deepcopy(scene.project)
                scene_assets = asset_root/scene.id
                path_map: dict[str, str] = {}
                for obj in project.scene_objects:
                    source = Path(obj.path)
                    if source.is_file():
                        target = scene_assets/"objects"/f"{obj.id}_{source.name}"
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if source.resolve() != target.resolve(): shutil.copy2(source, target)
                        obj.path = str(target.resolve())
                for instance in project.instances:
                    for attr in ("audio_path", "audio_original_path"):
                        value = getattr(instance, attr)
                        if not value or not Path(value).is_file(): continue
                        resolved = str(Path(value).resolve())
                        if resolved not in path_map:
                            target = audio_root/scene.id/f"{instance.id}_{Path(value).name}"
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if Path(value).resolve() != target.resolve(): shutil.copy2(value, target)
                            path_map[resolved] = str(target.resolve())
                        setattr(instance, attr, path_map[resolved])
                lines_data = []
                for index, line in enumerate(scene.lines):
                    line_copy = copy.deepcopy(line)
                    for attr in ("audio_path", "source_audio_path"):
                        value = getattr(line_copy, attr)
                        if value and Path(value).is_file():
                            target = audio_root/scene.id/"lines"/f"{index}_{Path(value).name}"
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if Path(value).resolve() != target.resolve(): shutil.copy2(value, target)
                            setattr(line_copy, attr, str(target.resolve()))
                    lines_data.append(line_copy.to_dict(path.parent))
                scenes_data.append({"id": scene.id, "name": scene.name,
                    "transition_in": scene.transition_in, "project": project.to_dict("characters", path.parent),
                    "lines": lines_data})
            payload = {"format": "cutout-studio-episode", "version": 1,
                       "library_root": "characters",
                       "active_scene_id": self.active_scene_id, "scenes": scenes_data,
                       "connections": [[a,b] for a,b in self.connections],
                       "passive_idle": self.passive_idle.isChecked()}
            temp = path.with_suffix(path.suffix+".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
            self.episode_path = str(path.resolve())
            self.main_window._last_save_path = self.episode_path
            for scene in self.scenes:
                scene.undo_stack.setClean()
            self.structure_dirty = False
            self.main_window.undo_stack.setClean()
            self.main_window._recovered_unsaved = False
            self.main_window._refresh_dirty_status()
            if not self.main_window._is_dirty():
                self.main_window._remove_autosave()
            self.main_window.statusBar().showMessage(tr("status.episode_saved", path=path), 4000)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.critical(self, tr("dialogs.error"), str(exc))

    def open_episode(self) -> None:
        if self._recording_line is not None: self.stop_line_recording()
        filename, _ = QFileDialog.getOpenFileName(self, tr("dialogs.open_episode"), str(self.main_window.library.root), tr("ui.episode_studio.947a015f2e02"))
        if not filename: return
        path = Path(filename)
        try:
            self.dispose_players()
            self.main_window.scene_page.dispose_players()
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("format") != "cutout-studio-episode": raise ValueError(tr("ui.episode_studio.04ce07e0a298"))
            library_path = Path(payload.get("library_root", self.main_window.library.root))
            if not library_path.is_absolute(): library_path = path.parent/library_path
            if library_path.name == "characters": library_path = library_path.parent
            if library_path.exists():
                self.main_window.library.set_root(library_path, copy_existing=False)
                self.main_window.refresh_library()
            loaded = []
            for data in payload.get("scenes", []):
                project = Project.from_dict(data.get("project", {}), path.parent)
                project.path = ""
                for instance in project.instances:
                    if instance.audio_path: instance.audio_duration_sec = 0.0
                lines = [ScriptLine.from_dict(item, path.parent) for item in data.get("lines", [])]
                cursor=0; fps=max(1,project.fps)
                for line in lines:
                    line.start_frame=cursor
                    if line.audio_path and Path(line.audio_path).is_file():
                        from audio_editor import audio_duration_ms
                        line.duration_sec=audio_duration_ms(line.audio_path)/1000.0
                    cursor+=max(1,math.ceil((max(0.1,line.duration_sec)+line.post_roll_sec)*fps))
                project.frame_count=max(project.frame_count,min(36000,max(2,cursor)))
                loaded.append(EpisodeScene(str(data.get("name", tr("episode.scene_name", number=len(loaded)+1))), project,
                    str(data.get("id") or _id()),
                    data.get("transition_in") if data.get("transition_in") in {"cut", "fade"} else "cut", lines))
            if not loaded: raise ValueError(tr("ui.episode_studio.97a2954a48f7"))
            self._base_audio.clear()
            self.scenes = loaded
            self.structure_dirty = False
            self.episode_path = str(path.resolve())
            self.main_window._recovered_unsaved = False
            self.watch_scene_stacks()
            for scene in self.scenes:
                scene.undo_stack.setClean()
            valid_ids={scene.id for scene in loaded}
            self.connections=[(str(pair[0]),str(pair[1])) for pair in payload.get("connections",[])
                              if isinstance(pair,(list,tuple)) and len(pair)==2
                              and str(pair[0]) in valid_ids and str(pair[1]) in valid_ids
                              and str(pair[0])!=str(pair[1])]
            if not self.connections:
                self.connections=[(loaded[i].id,loaded[i+1].id) for i in range(len(loaded)-1)]
            target_id = str(payload.get("active_scene_id", loaded[0].id))
            if not any(scene.id == target_id for scene in loaded): target_id = loaded[0].id
            if self.main_window.play_timer.isActive(): self.main_window.toggle_play()
            self._clear_auto_idle()
            self.active_scene_id = target_id
            current = next(scene for scene in loaded if scene.id == target_id)
            self.main_window.project = current.project
            self.main_window.current_frame = 0
            self.main_window.undo_stack.clear()
            self.main_window.undo_stack.setClean()
            self.main_window.set_active_episode_stack(current.undo_stack)
            self.main_window.fps_box.blockSignals(True); self.main_window.fps_box.setValue(current.project.fps); self.main_window.fps_box.blockSignals(False)
            self.main_window.frame_count_box.blockSignals(True); self.main_window.frame_count_box.setValue(current.project.frame_count); self.main_window.frame_count_box.blockSignals(False)
            self.main_window.loop_check.blockSignals(True); self.main_window.loop_check.setChecked(current.project.loop); self.main_window.loop_check.blockSignals(False)
            self.main_window.onion_check.blockSignals(True); self.main_window.onion_check.setChecked(current.project.onion_skin); self.main_window.onion_check.blockSignals(False)
            interpolation_index = self.main_window.interpolation_box.findData(current.project.interpolation)
            self.main_window.interpolation_box.blockSignals(True)
            self.main_window.interpolation_box.setCurrentIndex(max(0, interpolation_index))
            self.main_window.interpolation_box.blockSignals(False)
            self.main_window.scene_page.selected = None
            self.passive_idle.blockSignals(True)
            self.passive_idle.setChecked(bool(payload.get("passive_idle", True)))
            self.passive_idle.blockSignals(False)
            self._passive_pose_backup.clear(); self._passive_sprite_backup.clear()
            self.main_window.scene_page.set_project(current.project)
            self._rebake_active_scene_lines()
            self.main_window.set_frame(0)
            self._refresh_all()
            self.main_window._last_save_path = str(path.resolve())
            self.main_window._remove_autosave()
            self.main_window.statusBar().showMessage(tr("status.episode_opened", name=path.name), 4000)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, ImportError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, tr("dialogs.error"), str(exc))

    def export_episode_dialog(self) -> None:
        if self._recording_line is not None: self.stop_line_recording()
        if not self.scenes: return
        workspace = Path(self.episode_path).parent if self.episode_path else (
            Path(self.main_window.project.path).parent if self.main_window.project.path else self.main_window.library.root)
        default = workspace / "exports"
        default.mkdir(parents=True, exist_ok=True)
        filename, _ = QFileDialog.getSaveFileName(self, tr("ui.episode_studio.bc7aadecdf37"), str(default/"episode.mp4"), tr("ui.episode_studio.bb32fe3d6520"))
        if not filename: return
        output = Path(filename)
        if output.suffix.casefold() != ".mp4": output = output.with_suffix(".mp4")
        self.active_scene.project = self.main_window.project
        scenes_snapshot=copy.deepcopy(self.ordered_scenes())
        characters_snapshot=copy.deepcopy(self.main_window.characters)
        library=self.main_window.library
        def task(cancel_check,process_holder,report_progress):
            return render_episode(scenes_snapshot,library,characters_snapshot,output,
                progress=report_progress,cancel_check=cancel_check,process_holder=process_holder)
        self.main_window.start_export_task(task,tr("ui.episode_studio.0be044b50727"), tr("ui.episode_studio.f89a1fd1b8c9"),
                                          tr("ui.episode_studio.d44a5f0dc30e"))

    def ordered_scenes(self) -> list[EpisodeScene]:
        """Return scenes in deterministic graph order, including disconnected nodes."""
        by_id={scene.id:scene for scene in self.scenes}
        outgoing={scene.id:[] for scene in self.scenes}
        incoming=set()
        for source,target in self.connections:
            if source in by_id and target in by_id and target not in outgoing[source]:
                outgoing[source].append(target); incoming.add(target)
        ordered=[]; visited=set()

        def visit(scene_id: str) -> None:
            if scene_id in visited: return
            visited.add(scene_id); ordered.append(by_id[scene_id])
            for target_id in outgoing[scene_id]: visit(target_id)

        for scene in self.scenes:
            if scene.id not in incoming: visit(scene.id)
        for scene in self.scenes:
            visit(scene.id)
        return ordered


def _ensure_audio_stream(video: Path, duration: float, ffmpeg: str, destination: Path,
                         cancel_check=None, process_holder=None) -> Path:
    """Add silence to a scene render that has no linked character audio."""
    result = _run_cancellable([ffmpeg, "-y", "-v", "error", "-i", str(video),
        "-f", "lavfi", "-t", f"{duration:.6f}", "-i", "anullsrc=r=44100:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest", str(destination)],cancel_check,process_holder)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip() or tr("ui.episode_studio.5591a083941d"))
    return destination


def _apply_scene_fades(video: Path, output: Path, duration: float, fade_in: bool,
                       fade_out: bool, ffmpeg: str,cancel_check=None,
                       process_holder=None) -> Path:
    filters = []
    fade = min(.35, max(.08, duration/4.0))
    if fade_in: filters.append(f"fade=t=in:st=0:d={fade:.6f}")
    if fade_out: filters.append(f"fade=t=out:st={max(0.0,duration-fade):.6f}:d={fade:.6f}")
    if not filters:
        shutil.copy2(video, output); return output
    result = _run_cancellable([ffmpeg, "-y", "-v", "error", "-i", str(video), "-vf", ",".join(filters),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "copy",
        "-movflags", "+faststart", str(output)],cancel_check,process_holder)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip() or tr("ui.episode_studio.27299247e72a"))
    return output


def render_episode(scenes: list[EpisodeScene], library, characters: dict,
                   output: str | Path, progress=None, cancel_check=None,
                   process_holder=None) -> Path:
    """Render scenes at a common FPS, apply transition fades, then mux into one MP4."""
    if not scenes: raise ValueError(tr("errors.no_scenes_to_render"))
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    target = Path(output).expanduser().resolve(); target.parent.mkdir(parents=True, exist_ok=True)
    fps = max(1, scenes[0].project.fps)
    temporary = tempfile.TemporaryDirectory(prefix=f".{target.stem}_render_", dir=target.parent)
    temp_root = Path(temporary.name)
    prepared: list[Path] = []
    try:
        for index, scene in enumerate(scenes):
            if cancel_check and cancel_check(): raise ExportCancelledError(tr("ui.episode_studio.075e17162179"))
            if progress: progress(f"{scene.name}: kareler render ediliyor ({index+1}/{len(scenes)})…")
            project = copy.deepcopy(scene.project)
            frame_count = max(2, project.frame_count)
            project.frame_count = frame_count
            project.subtitle_cues=[{"start_frame":line.start_frame,
                "end_frame":line.start_frame+max(1,math.ceil(((line.duration_sec or 2.0)+line.post_roll_sec)*project.fps)),
                "text":line.text.strip()} for line in scene.lines
                if line.subtitle_enabled and line.text.strip()]
            raw = temp_root/f"scene_{index:04d}.mp4"
            export_project(project, library, characters, raw, "mp4",
                progress=lambda done,total,name=scene.name: progress(f"{name}: kare {done}/{total}") if progress else None,
                cancel_check=cancel_check,process_holder=process_holder)
            duration = frame_count/max(1,project.fps)
            has_audio = any(item.audio_path and Path(item.audio_path).is_file() for item in project.instances)
            audio_ready = raw if has_audio else _ensure_audio_stream(raw, duration, ffmpeg,
                temp_root/f"silent_{index:04d}.mp4",cancel_check,process_holder)
            fade_in = index > 0 and scene.transition_in == "fade"
            fade_out = index+1 < len(scenes) and scenes[index+1].transition_in == "fade"
            prepared_path = _apply_scene_fades(audio_ready, temp_root/f"prepared_{index:04d}.mp4",
                                                duration, fade_in, fade_out, ffmpeg,cancel_check,process_holder)
            prepared.append(prepared_path)
        if progress: progress(tr("ui.episode_studio.601a702587bb"))
        if len(prepared) == 1:
            if cancel_check and cancel_check(): raise ExportCancelledError(tr("ui.episode_studio.075e17162179"))
            staged=temp_root/"episode_final.mp4"
            shutil.copy2(prepared[0], staged)
            staged.replace(target)
            return target
        args = [ffmpeg, "-y", "-v", "error"]
        for clip in prepared: args.extend(["-i", str(clip)])
        graph = []
        inputs = []
        for index in range(len(prepared)):
            graph.append(f"[{index}:v]fps={fps},settb=AVTB,setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{index}]")
            graph.append(f"[{index}:a]aresample=44100,aformat=sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{index}]")
            inputs.extend([f"[v{index}]", f"[a{index}]"])
        graph.append("".join(inputs)+f"concat=n={len(prepared)}:v=1:a=1[outv][outa]")
        args.extend(["-filter_complex", ";".join(graph), "-map", "[outv]", "-map", "[outa]",
                     "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                     str(temp_root/"episode_final.mp4")])
        result = _run_cancellable(args,cancel_check,process_holder)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip() or tr("ui.episode_studio.49d9d16b5911"))
        (temp_root/"episode_final.mp4").replace(target)
        return target
    finally:
        temporary.cleanup()
