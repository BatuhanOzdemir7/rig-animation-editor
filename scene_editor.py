"""Scene editing, hierarchy, timeline, and audio controls."""
from __future__ import annotations

from i18n import tr

import json
import copy
import math
import shutil
import sys
import time
import wave
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt, QTimer, QSize, QUrl, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QIcon, QKeySequence, QPalette, QPixmap,
                         QUndoCommand, QUndoStack)
from audio_engine import (QAudio, QAudioFormat, QAudioOutput, QAudioSource,
                          QMediaDevices, QMediaPlayer, load_audio_mono, process_audio_file)
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                             QDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QPushButton, QProgressDialog, QScrollArea, QSizePolicy,
                             QSlider, QSpinBox, QSplitter, QTabWidget, QToolBar, QVBoxLayout,
                             QWidget, QInputDialog, QTreeWidget, QTreeWidgetItem, QAbstractItemView)

from canvas import RigCanvasView, default_offset, image_size, pixmap_for
from exporter import ExportWorker, export_project
from baker import audio_rms_per_frame, bake_blinks, bake_lipsync, bake_transform_cycle
from baker_dialog import AnimationBakerDialog
from audio_editor import AudioEditorDialog, audio_duration_ms as audio_editor_duration
from episode_studio import EpisodeStudioWidget
from joint_splitter import split_limb
from library import CharacterLibrary
from models import (AnimationTrack, CharacterDefinition, ImageVariant, Pose, Project,
                    SLOT_LABELS, SLOT_PARENTS, SYMMETRIC_SLOT, SceneInstance, SceneObject,
                    slot_label, slugify_ascii)
from timeline import TimelineWidget
from workshop import apply_expression, apply_pose, capture_expression, capture_pose


from ui_helpers import resettable_field, spinbox

class SceneAnimationWidget(QWidget):
    """Library placement, editable scene parts, expression swaps, and timeline."""
    def __init__(self, main_window: "MainWindow", parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.project = main_window.project
        self.library = main_window.library
        self.characters: dict[str, CharacterDefinition] = {}
        self.selected: tuple[str, str] | None = None
        self.auto_key = True
        self._building_variants = False
        self._building_hierarchy = False
        self._selecting_from_hierarchy = False
        self._gesture_before = None
        self._recording = False
        self._external_recording = False
        self._audio_source = None
        self._audio_input_device = None
        self._recording_chunks: list[bytes] = []
        self._recording_instance_id: str | None = None
        self._recording_start_frame = 0
        self._recording_before_state = None
        self._recording_started_playback = False
        self._audio_players: dict[str, tuple[QMediaPlayer, QAudioOutput, str]] = {}
        self._audio_preview_id: str | None = None
        self._audio_volume = .8
        self._audio_muted = False
        self._build_ui()
        self.set_library_data({}, [])

    def _build_ui(self) -> None:
        root = QVBoxLayout(self); root.setContentsMargins(9, 9, 9, 9); root.setSpacing(7)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)
        library_panel = QWidget(); lib_l = QVBoxLayout(library_panel); lib_l.setContentsMargins(0,0,0,0)
        lib_l.addWidget(QLabel(tr("ui.scene_editor.78f94aa1b716")))
        self.library_list = QListWidget(); lib_l.addWidget(self.library_list, 1)
        buttons = QHBoxLayout(); self.add_actor_btn = QPushButton(tr("ui.scene_editor.2cac1c58abe7")); self.remove_actor_btn = QPushButton(tr("ui.scene_editor.af848108aee9"))
        buttons.addWidget(self.add_actor_btn); buttons.addWidget(self.remove_actor_btn); lib_l.addLayout(buttons)
        layer_title = QHBoxLayout(); layer_title.addWidget(QLabel(tr("ui.scene_editor.0a63426daf1a"))); layer_title.addStretch(1)
        self.add_background_btn = QPushButton(tr("ui.scene_editor.666c86dd4bc9"))
        self.add_prop_btn = QPushButton(tr("ui.scene_editor.c29a4223959d"))
        layer_title.addWidget(self.add_background_btn); layer_title.addWidget(self.add_prop_btn); lib_l.addLayout(layer_title)
        self.hierarchy = QTreeWidget(); self.hierarchy.setColumnCount(3)
        self.hierarchy.setHeaderLabels([tr("scene.layer_header"), tr("scene.visibility_header"), tr("scene.lock_header")])
        self.hierarchy.setRootIsDecorated(True); self.hierarchy.setAlternatingRowColors(True)
        self.hierarchy.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.hierarchy.setColumnWidth(0, 145); self.hierarchy.setColumnWidth(1, 52); self.hierarchy.setColumnWidth(2, 40)
        lib_l.addWidget(self.hierarchy, 2)
        layer_order_row = QHBoxLayout(); self.layer_up_btn = QPushButton(tr("ui.scene_editor.e5b337521792")); self.layer_down_btn = QPushButton(tr("ui.scene_editor.0baa915d09ec"))
        layer_order_row.addWidget(self.layer_up_btn); layer_order_row.addWidget(self.layer_down_btn); lib_l.addLayout(layer_order_row)
        self.library_path_label = QLabel(str(self.library.characters_dir)); self.library_path_label.setWordWrap(True); self.library_path_label.setStyleSheet("color:#818b9b;font-size:9px")
        lib_l.addWidget(self.library_path_label)
        split.addWidget(library_panel)

        center = QWidget(); center_l = QVBoxLayout(center); center_l.setContentsMargins(0,0,0,0); center_l.setSpacing(5)
        stage_bar = QHBoxLayout(); stage_bar.addWidget(QLabel(tr("ui.scene_editor.0291f1b86e51"))); stage_bar.addStretch(1)
        self.audio_btn = QPushButton(tr("ui.scene_editor.aa6b219784a7"))
        self.baker_btn = QPushButton(tr("ui.scene_editor.98d31d24154d"))
        self.flip_character_btn = QPushButton(tr("ui.scene_editor.8100e7de65ee"))
        self.attach_prop_btn = QPushButton(tr("ui.scene_editor.2e099da8b9e6"))
        self.key_btn = QPushButton(tr("ui.scene_editor.ac9d828b1818")); self.delete_key_btn = QPushButton(tr("ui.scene_editor.867c2f1797f5"))
        stage_bar.addWidget(self.audio_btn); stage_bar.addWidget(self.baker_btn)
        stage_bar.addWidget(self.flip_character_btn); stage_bar.addWidget(self.attach_prop_btn)
        stage_bar.addWidget(self.key_btn); stage_bar.addWidget(self.delete_key_btn)
        center_l.addLayout(stage_bar)
        audio_bar = QHBoxLayout()
        self.record_btn = QPushButton(tr("ui.scene_editor.6177dd00c4bb"))
        self.stop_record_btn = QPushButton(tr("ui.scene_editor.2ebac92e2474")); self.stop_record_btn.setEnabled(False)
        self.listen_btn = QPushButton(tr("ui.scene_editor.46a3fc312a6a"))
        self.edit_audio_btn = QPushButton(tr("ui.scene_editor.706ecb7df769"))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal); self.volume_slider.setRange(0, 100); self.volume_slider.setValue(80); self.volume_slider.setMaximumWidth(105)
        self.mute_check = QCheckBox(tr("ui.scene_editor.0c544b1fa560"))
        audio_bar.addWidget(self.record_btn); audio_bar.addWidget(self.stop_record_btn)
        audio_bar.addWidget(self.listen_btn); audio_bar.addWidget(self.edit_audio_btn)
        audio_bar.addWidget(QLabel(tr("ui.scene_editor.69db8b65b579"))); audio_bar.addWidget(self.volume_slider); audio_bar.addWidget(self.mute_check)
        self.canvas = RigCanvasView(); center_l.addWidget(self.canvas, 1)
        hint = QLabel(tr("ui.scene_editor.7c74b950d5d8"))
        hint.setStyleSheet("color:#8791a1;font-size:10px"); center_l.addWidget(hint)
        split.addWidget(center)

        inspector = QWidget(); inspector.setMinimumWidth(230); inspector.setMaximumWidth(320)
        ins_l = QVBoxLayout(inspector); ins_l.setContentsMargins(0,0,0,0); ins_l.setSpacing(7)
        ins_l.addWidget(QLabel(tr("ui.scene_editor.e4a303429944")))
        self.selected_label = QLabel(tr("ui.scene_editor.9f812e1fbedb")); self.selected_label.setWordWrap(True); self.selected_label.setStyleSheet("font-weight:600;color:#d8d0fb")
        ins_l.addWidget(self.selected_label)
        ins_l.addWidget(QLabel(tr("ui.scene_editor.4f8e034e05f5")))
        form = QFormLayout(); self.pos_x = spinbox(); self.pos_y = spinbox(); self.rotation = spinbox(0, -3600, 3600)
        form.addRow(tr("ui.scene_editor.96600c54df22"), resettable_field(self.pos_x, lambda: self._set_transform(x=0)))
        form.addRow(tr("ui.scene_editor.2c3defe8577d"), resettable_field(self.pos_y, lambda: self._set_transform(y=0)))
        form.addRow(tr("ui.scene_editor.4f9a9ed7447e"), resettable_field(self.rotation, lambda: self._set_transform(rotation=0)))
        self.scale_x_box = spinbox(1, .05, 8); self.scale_y_box = spinbox(1, .05, 8)
        form.addRow(tr("ui.scene_editor.b6934eb4993e"), resettable_field(self.scale_x_box, lambda: self._set_transform(scale_x=1)))
        form.addRow(tr("ui.scene_editor.58661e88479a"), resettable_field(self.scale_y_box, lambda: self._set_transform(scale_y=1)))
        ins_l.addLayout(form)
        self.rotate_l = QPushButton(tr("ui.scene_editor.482831a6fd7b")); self.rotate_r = QPushButton(tr("ui.scene_editor.5ebbd976748a"))
        rot_row = QHBoxLayout(); rot_row.addWidget(self.rotate_l); rot_row.addWidget(self.rotate_r); ins_l.addLayout(rot_row)
        ins_l.addWidget(QLabel(tr("ui.scene_editor.7091d63b5ee9")))
        self.variants_host = QWidget(); self.variants_grid = QGridLayout(self.variants_host); self.variants_grid.setContentsMargins(0,0,0,0); self.variants_grid.setSpacing(4)
        variants_scroll = QScrollArea(); variants_scroll.setWidgetResizable(True); variants_scroll.setWidget(self.variants_host); variants_scroll.setMinimumHeight(140); ins_l.addWidget(variants_scroll, 1)
        self.auto_key_check = QCheckBox(tr("ui.scene_editor.70bf8660379c")); self.auto_key_check.setChecked(True); ins_l.addWidget(self.auto_key_check)
        self.white_check = QCheckBox(tr("ui.scene_editor.caeb885498e5")); ins_l.addWidget(self.white_check)
        tolerance_row = QHBoxLayout(); tolerance_row.addWidget(QLabel(tr("ui.scene_editor.36eee326cf37"))); self.white_tolerance = QSpinBox(); self.white_tolerance.setRange(0,255); self.white_tolerance.setValue(32); tolerance_row.addWidget(self.white_tolerance); ins_l.addLayout(tolerance_row)
        self.fit_background_btn = QPushButton(tr("ui.scene_editor.f3ff398cd86a"))
        ins_l.addWidget(self.fit_background_btn)
        self.scene_info = QLabel(tr("ui.scene_editor.a8bbbc9479ac"))
        self.scene_info.setWordWrap(True); self.scene_info.setStyleSheet("color:#8590a0;font-size:10px"); ins_l.addWidget(self.scene_info)
        split.addWidget(inspector); split.setSizes([200, 760, 270])

        self.timeline = TimelineWidget(); scroll = QScrollArea(); scroll.setWidget(self.timeline); scroll.setWidgetResizable(False); scroll.setMinimumHeight(154); scroll.setMaximumHeight(210)
        root.addWidget(scroll)
        root.addLayout(audio_bar)
        self.add_actor_btn.clicked.connect(self.add_selected_character)
        self.audio_btn.clicked.connect(self.attach_audio)
        self.flip_character_btn.clicked.connect(self.flip_selected_character)
        self.attach_prop_btn.clicked.connect(self.attach_selected_prop)
        self.baker_btn.clicked.connect(self.open_baker)
        self.record_btn.clicked.connect(self.start_recording)
        self.stop_record_btn.clicked.connect(self.stop_recording)
        self.listen_btn.clicked.connect(self.toggle_audio_preview)
        self.edit_audio_btn.clicked.connect(self.edit_selected_audio)
        self.volume_slider.valueChanged.connect(self._set_audio_volume)
        self.mute_check.toggled.connect(self._set_audio_muted)
        self.remove_actor_btn.clicked.connect(self.remove_selected_character)
        self.add_background_btn.clicked.connect(lambda: self.add_scene_image("background"))
        self.add_prop_btn.clicked.connect(lambda: self.add_scene_image("prop"))
        self.layer_up_btn.clicked.connect(lambda: self.move_selected_layer(-1))
        self.layer_down_btn.clicked.connect(lambda: self.move_selected_layer(1))
        self.hierarchy.itemChanged.connect(self._hierarchy_item_changed)
        self.hierarchy.itemSelectionChanged.connect(self._hierarchy_selection_changed)
        self.library_list.itemDoubleClicked.connect(lambda _: self.add_selected_character())
        self.canvas.partSelected.connect(self._part_selected)
        self.canvas.partTransformChanged.connect(self._part_transform_changed)
        self.canvas.pivotChanged.connect(lambda *_: None)
        self.canvas.contextVariantRequested.connect(self._context_variant)
        self.canvas.flipRequested.connect(self._context_flip)
        self.canvas.resetScaleRequested.connect(self._context_reset_scale)
        self.canvas.transformGestureStarted.connect(self._begin_transform_gesture)
        self.canvas.transformGestureFinished.connect(self._finish_transform_gesture)
        self.canvas.selectionCleared.connect(self._selection_cleared)
        self.canvas.deleteRequested.connect(self._delete_requested)
        self.pos_x.valueChanged.connect(lambda v: self._set_transform(x=v))
        self.pos_y.valueChanged.connect(lambda v: self._set_transform(y=v))
        self.rotation.valueChanged.connect(lambda v: self._set_transform(rotation=v))
        self.scale_x_box.valueChanged.connect(lambda v: self._set_transform(scale_x=v))
        self.scale_y_box.valueChanged.connect(lambda v: self._set_transform(scale_y=v))
        self.white_check.toggled.connect(self._set_scene_white)
        self.white_tolerance.valueChanged.connect(self._set_scene_tolerance)
        self.fit_background_btn.clicked.connect(self.fit_selected_background)
        self.rotate_l.clicked.connect(lambda: self._rotate(-5)); self.rotate_r.clicked.connect(lambda: self._rotate(5))
        self.key_btn.clicked.connect(self.add_keyframe); self.delete_key_btn.clicked.connect(self.delete_keyframe)
        self.auto_key_check.toggled.connect(self.set_auto_key)
        self.timeline.frameChanged.connect(self.main_window.set_frame)
        self.timeline.trackSelected.connect(self.canvas.select_part)
        self.timeline.audioClipMoved.connect(self._move_audio_clip)

    def set_project(self, project: Project) -> None:
        self.dispose_players()
        self.project = project
        self.sync_scene()

    def _find_object(self, object_id: str | None = None) -> SceneObject | None:
        target = object_id if object_id is not None else (self.selected[0] if self.selected else None)
        return next((obj for obj in self.project.scene_objects if obj.id == target), None)

    def _track_for_selection(self):
        if not self.selected: return None
        obj = self._find_object()
        if obj and self.selected[1] == "prop": return obj.track
        instance = next((x for x in self.project.instances if x.id == self.selected[0]), None)
        return instance.track(self.selected[1]) if instance else None

    def _track_by_key(self, instance_id: str, slot: str):
        if slot == "prop":
            obj = self._find_object(instance_id)
            return obj.track if obj else None
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        return instance.track(slot) if instance else None

    def _restore_track(self, instance_id: str, slot: str, track: AnimationTrack) -> None:
        obj = self._find_object(instance_id) if slot == "prop" else None
        if obj: obj.track = copy.deepcopy(track)
        else:
            instance = next((x for x in self.project.instances if x.id == instance_id), None)
            if not instance: return
            instance.tracks[slot] = copy.deepcopy(track)
        self.canvas.set_frame(self.main_window.current_frame, self.project.interpolation)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._sync_inspector()

    def _restore_tracks(self, instance_id: str, tracks: dict[str, AnimationTrack]) -> None:
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        if not instance: return
        instance.tracks = copy.deepcopy(tracks)
        self.sync_scene()
        if self.selected and self.selected[0] == instance_id:
            self.canvas.select_part(*self.selected)

    def _restore_baker_state(self, instance_id: str, state) -> None:
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        if not instance: return
        tracks, pose_frames, sprite_frames = state
        instance.tracks = copy.deepcopy(tracks)
        instance.audio_lipsync_pose_frames = list(pose_frames)
        instance.audio_lipsync_sprite_frames = list(sprite_frames)
        self.sync_scene()
        if self.selected and self.selected[0] == instance_id:
            self.canvas.select_part(*self.selected)

    def attach_audio(self) -> None:
        instance_id = self.selected[0] if self.selected else None
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        if not instance:
            QMessageBox.information(self, tr("ui.scene_editor.9cbbdbe4f6f9"), tr("ui.scene_editor.69fc8a22ac04"))
            return
        filename, _ = QFileDialog.getOpenFileName(self, tr("ui.scene_editor.532519968b5e"), str(self.library.root),
                                                  tr("ui.scene_editor.b0d117399f9f"))
        if not filename: return
        before = self.main_window.capture_scene_state()
        self._clear_audio_lipsync(instance)
        instance.audio_path = str(Path(filename).resolve())
        instance.audio_start_frame = self.main_window.current_frame
        instance.audio_original_path = instance.audio_path
        instance.audio_original_start_frame = instance.audio_start_frame
        instance.audio_duration_sec = 0.0
        try:
            self._refresh_audio_clip(instance)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            QMessageBox.warning(self, tr("ui.scene_editor.444bafbd0a06"), str(exc))
        self.stop_synced_audio()
        self._push_scene_snapshot(tr("ui.scene_editor.532519968b5e"), before)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.11092555778e", name=Path(filename).name), 3000)

    def _selected_audio_instance(self) -> SceneInstance | None:
        if not self.selected: return None
        return next((x for x in self.project.instances if x.id == self.selected[0]), None)

    def _clear_audio_lipsync(self, instance: SceneInstance) -> None:
        track = instance.tracks.get("agiz")
        if track:
            for frame in instance.audio_lipsync_pose_frames:
                track.keys.pop(int(frame), None)
            for frame in instance.audio_lipsync_sprite_frames:
                track.sprite_keys.pop(int(frame), None)
        instance.audio_lipsync_pose_frames.clear()
        instance.audio_lipsync_sprite_frames.clear()

    def _refresh_audio_clip(self, instance: SceneInstance, *, rebake: bool = True) -> None:
        """Measure a clip, extend its project, and align generated mouth keys."""
        if not instance.audio_path or not Path(instance.audio_path).is_file():
            instance.audio_duration_sec = 0.0
            return
        instance.audio_duration_sec = max(0.0, audio_editor_duration(instance.audio_path)/1000.0)
        duration_frames = max(1, math.ceil(instance.audio_duration_sec*self.project.fps))
        self.main_window.ensure_scene_frame_count(instance.audio_start_frame+duration_frames)
        if not rebake:
            return
        character = self.characters.get(instance.character_folder)
        if not character or "agiz" not in character.parts:
            self._clear_audio_lipsync(instance)
            return
        self._clear_audio_lipsync(instance)
        try:
            rms = audio_rms_per_frame(instance.audio_path, self.project.fps)
        except (OSError, RuntimeError, ValueError, ImportError):
            return
        expected_frames = max(1, math.ceil(instance.audio_duration_sec*self.project.fps))
        rms = list(rms[:expected_frames])
        if len(rms) < expected_frames: rms.extend([0.0]*(expected_frames-len(rms)))
        start = max(0, instance.audio_start_frame)
        end = start+expected_frames-1
        track = instance.track("agiz")
        previous_sprite_keys = set(track.sprite_keys)
        bake_lipsync(instance, character, start, end, self.project.interpolation, rms, .025, .095)
        instance.audio_lipsync_pose_frames = list(range(start, end+1))
        instance.audio_lipsync_sprite_frames = sorted(set(track.sprite_keys)-previous_sprite_keys)
        self.main_window.ensure_scene_frame_count(end+1)

    def _move_audio_clip(self, instance_id: str, start_frame: int) -> None:
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        if not instance: return
        before = self.main_window.capture_scene_state()
        instance.audio_start_frame = max(0, int(start_frame))
        instance.audio_original_start_frame = instance.audio_start_frame
        self._refresh_audio_clip(instance)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._push_scene_snapshot(tr("ui.scene_editor.d0ffe32ee793"), before)

    def start_recording(self) -> None:
        if self._recording: return
        if self._external_recording:
            QMessageBox.information(self, tr("ui.scene_editor.46ff73ae4568"), tr("ui.scene_editor.1f56d2c1ee45"))
            return
        instance = self._selected_audio_instance()
        if not instance:
            QMessageBox.information(self, tr("ui.scene_editor.9cbbdbe4f6f9"), tr("ui.scene_editor.f651a94b2268"))
            return
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            QMessageBox.warning(self, tr("ui.scene_editor.39c3a78433ec"), tr("ui.scene_editor.9675088d7ae8"))
            return
        audio_format = QAudioFormat()
        audio_format.setSampleRate(44100); audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            QMessageBox.warning(self, tr("ui.scene_editor.0a422337db8d"),
                tr("ui.scene_editor.8fdf1711f17f"))
            return
        self._recording_before_state = self.main_window.capture_scene_state()
        self._recording_instance_id = instance.id
        self._recording_start_frame = self.main_window.current_frame
        self._recording_chunks.clear()
        try:
            self._audio_source = QAudioSource(device, audio_format, self)
            self._audio_input_device = self._audio_source.start()
        except (RuntimeError, OSError) as exc:
            if self._audio_source is not None:
                self._audio_source.stop()
                self._audio_source.deleteLater()
            self._audio_source = None
            self._audio_input_device = None
            self._recording_before_state = None
            QMessageBox.warning(self, tr("ui.scene_editor.6738217e0b80"), tr("ui.scene_editor.d648a3715826", exc=exc))
            return
        if self._audio_input_device is None or self._audio_source.error() != QAudio.Error.NoError:
            self._recording = False
            self._audio_source.stop(); self._audio_source.deleteLater()
            self._audio_source = None; self._audio_input_device = None
            self._recording_before_state = None
            QMessageBox.warning(self, tr("ui.scene_editor.6738217e0b80"), tr("ui.scene_editor.5e18d83eb8f0"))
            return
        self._recording = True
        self._audio_input_device.readyRead.connect(self._read_audio_input)
        self.main_window.ensure_scene_frame_count(
            self._recording_start_frame+max(1,self.project.fps*3))
        self._recording_started_playback = not self.main_window.play_timer.isActive()
        if self._recording_started_playback:
            self.main_window.toggle_play()
        self.record_btn.setEnabled(False); self.stop_record_btn.setEnabled(True)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.399c4499a963", _recording_start_frame=self._recording_start_frame), 0)

    def _read_audio_input(self) -> None:
        if self._audio_input_device is None: return
        data = bytes(self._audio_input_device.readAll())
        if data: self._recording_chunks.append(data)

    def stop_recording(self) -> None:
        if not self._recording: return
        self._read_audio_input()
        source = self._audio_source
        if source: source.stop()
        if self._recording_started_playback and self.main_window.play_timer.isActive():
            self.main_window.toggle_play()
        self._recording = False
        self.record_btn.setEnabled(True); self.stop_record_btn.setEnabled(False)
        self._audio_source = None; self._audio_input_device = None
        self._recording_started_playback = False
        raw = b"".join(self._recording_chunks)
        raw = raw[:len(raw)-(len(raw) % 2)]
        instance = next((x for x in self.project.instances if x.id == self._recording_instance_id), None)
        if not instance or not raw:
            if source: source.deleteLater()
            if self._recording_before_state is not None:
                base_count = self._recording_before_state[4]
                self.project.frame_count = base_count
                self.main_window.frame_count_box.blockSignals(True)
                self.main_window.frame_count_box.setValue(base_count)
                self.main_window.frame_count_box.blockSignals(False)
                self.main_window.set_frame(min(self.main_window.current_frame, base_count-1))
            QMessageBox.information(self, tr("ui.scene_editor.c70c7f5ae39b"), tr("ui.scene_editor.530fadc94590"))
            self._recording_before_state = None
            return
        root = Path(self.project.path).parent if self.project.path else self.library.root
        audio_dir = root / "audio_assets"; audio_dir.mkdir(parents=True, exist_ok=True)
        path = audio_dir / f"mic_{instance.id}_{time.time_ns()}.wav"
        try:
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(44100); wav.writeframes(raw)
        except OSError as exc:
            if source: source.deleteLater()
            if self._recording_before_state is not None:
                base_count = self._recording_before_state[4]
                self.project.frame_count = base_count
                self.main_window.frame_count_box.blockSignals(True)
                self.main_window.frame_count_box.setValue(base_count)
                self.main_window.frame_count_box.blockSignals(False)
                self.main_window.set_frame(min(self.main_window.current_frame, base_count-1))
            self._recording_before_state = None
            QMessageBox.critical(self, tr("ui.scene_editor.42effda446af"), str(exc)); return
        if source: source.deleteLater()
        self._clear_audio_lipsync(instance)
        instance.audio_path = str(path.resolve())
        instance.audio_start_frame = self._recording_start_frame
        instance.audio_original_path = instance.audio_path
        instance.audio_original_start_frame = instance.audio_start_frame
        instance.audio_duration_sec = len(raw)/(44100.0*2.0)
        if self._recording_before_state is not None:
            base_count = self._recording_before_state[4]
            self.project.frame_count = base_count
            self.main_window.frame_count_box.blockSignals(True)
            self.main_window.frame_count_box.setValue(base_count)
            self.main_window.frame_count_box.blockSignals(False)
        self._refresh_audio_clip(instance)
        self.main_window.set_frame(min(self.main_window.current_frame, self.project.frame_count-1))
        before = self._recording_before_state
        self._recording_before_state = None
        self._push_scene_snapshot(tr("ui.scene_editor.933f75e9a60c"), before)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        if self.main_window.play_timer.isActive(): self.sync_audio_to_frame(self.main_window.current_frame)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.66d8cff9e186", name=path.name), 4500)

    def _player_for(self, instance: SceneInstance) -> tuple[QMediaPlayer, QAudioOutput]:
        current = self._audio_players.get(instance.id)
        if current is None:
            output = QAudioOutput(self)
            output.setVolume(self._audio_volume); output.setMuted(self._audio_muted)
            player = QMediaPlayer(self); player.setAudioOutput(output)
            player.playbackStateChanged.connect(
                lambda state, object_id=instance.id: self._preview_playback_changed(object_id, state))
            current = (player, output, "")
        player, output, current_path = current
        if current_path != instance.audio_path:
            player.stop()
            player.setSource(QUrl.fromLocalFile(instance.audio_path))
            current = (player, output, instance.audio_path)
        self._audio_players[instance.id] = current
        return player, output

    def _preview_playback_changed(self, instance_id: str, state: QMediaPlayer.PlaybackState) -> None:
        if (self._audio_preview_id == instance_id
                and state != QMediaPlayer.PlaybackState.PlayingState):
            self._audio_preview_id = None
            self.listen_btn.setText(tr("ui.scene_editor.46a3fc312a6a"))

    def sync_audio_to_frame(self, frame: int) -> None:
        if self._recording or self._external_recording:
            self.stop_synced_audio(); return
        if not self.main_window.play_timer.isActive(): return
        valid_ids = {x.id for x in self.project.instances}
        for instance_id in list(self._audio_players):
            if instance_id not in valid_ids:
                player, output, _ = self._audio_players.pop(instance_id)
                player.stop(); player.deleteLater(); output.deleteLater()
        for instance in self.project.instances:
            if not instance.audio_path or not Path(instance.audio_path).is_file(): continue
            player, _ = self._player_for(instance)
            if frame < instance.audio_start_frame:
                if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState: player.stop()
                continue
            expected_ms = round((frame-instance.audio_start_frame)*1000/max(1, self.project.fps))
            duration = player.duration()
            if duration > 0 and expected_ms >= duration:
                if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState: player.stop()
                continue
            if player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                player.setPosition(expected_ms); player.play()
            elif abs(player.position()-expected_ms) > 80:
                player.setPosition(expected_ms)

    def stop_synced_audio(self) -> None:
        for player, _output, _path in self._audio_players.values(): player.stop()
        self._audio_preview_id = None
        self.listen_btn.setText(tr("ui.scene_editor.46a3fc312a6a"))

    def dispose_players(self, paths: set[str] | None = None) -> None:
        normalized={str(Path(path).resolve()) for path in paths} if paths else None
        for instance_id,(player,output,current_path) in list(self._audio_players.items()):
            if normalized is not None and current_path and str(Path(current_path).resolve()) not in normalized: continue
            try: player.stop(); player.setSource(QUrl()); player.deleteLater()
            except RuntimeError: pass
            try: output.deleteLater()
            except RuntimeError: pass
            self._audio_players.pop(instance_id,None)
        self._audio_preview_id=None

    def toggle_audio_preview(self) -> None:
        instance = self._selected_audio_instance()
        if not instance or not instance.audio_path or not Path(instance.audio_path).is_file():
            QMessageBox.information(self, tr("ui.scene_editor.1f60677bcb71"), tr("ui.scene_editor.72a509eb1876"))
            return
        player, _ = self._player_for(instance)
        if self._audio_preview_id == instance.id and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.stop(); self._audio_preview_id = None; self.listen_btn.setText(tr("ui.scene_editor.46a3fc312a6a"))
            return
        if self.main_window.play_timer.isActive(): self.main_window.toggle_play()
        player.setPosition(0); player.play()
        self._audio_preview_id = instance.id; self.listen_btn.setText(tr("ui.scene_editor.e099342d67df"))

    def _set_audio_volume(self, value: int) -> None:
        self._audio_volume = max(0, min(100, value))/100.0
        for _player, output, _path in self._audio_players.values(): output.setVolume(self._audio_volume)

    def _set_audio_muted(self, muted: bool) -> None:
        self._audio_muted = bool(muted)
        for _player, output, _path in self._audio_players.values(): output.setMuted(self._audio_muted)

    def edit_selected_audio(self) -> None:
        instance = self._selected_audio_instance()
        if not instance or not instance.audio_path or not Path(instance.audio_path).is_file():
            QMessageBox.information(self, tr("ui.scene_editor.1f60677bcb71"), tr("ui.scene_editor.a57e85a3c765"))
            return
        old_audio_path=instance.audio_path
        source = instance.audio_original_path or instance.audio_path
        original_available = bool(source and Path(source).is_file())
        if not original_available:
            source = instance.audio_path
        base_start_frame = (instance.audio_original_start_frame if original_available
                            else instance.audio_start_frame)
        try:
            dialog = AudioEditorDialog(source, self)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            QMessageBox.critical(self, tr("ui.scene_editor.f4b2008519b0"), str(exc)); return
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        before = self.main_window.capture_scene_state()
        if dialog.reset_requested:
            instance.audio_path = source
            instance.audio_start_frame = base_start_frame
        else:
            values = dialog.values()
            if values["trim_start_ms"]+values["trim_end_ms"] >= audio_editor_duration(source):
                QMessageBox.warning(self, tr("ui.scene_editor.147f12fb6f4a"), tr("ui.scene_editor.0a6e6915871e")); return
            root = Path(self.project.path).parent if self.project.path else self.library.root
            destination = root / "audio_assets" / f"processed_{instance.id}_{time.time_ns()}.wav"
            try:
                process_audio_file(source, destination, **values)
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                QMessageBox.critical(self, tr("ui.scene_editor.7e0536a6b5b6"), str(exc)); return
            instance.audio_path = str(destination.resolve())
            trim_frames = round(values["trim_start_ms"]*self.project.fps/1000)
            instance.audio_start_frame = base_start_frame + trim_frames
        try:
            self._refresh_audio_clip(instance)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            QMessageBox.warning(self, tr("ui.scene_editor.8007522de9d7"), str(exc))
        self._push_scene_snapshot(tr("ui.scene_editor.c764611ce746"), before)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.stop_synced_audio()
        self._audio_preview_id = None
        self.main_window.episode_studio.remove_generated_audio_if_unused(old_audio_path)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.414a281b7cba"), 4000)

    def open_baker(self) -> None:
        instance, character, _part = self._active()
        if not instance or not character:
            QMessageBox.information(self, tr("ui.scene_editor.db7f19042c51"), tr("ui.scene_editor.a60ba8c26618"))
            return
        if instance.audio_path and Path(instance.audio_path).is_file() and instance.audio_duration_sec <= 0:
            self._refresh_audio_clip(instance, rebake=False)
        audio_end = min(35999, instance.audio_start_frame+max(1, math.ceil(instance.audio_duration_sec*self.project.fps))-1)
        dialog = AnimationBakerDialog(character, self.main_window.current_frame,
            min(self.project.frame_count-1, self.main_window.current_frame+max(24, self.project.fps*2)),
            self.project.fps, instance.audio_path, self,
            audio_range=(instance.audio_start_frame, audio_end) if instance.audio_path else None)
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        values = dialog.values()
        if values["mode"] == "lipsync":
            values["start"] = instance.audio_start_frame
            values["end"] = audio_end
        if values["end"] < values["start"] or (values["mode"] != "lipsync" and values["end"] == values["start"]):
            QMessageBox.warning(self, tr("ui.scene_editor.cbd86dd2a365"), tr("ui.scene_editor.b5392e1bb5e3"))
            return
        if values["low"] >= values["high"]:
            QMessageBox.warning(self, tr("ui.scene_editor.bbc2f63e3aa6"), tr("ui.scene_editor.e595f60b6bfe"))
            return
        before = (copy.deepcopy(instance.tracks), list(instance.audio_lipsync_pose_frames),
                  list(instance.audio_lipsync_sprite_frames))
        try:
            mode = values["mode"]
            if mode in {"walk", "run", "waddle", "idle", "nod_yes", "nod_no", "angry"}:
                touched = bake_transform_cycle(instance, character, values["start"], values["end"],
                    self.project.interpolation, mode, values["period"], values["step_width"],
                    values["in_place"], values["amplitude"], values["angry_eye"], values["angry_mouth"],
                    values["angry_right_eye"], knee_ratio=values["knee_ratio"],
                    depth_scale=values["depth_scale"], bounce_height=values["bounce_height"],
                    shake_frequency=values["shake_frequency"])
            elif mode == "blink":
                touched = bake_blinks(instance, character, values["start"], values["end"], self.project.fps,
                                      values["left_closed"], values["right_closed"])
                if not touched: raise ValueError(tr("ui.scene_editor.426ee863bcdc"))
            else:
                if not instance.audio_path or not Path(instance.audio_path).is_file():
                    raise ValueError(tr("ui.scene_editor.accf8dcb701c"))
                audio_values = audio_rms_per_frame(instance.audio_path, self.project.fps)
                offset = instance.audio_start_frame
                rms = []
                for frame in range(values["start"], values["end"]+1):
                    audio_frame = frame-offset
                    rms.append(audio_values[audio_frame] if 0 <= audio_frame < len(audio_values) else 0.0)
                touched = bake_lipsync(instance, character, values["start"], values["end"],
                    self.project.interpolation, rms, values["low"], values["high"],
                    values["silent"], values["middle"], values["loud"])
                instance.audio_lipsync_pose_frames = list(range(values["start"], values["end"]+1))
                mouth_track = instance.track("agiz")
                instance.audio_lipsync_sprite_frames = sorted(
                    frame for frame in mouth_track.sprite_keys if values["start"] <= frame <= values["end"]+1)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            instance.tracks = copy.deepcopy(before[0])
            instance.audio_lipsync_pose_frames = list(before[1])
            instance.audio_lipsync_sprite_frames = list(before[2])
            QMessageBox.critical(self, tr("ui.scene_editor.6010e1874d6e"), str(exc)); return
        after = (copy.deepcopy(instance.tracks), list(instance.audio_lipsync_pose_frames),
                 list(instance.audio_lipsync_sprite_frames))
        self.main_window.push_snapshot(tr("ui.scene_editor.af1509a79e6a"),
            lambda state, i=instance.id: self._restore_baker_state(i, state), before, after)
        self.sync_scene()
        slot = self.selected[1] if self.selected and self.selected[0] == instance.id else "govde"
        self.canvas.select_part(instance.id, slot)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.8709c94fd239", value0=len(touched)), 5000)

    def _restore_scene_object(self, object_id: str, snapshot: SceneObject) -> None:
        for index, obj in enumerate(self.project.scene_objects):
            if obj.id == object_id:
                self.project.scene_objects[index] = copy.deepcopy(snapshot)
                self.sync_scene()
                self.canvas.select_part(object_id, "prop")
                return

    def _begin_transform_gesture(self, instance_id: str, slot: str) -> None:
        track = self._track_by_key(instance_id, slot)
        if track: self._gesture_before = (instance_id, slot, copy.deepcopy(track))

    def _finish_transform_gesture(self, instance_id: str, slot: str) -> None:
        gesture = self._gesture_before
        self._gesture_before = None
        if not gesture or gesture[:2] != (instance_id, slot): return
        before = gesture[2]
        after = self._track_by_key(instance_id, slot)
        if not after: return
        self.main_window.push_snapshot(tr("ui.scene_editor.0acfafb3e9d7"), lambda state, i=instance_id, s=slot: self._restore_track(i, s, state),
                                       before, copy.deepcopy(after))

    def _selection_cleared(self) -> None:
        self.selected = None
        self._building_hierarchy = True
        self.hierarchy.clearSelection(); self.hierarchy.setCurrentItem(None)
        self._building_hierarchy = False
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, None)
        self._sync_inspector()
        self.main_window.episode_studio.mark_preview_dirty()

    def _delete_requested(self) -> None:
        if not self.selected: return
        if self.selected[1] == "prop": self.remove_selected_character()
        else: self.delete_keyframe()

    def _push_scene_snapshot(self, label: str, before, merge_key: str = "") -> None:
        self.main_window.push_snapshot(label, self.main_window.apply_scene_state,
                                       before, self.main_window.capture_scene_state(), merge_key=merge_key)

    def _make_tree_item(self, label: str, kind: str, object_id: str, slot: str = "",
                        visible: bool = True, locked: bool = False) -> QTreeWidgetItem:
        item = QTreeWidgetItem([label, "", ""])
        item.setData(0, Qt.ItemDataRole.UserRole, kind)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, object_id)
        item.setData(0, Qt.ItemDataRole.UserRole + 2, slot)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        item.setCheckState(1, Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)
        item.setCheckState(2, Qt.CheckState.Checked if locked else Qt.CheckState.Unchecked)
        return item

    def retranslate_ui(self) -> None:
        self.hierarchy.setHeaderLabels([tr("scene.layer_header"), tr("scene.visibility_header"), tr("scene.lock_header")])
        self._rebuild_hierarchy()
        self._sync_inspector()
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.canvas.viewport().update()

    def _rebuild_hierarchy(self) -> None:
        self._building_hierarchy = True
        self.hierarchy.clear()
        valid_ids = {x.id for x in self.project.instances} | {x.id for x in self.project.scene_objects}
        order = [x for x in self.project.layer_order if x in valid_ids]
        order.extend(x.id for x in self.project.instances + self.project.scene_objects if x.id not in order)
        self.project.layer_order = order
        instances = {x.id: x for x in self.project.instances}
        objects = {x.id: x for x in self.project.scene_objects}
        for layer_id in order:
            if layer_id in objects:
                obj = objects[layer_id]
                label = tr("scene.layer_background", name=obj.name) if obj.kind == "background" else tr("scene.layer_prop", name=obj.name)
                self.hierarchy.addTopLevelItem(self._make_tree_item(label, "object", obj.id, "", obj.visible, obj.locked))
                continue
            instance = instances.get(layer_id)
            if not instance: continue
            group = self._make_tree_item(tr("scene.layer_character", name=instance.name), "character", instance.id, "",
                                         instance.visible, instance.locked)
            self.hierarchy.addTopLevelItem(group)
            character = self.characters.get(instance.character_folder)
            if character:
                children: dict[str | None, list[str]] = {}
                for slot, parent in character.parent_map().items(): children.setdefault(parent, []).append(slot)
                def add_part(parent_item: QTreeWidgetItem, parent_slot: str | None) -> None:
                    slots = children.get(parent_slot, [])
                    slots.sort(key=lambda s: instance.part_z.get(s, character.parts[s].z_index), reverse=True)
                    for slot in slots:
                        part = character.parts[slot]
                        child = self._make_tree_item(slot_label(slot), "part", instance.id, slot,
                            part.visible and instance.part_visibility.get(slot, True), instance.part_locks.get(slot, False))
                        parent_item.addChild(child)
                        add_part(child, slot)
                add_part(group, None)
            group.setExpanded(False)
        self.hierarchy.expandToDepth(1)
        self._building_hierarchy = False

    def _hierarchy_selection_changed(self) -> None:
        if self._building_hierarchy: return
        item = self.hierarchy.currentItem()
        if not item: return
        kind = item.data(0, Qt.ItemDataRole.UserRole)
        object_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        slot = item.data(0, Qt.ItemDataRole.UserRole + 2)
        if kind == "character": slot = "govde"
        elif kind == "object": slot = "prop"
        if kind in {"character", "part", "object"}:
            self.selected = (object_id, slot)
            self._selecting_from_hierarchy = True
            self.canvas.select_part(object_id, slot)
            self._selecting_from_hierarchy = False

    def _hierarchy_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._building_hierarchy or column not in (1, 2): return
        before = self.main_window.capture_scene_state()
        kind = item.data(0, Qt.ItemDataRole.UserRole)
        object_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        slot = item.data(0, Qt.ItemDataRole.UserRole + 2)
        checked = item.checkState(column) == Qt.CheckState.Checked
        if kind == "object":
            obj = self._find_object(object_id)
            if not obj: return
            if column == 1: obj.visible = checked
            else: obj.locked = checked
            if column == 1: self.canvas.set_layer_visibility(object_id, checked)
            else: self.canvas.set_layer_locked(object_id, checked)
        elif kind == "character":
            instance = next((x for x in self.project.instances if x.id == object_id), None)
            if not instance: return
            if column == 1: instance.visible = checked
            else: instance.locked = checked
            if column == 1: self.canvas.set_layer_visibility(object_id, checked)
            else: self.canvas.set_layer_locked(object_id, checked)
        elif kind == "part":
            instance = next((x for x in self.project.instances if x.id == object_id), None)
            character = self.characters.get(instance.character_folder) if instance else None
            if not instance or not character: return
            if column == 1:
                instance.part_visibility[slot] = checked
                self.canvas.set_layer_visibility(object_id, checked, slot)
            else:
                instance.part_locks[slot] = checked
                self.canvas.set_layer_locked(object_id, checked, slot)
        self.canvas.viewport().update()
        self._sync_inspector()
        self._push_scene_snapshot(tr("ui.scene_editor.0896d0f0af0d"), before)

    def _top_item_for_selection(self) -> QTreeWidgetItem | None:
        item = self.hierarchy.currentItem()
        while item and item.parent(): item = item.parent()
        return item

    def move_selected_layer(self, direction: int) -> None:
        selected_item = self.hierarchy.currentItem()
        if selected_item and selected_item.data(0, Qt.ItemDataRole.UserRole) == "part":
            instance_id = selected_item.data(0, Qt.ItemDataRole.UserRole + 1)
            instance = next((x for x in self.project.instances if x.id == instance_id), None)
            if not instance: return
            selected_slot = selected_item.data(0, Qt.ItemDataRole.UserRole + 2)
            before = copy.deepcopy(instance.part_z)
            character = self.characters.get(instance.character_folder)
            current_z = instance.part_z.get(selected_slot, character.parts[selected_slot].z_index if character else 0)
            value = max(-100, min(100, current_z-direction))
            if value == current_z: return
            instance.part_z[selected_slot] = value
            self.canvas.set_part_z(instance_id, selected_slot, value)
            self._rebuild_hierarchy()
            self.hierarchy.setCurrentItem(self._tree_part_item(instance_id, selected_slot))
            after = copy.deepcopy(instance.part_z)
            self.main_window.push_snapshot(tr("ui.scene_editor.3e6c0b4e34e9"),
                lambda state, i=instance_id: self._restore_part_z(i, state), before, after)
            return
        item = self._top_item_for_selection()
        if not item: return
        layer_id = item.data(0, Qt.ItemDataRole.UserRole + 1)
        before = list(self.project.layer_order)
        try: index = self.project.layer_order.index(layer_id)
        except ValueError: return
        target = max(0, min(len(self.project.layer_order)-1, index+direction))
        if target == index: return
        order = self.project.layer_order
        order[index], order[target] = order[target], order[index]
        self.canvas.set_layer_order(order)
        self._rebuild_hierarchy()
        self.hierarchy.setCurrentItem(self.hierarchy.topLevelItem(target))
        self.main_window.push_snapshot(tr("ui.scene_editor.9595315b993e"), self._restore_layer_order,
                                       before, list(self.project.layer_order))

    def _restore_part_z(self, instance_id: str, values: dict[str, int]) -> None:
        instance = next((x for x in self.project.instances if x.id == instance_id), None)
        if not instance: return
        instance.part_z = dict(values)
        self.sync_scene()

    def _restore_layer_order(self, order: list[str]) -> None:
        self.project.layer_order = list(order)
        self.canvas.set_layer_order(self.project.layer_order)
        self._rebuild_hierarchy()

    def _tree_part_item(self, instance_id: str, slot: str) -> QTreeWidgetItem | None:
        for root_index in range(self.hierarchy.topLevelItemCount()):
            root = self.hierarchy.topLevelItem(root_index)
            for item in self._walk_tree(root):
                if item.data(0, Qt.ItemDataRole.UserRole + 1) == instance_id and item.data(0, Qt.ItemDataRole.UserRole + 2) == slot:
                    return item
        return None

    @staticmethod
    def _walk_tree(item: QTreeWidgetItem):
        yield item
        for index in range(item.childCount()):
            yield from SceneAnimationWidget._walk_tree(item.child(index))

    def add_scene_image(self, kind: str) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, tr("ui.scene_editor.d216c31ba1bd"), str(self.library.root), tr("ui.scene_editor.6352518b363d"))
        if not filename: return
        path = Path(filename)
        from PyQt6.QtGui import QPixmap
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            QMessageBox.warning(self, tr("ui.scene_editor.82eaedabe11e"), tr("ui.scene_editor.ce724d73972a"))
            return
        before = self.main_window.capture_scene_state()
        obj = SceneObject(path.stem, str(path.resolve()), kind=kind, locked=(kind == "background"))
        pose = obj.track.base
        if kind == "background":
            scale = min(1280/max(1, pixmap.width()), 800/max(1, pixmap.height()))
            pose.x, pose.y, pose.scale_x, pose.scale_y = -pixmap.width()*scale/2, -pixmap.height()*scale/2, scale, scale
            obj.fit = True
            self.project.scene_objects.append(obj)
        else:
            pose.x, pose.y = -pixmap.width()/2, -pixmap.height()/2
            self.project.scene_objects.append(obj)
            self.project.layer_order.insert(0, obj.id)
        if kind == "background" and obj.id not in self.project.layer_order:
            self.project.layer_order.append(obj.id)
        self.selected = (obj.id, "prop")
        self.sync_scene()
        self.canvas.select_part(obj.id, "prop")
        self._push_scene_snapshot(tr("ui.scene_editor.c1ae98899952"), before)

    def fit_selected_background(self) -> None:
        obj = self._find_object()
        if not obj or obj.kind != "background": return
        from PyQt6.QtGui import QPixmap
        pixmap = QPixmap(obj.path)
        if pixmap.isNull(): return
        before = copy.deepcopy(obj)
        scale = min(1280/max(1, pixmap.width()), 800/max(1, pixmap.height()))
        obj.fit = True
        current = self.main_window.current_frame
        pose = obj.track.evaluate(current, self.project.interpolation)
        pose.x, pose.y = -pixmap.width()*scale/2, -pixmap.height()*scale/2
        pose.scale_x = pose.scale_y = scale
        obj.track.set_key(current, pose)
        self.sync_scene()
        self.canvas.select_part(obj.id, "prop")
        self.main_window.push_snapshot(tr("ui.scene_editor.ce45ace6ccda"),
            lambda state, i=obj.id: self._restore_scene_object(i, state), before, copy.deepcopy(obj))

    def _set_scene_white(self, enabled: bool) -> None:
        obj = self._find_object()
        if not obj: return
        before = self.main_window.capture_scene_state()
        obj.white_background = enabled
        self.sync_scene()
        self.canvas.select_part(obj.id, "prop")
        self._push_scene_snapshot(tr("history.white_background_filter"), before)

    def _set_scene_tolerance(self, value: int) -> None:
        obj = self._find_object()
        if not obj: return
        before = self.main_window.capture_scene_state()
        obj.tolerance = value
        self.sync_scene()
        self.canvas.select_part(obj.id, "prop")
        self._push_scene_snapshot(tr("ui.scene_editor.28330d99a284"), before, f"scene:{obj.id}:tolerance")

    def set_library_data(self, characters: dict[str, CharacterDefinition], errors: list[str]) -> None:
        self.characters = characters
        self._migrate_legacy_eye_tracks()
        self.library_path_label.setText(str(self.library.characters_dir))
        self.library_list.clear()
        for folder, character in sorted(characters.items(), key=lambda item: item[1].name.casefold()):
            row = QListWidgetItem(character.name); row.setData(Qt.ItemDataRole.UserRole, folder)
            self.library_list.addItem(row)
        if errors:
            self.scene_info.setText(tr("ui.scene_editor.1ea4ab0f4165", value0=len(errors)))
        self.sync_scene()

    def _migrate_legacy_eye_tracks(self) -> None:
        for instance in self.project.instances:
            old = instance.tracks.pop("goz", None)
            character = self.characters.get(instance.character_folder)
            if old is None or character is None: continue
            left = copy.deepcopy(old)
            right = copy.deepcopy(old)
            offset = character.parts["sag_goz"].x-character.parts["sol_goz"].x
            right.base.x += offset
            for pose in right.keys.values(): pose.x += offset
            instance.tracks.setdefault("sol_goz", left)
            instance.tracks.setdefault("sag_goz", right)

    def sync_scene(self) -> None:
        for instance in self.project.instances:
            if instance.audio_path and Path(instance.audio_path).is_file() and instance.audio_duration_sec <= 0:
                try:
                    self._refresh_audio_clip(instance, rebake=True)
                except (OSError, RuntimeError, ValueError, ImportError):
                    pass
        valid = {x.id for x in self.project.instances} | {x.id for x in self.project.scene_objects}
        self.project.layer_order = [x for x in self.project.layer_order if x in valid]
        self.project.layer_order.extend(x for x in [i.id for i in self.project.instances] + [o.id for o in self.project.scene_objects] if x not in self.project.layer_order)
        self.canvas.set_instances(self.project.instances, self.characters, self.main_window.current_frame,
                                  self.project.interpolation, self.project.onion_skin,
                                  self.project.loop, self.project.frame_count,
                                  self.project.scene_objects, self.project.layer_order)
        self._rebuild_hierarchy()
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        if self.selected and self.selected[1] == "prop" and not self._find_object(self.selected[0]): self.selected = None
        elif self.selected and self.selected[1] != "prop" and not any(i.id == self.selected[0] for i in self.project.instances): self.selected = None
        self._sync_inspector()

    def add_selected_character(self) -> None:
        row = self.library_list.currentItem()
        if not row: return
        folder = row.data(Qt.ItemDataRole.UserRole); character = self.characters.get(folder)
        if not character: return
        before_state = self.main_window.capture_scene_state()
        index = len(self.project.instances)
        instance = SceneInstance(folder, character.name, x=(index % 5 - 2)*145, y=(index // 5)*30)
        for slot, part in character.parts.items():
            instance.tracks[slot] = AnimationTrack(Pose(part.x, part.y, part.rotation, part.active_variant,
                                                        part.scale_x, part.scale_y, part.flip_x))
        self.project.instances.append(instance)
        self.project.layer_order.insert(0, instance.id)
        self.selected = (instance.id, "govde")
        self.sync_scene()
        self.canvas.select_part(instance.id, "govde")
        self._push_scene_snapshot(tr("history.add_scene_character"), before_state)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.140339050eb9", name=character.name), 2500)

    def flip_selected_character(self) -> None:
        if not self.selected: return
        instance = next((item for item in self.project.instances if item.id == self.selected[0]), None)
        if not instance: return
        before = self.main_window.capture_scene_state()
        root_track=instance.track("__root__")
        pose=root_track.evaluate(self.main_window.current_frame,self.project.interpolation)
        pose.flip_x=not pose.flip_x
        root_track.set_key(self.main_window.current_frame,pose)
        self.sync_scene()
        self._push_scene_snapshot(tr("ui.scene_editor.70abf36084b1"), before)

    def attach_selected_prop(self) -> None:
        obj = self._find_object()
        if not obj or obj.kind != "prop":
            QMessageBox.information(self, tr("ui.scene_editor.c84a40172a79"), tr("ui.scene_editor.c46a45d04ef8"))
            return
        if not self.project.instances:
            QMessageBox.information(self, tr("ui.scene_editor.0996f3fbed5e"), tr("ui.scene_editor.75185d8965cf"))
            return
        actors = [x for x in self.project.instances]
        labels = [x.name for x in actors]
        choice, accepted = QInputDialog.getItem(self, tr("ui.scene_editor.652b55e0b845"), tr("ui.scene_editor.271b27d9f8f7"), labels, 0, False)
        if not accepted: return
        actor = actors[labels.index(choice)]
        slots = [(slot_label("sag_el"), "sag_el"), (slot_label("sol_el"), "sol_el"), (slot_label("kafa"), "kafa")]
        slot_label_choice, accepted = QInputDialog.getItem(self, tr("ui.scene_editor.652b55e0b845"), tr("ui.scene_editor.982c21ad540d"), [x[0] for x in slots], 0, False)
        if not accepted: return
        slot = slots[[x[0] for x in slots].index(slot_label_choice)][1]
        prop_item = self.canvas.items_by_key.get((obj.id, "prop"))
        socket_item = self.canvas.items_by_key.get((actor.id, slot))
        if prop_item is None or socket_item is None: return
        before = self.main_window.capture_scene_state()
        origin_scene = prop_item.mapToScene(QPointF(0, 0))
        origin_local = socket_item.mapFromScene(origin_scene)
        current_pose=obj.track.evaluate(self.main_window.current_frame,self.project.interpolation)
        dx, dy = origin_local.x()-current_pose.x, origin_local.y()-current_pose.y
        obj.track.base.x += dx; obj.track.base.y += dy
        for pose in obj.track.keys.values(): pose.x += dx; pose.y += dy
        obj.attached_instance_id = actor.id; obj.attached_slot = slot
        self.sync_scene()
        self._push_scene_snapshot(tr("ui.scene_editor.68899c7583dd"), before)
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.635afe027eac", name=obj.name, value1=actor.name, value2=slot_label(slot)), 4000)

    def remove_selected_character(self) -> None:
        if not self.selected: return
        before_state = self.main_window.capture_scene_state()
        obj = self._find_object()
        if obj:
            self.project.scene_objects = [x for x in self.project.scene_objects if x.id != obj.id]
            self.project.layer_order = [x for x in self.project.layer_order if x != obj.id]
            self.selected = None; self.sync_scene(); self._push_scene_snapshot(tr("history.delete_scene_prop"), before_state); return
        instance = next((x for x in self.project.instances if x.id == self.selected[0]), None)
        if not instance: return
        self.project.instances = [x for x in self.project.instances if x.id != instance.id]
        self.project.layer_order = [x for x in self.project.layer_order if x != instance.id]
        self.selected = None; self.sync_scene()
        self._push_scene_snapshot(tr("history.delete_scene_character"), before_state)

    def _part_selected(self, instance_id: str, slot: str) -> None:
        if instance_id == "workshop": return
        self.selected = (instance_id, slot)
        self.main_window.episode_studio.mark_preview_dirty()
        self._sync_inspector()
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        if self._selecting_from_hierarchy: return
        self._building_hierarchy = True
        for item in self.hierarchy.findItems("*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive, 0):
            if item.data(0, Qt.ItemDataRole.UserRole + 1) == instance_id and (slot == "prop" or item.data(0, Qt.ItemDataRole.UserRole + 2) == slot):
                self.hierarchy.setCurrentItem(item); break
        self._building_hierarchy = False

    def _active(self):
        if not self.selected: return None, None, None
        obj = self._find_object()
        if obj and self.selected[1] == "prop": return None, None, None
        instance = next((x for x in self.project.instances if x.id == self.selected[0]), None)
        character = self.characters.get(instance.character_folder) if instance else None
        if not instance or not character: return None, None, None
        return instance, character, character.parts[self.selected[1]]

    def _sync_inspector(self) -> None:
        instance, character, part = self._active()
        obj = self._find_object()
        is_object = bool(obj and self.selected and self.selected[1] == "prop")
        has_part = bool(part) or is_object
        instance_for_lock = next((x for x in self.project.instances if self.selected and x.id == self.selected[0]), None)
        locked = obj.locked if is_object else bool(instance_for_lock and
            (instance_for_lock.locked or instance_for_lock.part_locks.get(self.selected[1], False)))
        for widget in (self.pos_x, self.pos_y, self.rotation, self.rotate_l, self.rotate_r,
                       self.scale_x_box, self.scale_y_box, self.key_btn, self.delete_key_btn, self.auto_key_check):
            widget.setEnabled(has_part and not locked)
        self.white_check.setEnabled(is_object); self.white_tolerance.setEnabled(is_object)
        self.fit_background_btn.setEnabled(bool(is_object and obj.kind == "background"))
        active_track = self._track_for_selection() if has_part else None
        self.delete_key_btn.setEnabled(bool(not locked and active_track and
            (self.main_window.current_frame in active_track.keys or self.main_window.current_frame in active_track.sprite_keys)))
        if not has_part:
            self.selected_label.setText(tr("ui.scene_editor.9f812e1fbedb"))
            self.white_check.blockSignals(True); self.white_check.setChecked(False); self.white_check.blockSignals(False)
            self._clear_variants(); return
        if is_object:
            track = obj.track
            pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
            for box, value in ((self.pos_x, pose.x), (self.pos_y, pose.y), (self.rotation, pose.rotation),
                               (self.scale_x_box, pose.scale_x), (self.scale_y_box, pose.scale_y)):
                box.blockSignals(True); box.setValue(value); box.blockSignals(False)
            object_kind = tr("scene.background") if obj.kind == "background" else tr("scene.prop")
            self.selected_label.setText(tr("ui.scene_editor.9846074689db", name=obj.name, value1=object_kind))
            self.white_check.blockSignals(True); self.white_check.setChecked(obj.white_background); self.white_check.blockSignals(False)
            self.white_tolerance.blockSignals(True); self.white_tolerance.setValue(obj.tolerance); self.white_tolerance.blockSignals(False)
            self._clear_variants()
            return
        slot = self.selected[1]; track = instance.track(slot)
        pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        parent_slot = character.parent_map().get(slot)
        self.selected_label.setText(tr("ui.scene_editor.9b4678d5d0f7", name=instance.name, value1=slot_label(slot), value2=slot_label(parent_slot) if parent_slot else tr("scene.root")))
        for box, value in ((self.pos_x, pose.x), (self.pos_y, pose.y), (self.rotation, pose.rotation),
                           (self.scale_x_box, pose.scale_x), (self.scale_y_box, pose.scale_y)):
            box.blockSignals(True); box.setValue(value); box.blockSignals(False)
        self.white_check.blockSignals(True); self.white_check.setChecked(False); self.white_check.blockSignals(False)
        self.white_tolerance.blockSignals(True); self.white_tolerance.setValue(32); self.white_tolerance.blockSignals(False)
        self._build_variant_buttons(part, pose.variant)

    def _clear_variants(self) -> None:
        while self.variants_grid.count():
            item = self.variants_grid.takeAt(0)
            if item.widget(): item.widget().deleteLater()

    def _build_variant_buttons(self, part, active_name: str) -> None:
        self._clear_variants()
        variants = part.variants
        if not variants:
            label = QLabel(tr("ui.scene_editor.570d5c2a7235")); label.setWordWrap(True); label.setStyleSheet("color:#8f98a8;font-size:10px")
            self.variants_grid.addWidget(label, 0, 0); return
        for index, variant in enumerate(variants):
            button = QPushButton(variant.name)
            button.setCheckable(True); button.setChecked(variant.name == active_name)
            pixmap = pixmap_for(part, variant.name)
            if not pixmap.isNull():
                button.setIcon(QIcon(pixmap.scaled(62, 43, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))
                button.setIconSize(QSize(62, 42))
            button.setToolTip(tr("ui.scene_editor.02179f887c9a", name=variant.name, value1=Path(variant.path).name))
            button.clicked.connect(lambda checked=False, name=variant.name: self._change_variant(name))
            self.variants_grid.addWidget(button, index//2, index%2)

    def _change_variant(self, name: str) -> None:
        instance, character, part = self._active()
        if not part or not part.variant(name): return
        slot = self.selected[1]; track = instance.track(slot); before = copy.deepcopy(track)
        pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        pose.variant = name
        if self.auto_key or self.main_window.current_frame in track.sprite_keys:
            track.set_sprite_key(self.main_window.current_frame, name)
        else:
            track.base.variant = name
        self.canvas.set_active_pose(instance.id, self.selected[1], pose)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._build_variant_buttons(part, name)
        self.main_window.push_snapshot(tr("ui.scene_editor.2254c35ac735"),
            lambda state, i=instance.id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track))

    def _context_variant(self, instance_id: str, slot: str, name: str) -> None:
        instance = next((i for i in self.project.instances if i.id == instance_id), None)
        character = self.characters.get(instance.character_folder) if instance else None
        if not instance or not character or not character.parts[slot].variant(name): return
        self.selected = (instance_id, slot)
        track = instance.track(slot); before = copy.deepcopy(track)
        pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        pose.variant = name
        track.set_sprite_key(self.main_window.current_frame, name)
        self.canvas.set_active_pose(instance_id, slot, pose)
        self.canvas.select_part(instance_id, slot)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._sync_inspector()
        self.main_window.push_snapshot(tr("ui.scene_editor.2254c35ac735"),
            lambda state, i=instance_id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track))

    def _context_flip(self, instance_id: str, slot: str) -> None:
        obj = self._find_object(instance_id) if slot == "prop" else None
        if obj:
            self.selected = (instance_id, slot)
            track = obj.track; before = copy.deepcopy(track); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
            pose.flip_x = not pose.flip_x
            if self.auto_key or self.main_window.current_frame in track.keys:
                track.set_key(self.main_window.current_frame, pose)
            else: track.base.flip_x = pose.flip_x
            self.canvas.set_active_pose(instance_id, slot, pose); self.canvas.select_part(instance_id, slot)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self._sync_inspector()
            self.main_window.push_snapshot(tr("ui.scene_editor.8db9857f8c2b"), lambda state, i=instance_id: self._restore_track(i, "prop", state), before, copy.deepcopy(track)); return
        instance = next((i for i in self.project.instances if i.id == instance_id), None)
        if not instance: return
        self.selected = (instance_id, slot)
        track = instance.track(slot); before = copy.deepcopy(track); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        pose.flip_x = not pose.flip_x
        if self.auto_key or self.main_window.current_frame in track.keys:
            track.set_key(self.main_window.current_frame, pose)
        else: track.base.flip_x = pose.flip_x
        self.canvas.set_active_pose(instance_id, slot, pose); self.canvas.select_part(instance_id, slot)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._sync_inspector()
        self.main_window.push_snapshot(tr("ui.scene_editor.8db9857f8c2b"), lambda state, i=instance_id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track))

    def _context_reset_scale(self, instance_id: str, slot: str) -> None:
        obj = self._find_object(instance_id) if slot == "prop" else None
        if obj:
            self.selected = (instance_id, slot)
            track = obj.track; before = copy.deepcopy(track); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
            pose.scale_x = pose.scale_y = 1.0
            if self.auto_key or self.main_window.current_frame in track.keys: track.set_key(self.main_window.current_frame, pose)
            else: track.base.scale_x = track.base.scale_y = 1.0
            self.canvas.set_active_pose(instance_id, slot, pose); self.canvas.select_part(instance_id, slot)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self._sync_inspector()
            self.main_window.push_snapshot(tr("ui.scene_editor.71e187f0b422"), lambda state, i=instance_id: self._restore_track(i, "prop", state), before, copy.deepcopy(track)); return
        instance = next((i for i in self.project.instances if i.id == instance_id), None)
        if not instance: return
        self.selected = (instance_id, slot)
        track = instance.track(slot); before = copy.deepcopy(track); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        pose.scale_x = pose.scale_y = 1.0
        if self.auto_key or self.main_window.current_frame in track.keys:
            track.set_key(self.main_window.current_frame, pose)
        else:
            track.base.scale_x = track.base.scale_y = 1.0
        self.canvas.set_active_pose(instance_id, slot, pose); self.canvas.select_part(instance_id, slot)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._sync_inspector()
        self.main_window.push_snapshot(tr("ui.scene_editor.71e187f0b422"), lambda state, i=instance_id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track))

    def _part_transform_changed(self, instance_id: str, slot: str, x: float, y: float, rotation: float,
                                scale_x: float, scale_y: float, flip_x: bool) -> None:
        obj = self._find_object(instance_id) if slot == "prop" else None
        if obj:
            track = obj.track; pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
            pose.x, pose.y, pose.rotation = x, y, rotation
            pose.scale_x, pose.scale_y, pose.flip_x = scale_x, scale_y, flip_x
            if self.auto_key or self.main_window.current_frame in track.keys: track.set_key(self.main_window.current_frame, pose)
            else: track.base = pose.copy()
            if self.selected == (instance_id, slot):
                for box, value in ((self.pos_x, x), (self.pos_y, y), (self.rotation, rotation),
                                   (self.scale_x_box, scale_x), (self.scale_y_box, scale_y)):
                    box.blockSignals(True); box.setValue(value); box.blockSignals(False)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self.main_window.episode_studio.mark_preview_dirty()
            return
        instance = next((i for i in self.project.instances if i.id == instance_id), None)
        if not instance: return
        track = instance.track(slot); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        pose.x, pose.y, pose.rotation = x, y, rotation
        pose.scale_x, pose.scale_y, pose.flip_x = scale_x, scale_y, flip_x
        if self.auto_key or self.main_window.current_frame in track.keys:
            track.set_key(self.main_window.current_frame, pose)
        else:
            track.base = pose.copy()
        if self.selected == (instance_id, slot):
            self.pos_x.blockSignals(True); self.pos_x.setValue(x); self.pos_x.blockSignals(False)
            self.pos_y.blockSignals(True); self.pos_y.setValue(y); self.pos_y.blockSignals(False)
            self.rotation.blockSignals(True); self.rotation.setValue(rotation); self.rotation.blockSignals(False)
            self.scale_x_box.blockSignals(True); self.scale_x_box.setValue(scale_x); self.scale_x_box.blockSignals(False)
            self.scale_y_box.blockSignals(True); self.scale_y_box.setValue(scale_y); self.scale_y_box.blockSignals(False)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.main_window.episode_studio.mark_preview_dirty()

    def _set_transform(self, **changes) -> None:
        obj = self._find_object()
        if obj and self.selected and self.selected[1] == "prop":
            track = obj.track; before = copy.deepcopy(track); pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
            for key, value in changes.items(): setattr(pose, key, bool(value) if key == "flip_x" else float(value))
            if self.auto_key or self.main_window.current_frame in track.keys: track.set_key(self.main_window.current_frame, pose)
            else: track.base = pose.copy()
            self.canvas.set_active_pose(obj.id, "prop", pose)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self.main_window.episode_studio.mark_preview_dirty()
            self.main_window.push_snapshot(tr("ui.scene_editor.1918f509f235"),
                lambda state, i=obj.id: self._restore_track(i, "prop", state), before, copy.deepcopy(track),
                merge_key=f"scene:{obj.id}:transform")
            return
        instance, character, part = self._active()
        if not part: return
        slot = self.selected[1]; track = instance.track(slot); before = copy.deepcopy(track)
        pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        for key, value in changes.items():
            setattr(pose, key, bool(value) if key == "flip_x" else float(value))
        if self.auto_key or self.main_window.current_frame in track.keys:
            track.set_key(self.main_window.current_frame, pose)
        else: track.base = pose.copy()
        self.canvas.set_active_pose(instance.id, self.selected[1], pose)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.main_window.episode_studio.mark_preview_dirty()
        self.main_window.push_snapshot(tr("ui.scene_editor.1918f509f235"),
            lambda state, i=instance.id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track),
            merge_key=f"scene:{instance.id}:{slot}:transform")

    def _rotate(self, degrees: float) -> None:
        obj = self._find_object()
        if obj and self.selected and self.selected[1] == "prop":
            pose = obj.track.evaluate(self.main_window.current_frame, self.project.interpolation)
            self._set_transform(rotation=pose.rotation+degrees)
            return
        instance, character, part = self._active()
        if not part: return
        pose = instance.track(self.selected[1]).evaluate(self.main_window.current_frame, self.project.interpolation)
        self._set_transform(rotation=pose.rotation+degrees)

    def add_keyframe(self) -> None:
        obj = self._find_object()
        if obj and self.selected and self.selected[1] == "prop":
            before = copy.deepcopy(obj.track)
            pose = obj.track.evaluate(self.main_window.current_frame, self.project.interpolation)
            item = self.canvas.items_by_key.get(self.selected)
            if item: pose.x, pose.y, pose.rotation = item.pos().x(), item.pos().y(), item.rotation()
            obj.track.set_key(self.main_window.current_frame, pose)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self.main_window.push_snapshot(tr("history.add_keyframe"),
                lambda state, i=obj.id: self._restore_track(i, "prop", state), before, copy.deepcopy(obj.track))
            return
        instance, character, part = self._active()
        if not part: return
        key = self.selected[1]; track = instance.track(key); before = copy.deepcopy(track)
        pose = track.evaluate(self.main_window.current_frame, self.project.interpolation)
        item = self.canvas.items_by_key.get(self.selected)
        if item: pose.x, pose.y, pose.rotation = item.pos().x(), item.pos().y(), item.rotation()
        track.set_key(self.main_window.current_frame, pose)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self.main_window.push_snapshot(tr("history.add_keyframe"),
            lambda state, i=instance.id, s=key: self._restore_track(i, s, state), before, copy.deepcopy(track))
        self.main_window.statusBar().showMessage(tr("ui.scene_editor.2b4d1a038059", value0=slot_label(key), current_frame=self.main_window.current_frame), 2000)

    def delete_keyframe(self) -> None:
        obj = self._find_object()
        if obj and self.selected and self.selected[1] == "prop":
            before = copy.deepcopy(obj.track)
            obj.track.delete_key(self.main_window.current_frame)
            self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
            self._sync_inspector()
            self.main_window.push_snapshot(tr("history.delete_keyframe"), lambda state, i=obj.id: self._restore_track(i, "prop", state), before, copy.deepcopy(obj.track)); return
        instance, _, _ = self._active()
        if not instance: return
        slot = self.selected[1]; track = instance.track(slot); before = copy.deepcopy(track)
        track.delete_key(self.main_window.current_frame)
        self.timeline.update_data(self.project, self.characters, self.main_window.current_frame, self.selected)
        self._sync_inspector()
        self.main_window.push_snapshot(tr("history.delete_keyframe"), lambda state, i=instance.id, s=slot: self._restore_track(i, s, state), before, copy.deepcopy(track))

    def set_auto_key(self, enabled: bool) -> None:
        self.auto_key = enabled

    def set_frame(self, frame: int) -> None:
        self.canvas.set_frame(frame, self.project.interpolation)
        self.timeline.update_data(self.project, self.characters, frame, self.selected)
        self._sync_inspector()


