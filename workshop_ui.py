"""Character rig workshop widget."""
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
from undo_commands import CharacterContextCommand

class CharacterWorkshop(QWidget):
    """Template based rig setup, image variants, pivots, Z order, and library save."""
    libraryChanged = pyqtSignal()

    def __init__(self, library: CharacterLibrary, parent=None):
        super().__init__(parent)
        self.library = library
        self.main_window = parent
        self.character = CharacterDefinition.template(tr("app.new_character_name"))
        self.current_slot = "govde"
        self.current_variant: str | None = None
        self._fill = False
        self._gesture_before = None
        self._pivot_before = None
        self._tolerance_gesture_before = None
        self._build_ui()
        self.canvas.set_workshop_character(self.character)
        self._select_slot("govde")

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(9, 9, 9, 9)
        outer.setSpacing(9)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter)

        left = QWidget(); left_l = QVBoxLayout(left); left_l.setContentsMargins(0,0,0,0)
        left_l.addWidget(QLabel(tr("ui.workshop_ui.9648d3f6992f")))
        self.name_edit = QLineEdit(self.character.name); self.name_edit.setPlaceholderText(tr("ui.workshop_ui.d9f1011f05c5"))
        left_l.addWidget(self.name_edit)
        self.new_button = QPushButton(tr("ui.workshop_ui.ba6e1b1c6c82"))
        left_l.addWidget(self.new_button)
        self.load_button = QPushButton(tr("ui.workshop_ui.a9c9122c75f9"))
        left_l.addWidget(self.load_button)
        self.mirror_btn = QPushButton(tr("ui.workshop_ui.17c7a09a4212"))
        self.mirror_btn.setToolTip(tr("ui.workshop_ui.874667309d2f"))
        left_l.addWidget(self.mirror_btn)
        left_l.addWidget(QLabel(tr("ui.workshop_ui.88c55ffbf8cd")))
        self.slot_list = QListWidget()
        self._refresh_slot_list()
        left_l.addWidget(self.slot_list, 1)
        self.save_character_btn = QPushButton(tr("ui.workshop_ui.e3a3a29d2beb"))
        self.save_character_btn.setObjectName("primary")
        self.save_character_btn.setStyleSheet("QPushButton {background:#765fc0;border-color:#8c76d2;color:white;font-weight:600;}")
        left_l.addWidget(self.save_character_btn)
        splitter.addWidget(left)

        center = QWidget(); center_l = QVBoxLayout(center); center_l.setContentsMargins(0,0,0,0); center_l.setSpacing(6)
        title = QLabel(tr("ui.workshop_ui.18872eb310ac"))
        title.setStyleSheet("color:#9ca5b4;font-size:11px")
        center_l.addWidget(title)
        self.canvas = RigCanvasView()
        self.split_limb_btn = QPushButton(tr("ui.workshop_ui.a735ae683c35"))
        self.split_limb_btn.setToolTip(tr("ui.workshop_ui.8cbf86fb94d0"))
        center_l.addWidget(self.split_limb_btn)
        center_l.addWidget(self.canvas, 1)
        splitter.addWidget(center)

        right = QWidget(); right.setMinimumWidth(250); right.setMaximumWidth(340)
        right_l = QVBoxLayout(right); right_l.setContentsMargins(0,0,0,0); right_l.setSpacing(8)
        right_l.addWidget(QLabel(tr("ui.workshop_ui.5faac5605ba3")))
        self.variant_list = QListWidget(); self.variant_list.setMaximumHeight(145)
        right_l.addWidget(self.variant_list)
        buttons = QHBoxLayout()
        self.add_variant_btn = QPushButton(tr("ui.workshop_ui.b4ae3ed22e92"))
        self.remove_variant_btn = QPushButton(tr("ui.workshop_ui.2bde3ef937c1"))
        buttons.addWidget(self.add_variant_btn, 1); buttons.addWidget(self.remove_variant_btn)
        right_l.addLayout(buttons)
        form = QFormLayout(); form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.variant_name = QLineEdit(); self.variant_name.setPlaceholderText(tr("ui.workshop_ui.c7cb8dd9d586"))
        right_l.addWidget(QLabel(tr("ui.workshop_ui.9367c654f65c")))
        form.addRow(tr("ui.workshop_ui.20b938224a25"), self.variant_name)
        self.visible_check = QCheckBox(tr("ui.workshop_ui.13f4b998a45c"))
        form.addRow(tr("ui.workshop_ui.a6a504006800"), self.visible_check)
        self.pos_x = spinbox(); self.pos_y = spinbox(); self.rotation = spinbox(-180, -3600, 3600)
        self.scale_x_box = spinbox(1, .05, 8); self.scale_y_box = spinbox(1, .05, 8)
        form.addRow(tr("ui.workshop_ui.89f0ac1eecab"), resettable_field(self.pos_x, lambda: self._set_transform(x=0)))
        form.addRow(tr("ui.workshop_ui.37701a009a13"), resettable_field(self.pos_y, lambda: self._set_transform(y=0)))
        form.addRow(tr("ui.workshop_ui.76831d9876a3"), resettable_field(self.rotation, lambda: self._set_transform(rotation=0)))
        form.addRow(tr("ui.workshop_ui.386367014288"), resettable_field(self.scale_x_box, lambda: self._set_transform(scale_x=1)))
        form.addRow(tr("ui.workshop_ui.e0dbf08949a8"), resettable_field(self.scale_y_box, lambda: self._set_transform(scale_y=1)))
        z_box = QWidget(); z_l = QHBoxLayout(z_box); z_l.setContentsMargins(0,0,0,0)
        self.z_back = QPushButton(tr("ui.workshop_ui.21a6471ed9b6")); self.z_front = QPushButton(tr("ui.workshop_ui.0dfdd206e15f"))
        z_l.addWidget(self.z_back); z_l.addWidget(self.z_front)
        form.addRow(tr("ui.workshop_ui.76d802c20fc8"), z_box)
        self.white_check = QCheckBox(tr("ui.workshop_ui.57130b084d8e"))
        form.addRow(tr("ui.workshop_ui.11b7d0eefdb5"), self.white_check)
        self.tolerance = QSlider(Qt.Orientation.Horizontal); self.tolerance.setRange(0, 160); self.tolerance.setValue(32)
        self.tolerance_label = QLabel(tr("ui.workshop_ui.12632818539b"))
        tolerance_row = QWidget(); tr = QHBoxLayout(tolerance_row); tr.setContentsMargins(0,0,0,0); tr.addWidget(self.tolerance, 1); tr.addWidget(self.tolerance_label)
        form.addRow(tr("ui.workshop_ui.7c995d6c582d"), tolerance_row)
        self.pivot_btn = QPushButton(tr("ui.workshop_ui.f8e9871da5e3"))
        self.pivot_btn.setCheckable(True)
        form.addRow(tr("ui.workshop_ui.8c0b20540e70"), self.pivot_btn)
        right_l.addLayout(form)
        self.hierarchy_note = QLabel(tr("ui.workshop_ui.39fd066282e1"))
        self.hierarchy_note.setWordWrap(True); self.hierarchy_note.setStyleSheet("color:#8e98a8;font-size:10px")
        right_l.addWidget(self.hierarchy_note)
        right_l.addWidget(QLabel(tr("ui.workshop_ui.5350bfe9234f")))
        pose_row = QHBoxLayout(); self.pose_preset_box = QComboBox()
        self.save_pose_btn = QPushButton(tr("ui.workshop_ui.84b8cd5c346b")); self.apply_pose_btn = QPushButton(tr("ui.workshop_ui.2889e2cef6c5"))
        pose_row.addWidget(self.pose_preset_box, 1); pose_row.addWidget(self.apply_pose_btn); right_l.addLayout(pose_row)
        right_l.addWidget(self.save_pose_btn)
        right_l.addWidget(QLabel(tr("ui.workshop_ui.9e4d0256611e")))
        expression_row = QHBoxLayout(); self.expression_set_box = QComboBox()
        self.save_expression_btn = QPushButton(tr("ui.workshop_ui.c69dc5bf0545")); self.apply_expression_btn = QPushButton(tr("ui.workshop_ui.2889e2cef6c5"))
        expression_row.addWidget(self.expression_set_box, 1); expression_row.addWidget(self.apply_expression_btn); right_l.addLayout(expression_row)
        right_l.addStretch(1)
        splitter.addWidget(right)
        splitter.setSizes([210, 760, 290])

        self.slot_list.currentItemChanged.connect(lambda item, old: self._select_slot(item.data(Qt.ItemDataRole.UserRole) if item else "govde"))
        self.variant_list.currentItemChanged.connect(self._select_variant_item)
        self.new_button.clicked.connect(self._new_character)
        self.load_button.clicked.connect(self._load_character)
        self.mirror_btn.clicked.connect(self._mirror_selected_once)
        self.save_character_btn.clicked.connect(self._save_character)
        self.add_variant_btn.clicked.connect(self._add_variant)
        self.remove_variant_btn.clicked.connect(self._remove_variant)
        self.variant_name.editingFinished.connect(self._rename_variant)
        self.pos_x.valueChanged.connect(lambda v: self._set_transform(x=v))
        self.pos_y.valueChanged.connect(lambda v: self._set_transform(y=v))
        self.rotation.valueChanged.connect(lambda v: self._set_transform(rotation=v))
        self.scale_x_box.valueChanged.connect(lambda v: self._set_transform(scale_x=v))
        self.scale_y_box.valueChanged.connect(lambda v: self._set_transform(scale_y=v))
        self.visible_check.toggled.connect(self._set_visibility)
        self.z_back.clicked.connect(lambda: self._adjust_z(-1))
        self.z_front.clicked.connect(lambda: self._adjust_z(1))
        self.white_check.toggled.connect(self._set_white)
        self.tolerance.valueChanged.connect(self._set_tolerance)
        self.tolerance.sliderPressed.connect(self._begin_tolerance_gesture)
        self.tolerance.sliderReleased.connect(self._finish_tolerance_gesture)
        self.pivot_btn.toggled.connect(self._toggle_pivot_mode)
        self.split_limb_btn.clicked.connect(self._split_selected_limb)
        self.save_pose_btn.clicked.connect(self._save_pose_preset)
        self.apply_pose_btn.clicked.connect(self._apply_pose_preset)
        self.save_expression_btn.clicked.connect(self._save_expression_set)
        self.apply_expression_btn.clicked.connect(self._apply_expression_set)
        self.canvas.partSelected.connect(self._canvas_selected)
        self.canvas.partTransformChanged.connect(self._canvas_transform)
        self.canvas.pivotChanged.connect(self._pivot_changed)
        self.canvas.contextVariantRequested.connect(self._context_variant)
        self.canvas.flipRequested.connect(self._context_flip)
        self.canvas.resetScaleRequested.connect(self._context_reset_scale)
        self.canvas.transformGestureStarted.connect(self._begin_transform_gesture)
        self.canvas.transformGestureFinished.connect(self._finish_transform_gesture)
        self.canvas.pivotModeCanceled.connect(self._cancel_pivot_mode)
        self.canvas.selectionCleared.connect(lambda: self.pivot_btn.setChecked(False))

    def retranslate_ui(self) -> None:
        self._refresh_slot_list()
        self._refresh_presets()
        self.canvas.viewport().update()

    def _new_character(self) -> None:
        name, accepted = QInputDialog.getText(self, tr("ui.workshop_ui.26da01eca1a8"), tr("ui.workshop_ui.84a3b6f4446d"), text=tr("app.new_character_name"))
        if not accepted or not name.strip(): return
        after = (CharacterDefinition.template(name.strip()), "govde")
        before = (self.character, self.current_slot)
        self.main_window.undo_stack.push(CharacterContextCommand(self, tr("history.new_character"), before, after))

    def _load_character(self) -> None:
        characters, errors = self.library.load_all()
        if not characters:
            QMessageBox.information(self, tr("ui.workshop_ui.c1ab9cc6ead9"), tr("ui.workshop_ui.eeb4cda6bbae"))
            return
        choices = [f"{item.name}   ({item.folder})" for item in characters]
        choice, accepted = QInputDialog.getItem(self, tr("ui.workshop_ui.b3ea962cd65e"), tr("ui.workshop_ui.afbc531f990d"), choices, 0, False)
        if not accepted: return
        index = choices.index(choice)
        before = (self.character, self.current_slot)
        after = (characters[index], "govde")
        self.main_window.undo_stack.push(CharacterContextCommand(self, tr("ui.workshop_ui.b3ea962cd65e"), before, after))

    def _set_character_context(self, character: CharacterDefinition, slot: str) -> None:
        self.character = character
        self.current_slot = slot if slot in character.parts else "govde"
        self.current_variant = character.parts[self.current_slot].active_variant or None
        self.name_edit.setText(character.name)
        self.canvas.set_workshop_character(character)
        self._refresh_slot_list()
        self._fill = True
        for index in range(self.slot_list.count()):
            if self.slot_list.item(index).data(Qt.ItemDataRole.UserRole) == self.current_slot:
                self.slot_list.setCurrentRow(index); break
        self._fill = False
        self._select_slot(self.current_slot)
        self._refresh_presets()

    def _refresh_slot_list(self) -> None:
        if not hasattr(self, "slot_list"): return
        selected = getattr(self, "current_slot", "govde")
        parents = self.character.parent_map()
        self.slot_list.blockSignals(True)
        self.slot_list.clear()
        for slot in self.character.parts:
            parent_slot = parents.get(slot)
            item = QListWidgetItem(tr("ui.workshop_ui.805a9da8b1d3", value0=slot_label(slot), value1=slot_label(parent_slot) if parent_slot else tr("ui.workshop_ui.9f24c64f33ca")))
            item.setData(Qt.ItemDataRole.UserRole, slot)
            self.slot_list.addItem(item)
            if slot == selected: self.slot_list.setCurrentItem(item)
        self.slot_list.blockSignals(False)

    def _refresh_presets(self) -> None:
        if not hasattr(self, "pose_preset_box"): return
        for box, values in ((self.pose_preset_box, self.character.pose_presets),
                            (self.expression_set_box, self.character.expression_sets)):
            selected = box.currentData()
            box.blockSignals(True); box.clear()
            for name in sorted(values): box.addItem(name.replace("_", " ").title(), name)
            index = box.findData(selected)
            if index >= 0: box.setCurrentIndex(index)
            box.blockSignals(False)
            box.setEnabled(bool(values))
        self.apply_pose_btn.setEnabled(bool(self.character.pose_presets))
        self.apply_expression_btn.setEnabled(bool(self.character.expression_sets))

    def _set_character_presets(self, state) -> None:
        self.character.pose_presets = copy.deepcopy(state[0])
        self.character.expression_sets = copy.deepcopy(state[1])
        self._refresh_presets()

    def _push_preset_state(self, label: str, before) -> None:
        after = (copy.deepcopy(self.character.pose_presets), copy.deepcopy(self.character.expression_sets))
        self.parent_window_push(label, lambda value, c=self.character: self._apply_preset_snapshot(c, value), before, after)

    def _apply_preset_snapshot(self, character: CharacterDefinition, state) -> None:
        character.pose_presets, character.expression_sets = copy.deepcopy(state)
        if character is self.character: self._refresh_presets()

    def _save_pose_preset(self) -> None:
        name, accepted = QInputDialog.getText(self, tr("ui.workshop_ui.c4245665ebec"), tr("ui.workshop_ui.00865e6ee300"))
        if not accepted or not name.strip(): return
        before = (copy.deepcopy(self.character.pose_presets), copy.deepcopy(self.character.expression_sets))
        self.character.pose_presets[name.strip()] = capture_pose(self.character)
        self._refresh_presets(); self.pose_preset_box.setCurrentIndex(self.pose_preset_box.findData(name.strip()))
        self._push_preset_state(tr("ui.workshop_ui.133e5fb89c0b"), before)

    def _apply_pose_preset(self) -> None:
        name = self.pose_preset_box.currentData()
        poses = self.character.pose_presets.get(name or "")
        if not poses: return
        before = copy.deepcopy(self.character.parts); after = apply_pose(self.character, poses)
        self.parent_window_push(tr("ui.workshop_ui.532548d303d7"),
            lambda value, c=self.character: self._apply_parts_snapshot(c, value), before, after)
        self.canvas.refresh_character(); self._refresh_variants(); self._sync_controls()

    def _save_expression_set(self) -> None:
        name, accepted = QInputDialog.getText(self, tr("ui.workshop_ui.6e2e80f11d1e"), tr("ui.workshop_ui.c11141c803ed"))
        if not accepted or not name.strip(): return
        before = (copy.deepcopy(self.character.pose_presets), copy.deepcopy(self.character.expression_sets))
        variants = capture_expression(self.character)
        self.character.expression_sets[name.strip()] = variants
        self._refresh_presets(); self.expression_set_box.setCurrentIndex(self.expression_set_box.findData(name.strip()))
        self._push_preset_state(tr("history.save_emotion"), before)

    def _apply_expression_set(self) -> None:
        name = self.expression_set_box.currentData()
        variants = self.character.expression_sets.get(name or "")
        if not variants: return
        before = {slot: copy.deepcopy(self.character.parts[slot]) for slot in variants}
        after = apply_expression(self.character, variants)
        self.parent_window_push(tr("history.apply_emotion"),
            lambda value, c=self.character: self._apply_parts_snapshot(c, value), before, after)
        self.canvas.refresh_character(); self._refresh_variants(); self._sync_controls()

    def _apply_rig_snapshot(self, character: CharacterDefinition, state) -> None:
        parts, hierarchy, selected_slot = state
        character.parts = copy.deepcopy(parts)
        character.hierarchy = copy.deepcopy(hierarchy)
        if character is self.character:
            self.current_slot = selected_slot if selected_slot in character.parts else "govde"
            self._refresh_slot_list()
            self.canvas.set_workshop_character(character)
            self._select_slot(self.current_slot)

    def _split_selected_limb(self) -> None:
        slot = self.current_slot
        if slot not in {"sol_kol", "sag_kol", "sol_bacak", "sag_bacak"}: return
        part = self.character.parts[slot]
        if not part.variants: return
        fraction, accepted = QInputDialog.getInt(self, tr("ui.workshop_ui.f42c0fc65694"),
            tr("ui.workshop_ui.917e69bf95ca"), 50, 15, 85, 1)
        if not accepted: return
        character = self.character
        before = (copy.deepcopy(character.parts), copy.deepcopy(character.hierarchy), slot)
        try:
            upper, lower = split_limb(character, slot, fraction/100.0,
                                      self.library.root / ".cutout-studio" / "generated", overlap=8)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("ui.workshop_ui.a0a21bccb902"), str(exc)); return
        self.current_slot = upper
        after = (copy.deepcopy(character.parts), copy.deepcopy(character.hierarchy), upper)
        self.parent_window_push(tr("ui.workshop_ui.9a31150c028f"), lambda state, c=character: self._apply_rig_snapshot(c, state), before, after)
        self._refresh_slot_list()
        self.canvas.set_workshop_character(character)
        self._select_slot(upper)
        self.main_window.statusBar().showMessage(tr("ui.workshop_ui.bc2ffc727362", value0=slot_label(slot)), 3500)

    def _toggle_pivot_mode(self, enabled: bool) -> None:
        if enabled:
            self._pivot_before = (self.character, self.current_slot, copy.deepcopy(self.character.parts[self.current_slot]))
        self.canvas.set_pivot_mode(enabled, ("workshop", self.current_slot))

    def _apply_parts_snapshot(self, character: CharacterDefinition, snapshots: dict[str, PartDefinition]) -> None:
        for slot, part in snapshots.items(): character.parts[slot] = copy.deepcopy(part)
        if character is self.character:
            self.canvas.refresh_character()
            self._refresh_variants(); self._sync_controls()

    def _push_part_snapshot(self, label: str, character: CharacterDefinition, slot: str,
                            before: PartDefinition, merge_key: str = "") -> None:
        after = copy.deepcopy(character.parts[slot])
        apply = lambda value, c=character, s=slot: self._apply_parts_snapshot(c, {s: value})
        self.parent_window_push(label, apply, before, after, merge_key)

    def parent_window_push(self, label: str, apply, before, after, merge_key: str = "") -> None:
        target = self.main_window or self.window()
        target.push_snapshot(label, apply, before, after, merge_key=merge_key)

    def _begin_transform_gesture(self, instance_id: str, slot: str) -> None:
        if instance_id == "workshop" and slot in self.character.parts:
            self._gesture_before = (self.character, slot, copy.deepcopy(self.character.parts[slot]))

    def _finish_transform_gesture(self, instance_id: str, slot: str) -> None:
        gesture = self._gesture_before
        self._gesture_before = None
        if not gesture or gesture[1] != slot: return
        character, slot, before = gesture
        self._push_part_snapshot(tr("ui.workshop_ui.07572f36cf77"), character, slot, before)

    def _cancel_pivot_mode(self) -> None:
        self.pivot_btn.blockSignals(True); self.pivot_btn.setChecked(False); self.pivot_btn.blockSignals(False)

    def _mirror_selected_once(self) -> None:
        source_slot = self.current_slot
        target_slot = SYMMETRIC_SLOT.get(source_slot)
        if not target_slot: return
        character = self.character
        before = {source_slot: copy.deepcopy(character.parts[source_slot]),
                  target_slot: copy.deepcopy(character.parts[target_slot])}
        source = character.parts[source_slot]
        target = character.parts[target_slot]
        try:
            from image_utils import open_rgba
            character_slug=slugify_ascii(character.folder or character.name,"character")
            mirror_root=self.library.root/".cutout-studio"/"mirrors"/f"{character_slug}_{time.time_ns()}"
            mirror_root.mkdir(parents=True,exist_ok=True)
            flipped=[]
            for index,variant in enumerate(source.variants):
                bitmap=open_rgba(variant.path,variant.white_background,variant.tolerance,
                                 variant.crop,not variant.flip_x)
                safe=slugify_ascii(variant.name, f"sprite_{index}")
                output=mirror_root/f"{safe}.png"; bitmap.save(output,"PNG")
                flipped.append(ImageVariant(variant.name,str(output.resolve())))
            target.variants=flipped
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,tr("ui.workshop_ui.e3f8ad380943"),str(exc)); return
        target.active_variant = source.active_variant
        parent_slot = character.parent_map().get(target_slot)
        parent_width = image_size(character.parts[parent_slot])[0] if parent_slot else 0
        target_pixmap = pixmap_for(target, target.active_variant)
        target_width = target_pixmap.width() if not target_pixmap.isNull() else image_size(target)[0]
        target.x = parent_width-source.x-target_width
        target.y = source.y
        target.rotation = -source.rotation
        target.scale_x, target.scale_y, target.flip_x = source.scale_x, source.scale_y, source.flip_x
        target.pivot_x, target.pivot_y = 1.0-source.pivot_x, source.pivot_y
        target.z_index, target.visible = source.z_index, source.visible
        after = {source_slot: copy.deepcopy(source), target_slot: copy.deepcopy(target)}
        self.parent_window_push(tr("ui.workshop_ui.952a5886361d"), lambda state, c=character: self._apply_parts_snapshot(c, state), before, after)
        self.canvas.refresh_character()
        self._refresh_variants(); self._sync_controls()

    def _select_slot(self, slot: str) -> None:
        if slot not in self.character.parts: return
        if self._fill: return
        self.current_slot = slot
        self.current_variant = self.character.parts[slot].active_variant or None
        self._refresh_variants()
        if hasattr(self, "canvas"):
            self.canvas.select_part("workshop", slot)
        self._sync_controls()

    def _canvas_selected(self, instance_id: str, slot: str) -> None:
        if instance_id != "workshop" or slot not in self.character.parts: return
        self.current_slot = slot
        self.current_variant = self.character.parts[slot].active_variant or None
        self._fill = True
        for i in range(self.slot_list.count()):
            if self.slot_list.item(i).data(Qt.ItemDataRole.UserRole) == slot:
                self.slot_list.setCurrentRow(i); break
        self._fill = False
        self._refresh_variants(); self._sync_controls()

    def _refresh_variants(self) -> None:
        self.variant_list.blockSignals(True); self.variant_list.clear()
        part = self.character.parts[self.current_slot]
        for variant in part.variants:
            label = ("✓ " if variant.name == part.active_variant else "   ") + variant.name
            item = QListWidgetItem(label); item.setData(Qt.ItemDataRole.UserRole, variant.name)
            pixmap = pixmap_for(part, variant.name)
            if not pixmap.isNull(): item.setIcon(QIcon(pixmap.scaled(42, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))
            self.variant_list.addItem(item)
            if variant.name == part.active_variant: self.variant_list.setCurrentItem(item)
        self.variant_list.blockSignals(False)
        self.remove_variant_btn.setEnabled(bool(part.variants))

    def _select_variant_item(self, item, old=None) -> None:
        if not item: return
        part = self.character.parts[self.current_slot]
        name = item.data(Qt.ItemDataRole.UserRole)
        if not part.variant(name): return
        before = copy.deepcopy(part)
        part.active_variant = name; self.current_variant = name
        self.canvas.refresh_character()
        self._sync_controls()
        self._push_part_snapshot(tr("ui.workshop_ui.660d39a7797c"), self.character, self.current_slot, before)

    def _add_variant(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("ui.workshop_ui.e74807eee10e"), "", tr("ui.workshop_ui.056acb6856c1"))
        if not paths: return
        from PyQt6.QtGui import QPixmap
        part = self.character.parts[self.current_slot]
        before = copy.deepcopy(part)
        failures = []
        for path in paths:
            pixmap = QPixmap(path)
            if pixmap.isNull():
                failures.append(Path(path).name); continue
            base_name = Path(path).stem.strip() or "normal"
            name, count = base_name, 2
            while any(v.name == name for v in part.variants): name, count = f"{base_name}_{count}", count+1
            first = not part.variants
            part.variants.append(ImageVariant(name, str(Path(path).resolve())))
            part.active_variant = name; self.current_variant = name
            if first:
                part.x, part.y = default_offset(self.character, self.current_slot, pixmap.width(), pixmap.height())
        self.canvas.refresh_character()
        self._refresh_variants(); self._sync_controls()
        self._push_part_snapshot(tr("ui.workshop_ui.c5848e8cf6d4"), self.character, self.current_slot, before)
        if failures:
            QMessageBox.warning(self, tr("ui.workshop_ui.2713a3d8fea5"), tr("dialogs.skipped_files")+"\n"+"\n".join(failures))

    def _remove_variant(self) -> None:
        part = self.character.parts[self.current_slot]
        if not part.variants: return
        before = copy.deepcopy(part)
        name = part.active_variant
        part.variants = [v for v in part.variants if v.name != name]
        part.active_variant = part.variants[0].name if part.variants else ""
        self.current_variant = part.active_variant or None
        self.canvas.refresh_character(); self._refresh_variants(); self._sync_controls()
        self._push_part_snapshot(tr("history.delete_variant"), self.character, self.current_slot, before)

    def _rename_variant(self) -> None:
        part = self.character.parts[self.current_slot]
        variant = part.variant()
        if not variant: return
        name = self.variant_name.text().strip()
        if not name: return
        if any(v is not variant and v.name == name for v in part.variants):
            QMessageBox.information(self, tr("ui.workshop_ui.e2db0f63b8b2"), tr("ui.workshop_ui.0d51e57f31f3")); return
        before = copy.deepcopy(part)
        variant.name = name; part.active_variant = name; self.current_variant = name
        self._refresh_variants(); self._sync_controls()
        self._push_part_snapshot(tr("ui.workshop_ui.c171d81ad7c5"), self.character, self.current_slot, before)

    def _sync_controls(self) -> None:
        part = self.character.parts[self.current_slot]
        variant = part.variant()
        for box, value in ((self.pos_x, part.x), (self.pos_y, part.y), (self.rotation, part.rotation),
                           (self.scale_x_box, part.scale_x), (self.scale_y_box, part.scale_y)):
            box.blockSignals(True); box.setValue(value); box.blockSignals(False)
        self.visible_check.blockSignals(True); self.visible_check.setChecked(part.visible); self.visible_check.blockSignals(False)
        self.variant_name.setText(variant.name if variant else "")
        self.white_check.blockSignals(True); self.white_check.setChecked(variant.white_background if variant else False); self.white_check.blockSignals(False)
        self.tolerance.blockSignals(True); self.tolerance.setValue(variant.tolerance if variant else 32); self.tolerance.blockSignals(False)
        self.tolerance_label.setText(str(variant.tolerance if variant else 32))
        self.white_check.setEnabled(bool(variant)); self.tolerance.setEnabled(bool(variant))
        target_slot = SYMMETRIC_SLOT.get(self.current_slot)
        self.mirror_btn.setText(tr("workshop.mirror_to", target=slot_label(target_slot))
                                if target_slot else tr("workshop.mirror"))
        self.mirror_btn.setEnabled(target_slot is not None)
        can_split = (self.current_slot in {"sol_kol", "sag_kol", "sol_bacak", "sag_bacak"}
                     and bool(part.variants)
                     and f"{self.current_slot}_ust" not in self.character.parts)
        self.split_limb_btn.setEnabled(can_split)

    def _set_transform(self, **changes) -> None:
        part = self.character.parts[self.current_slot]
        before = copy.deepcopy(part)
        if "x" in changes: part.x = float(changes["x"])
        if "y" in changes: part.y = float(changes["y"])
        if "rotation" in changes: part.rotation = float(changes["rotation"])
        if "scale_x" in changes: part.scale_x = max(.05, float(changes["scale_x"]))
        if "scale_y" in changes: part.scale_y = max(.05, float(changes["scale_y"]))
        if "flip_x" in changes: part.flip_x = bool(changes["flip_x"])
        self.canvas.set_active_pose("workshop", self.current_slot, Pose(
            part.x, part.y, part.rotation, part.active_variant, part.scale_x, part.scale_y, part.flip_x))
        self._sync_controls()
        self._push_part_snapshot(tr("ui.workshop_ui.07572f36cf77"), self.character, self.current_slot, before,
                                 f"workshop:{self.current_slot}:transform")

    def _canvas_transform(self, instance_id: str, slot: str, x: float, y: float, rotation: float,
                          scale_x: float, scale_y: float, flip_x: bool) -> None:
        if instance_id != "workshop": return
        part = self.character.parts[slot]
        part.x, part.y, part.rotation = x, y, rotation
        part.scale_x, part.scale_y, part.flip_x = scale_x, scale_y, flip_x
        if slot == self.current_slot:
            for box, value in ((self.pos_x, x), (self.pos_y, y), (self.rotation, rotation),
                               (self.scale_x_box, scale_x), (self.scale_y_box, scale_y)):
                box.blockSignals(True); box.setValue(value); box.blockSignals(False)

    def _pivot_changed(self, slot: str, x: float, y: float) -> None:
        if slot not in self.character.parts: return
        pivot_before = self._pivot_before
        self._pivot_before = None
        part = self.character.parts[slot]
        before = pivot_before[2] if pivot_before and pivot_before[:2] == (self.character, slot) else copy.deepcopy(part)
        part.pivot_x = max(0, min(1, x))
        part.pivot_y = max(0, min(1, y))
        self.pivot_btn.blockSignals(True); self.pivot_btn.setChecked(False); self.pivot_btn.blockSignals(False)
        self._push_part_snapshot(tr("ui.workshop_ui.0aba6f809588"), self.character, slot, before)

    def _set_visibility(self, visible: bool) -> None:
        part = self.character.parts[self.current_slot]; before = copy.deepcopy(part); part.visible = visible
        self.canvas.refresh_character()
        self._push_part_snapshot(tr("ui.workshop_ui.4f4f2015e22e"), self.character, self.current_slot, before)

    def _adjust_z(self, amount: int) -> None:
        part = self.character.parts[self.current_slot]; before = copy.deepcopy(part)
        part.z_index = max(-20, min(20, part.z_index+amount))
        self.canvas.set_part_z("workshop", self.current_slot, part.z_index)
        self._push_part_snapshot(tr("ui.workshop_ui.3cc906e4edb9"), self.character, self.current_slot, before)

    def _set_white(self, enabled: bool) -> None:
        variant = self.character.parts[self.current_slot].variant()
        if variant:
            before = copy.deepcopy(self.character.parts[self.current_slot])
            variant.white_background = enabled
            self.canvas.refresh_character()
            self._push_part_snapshot(tr("history.white_background_filter"), self.character, self.current_slot, before)

    def _set_tolerance(self, value: int) -> None:
        self.tolerance_label.setText(str(value))
        variant = self.character.parts[self.current_slot].variant()
        if variant:
            before = copy.deepcopy(self.character.parts[self.current_slot])
            variant.tolerance = value
            self.canvas.refresh_character()
            if self._tolerance_gesture_before is None:
                self._push_part_snapshot(tr("ui.workshop_ui.075ace09a634"), self.character, self.current_slot, before,
                                         f"workshop:{self.current_slot}:tolerance")

    def _begin_tolerance_gesture(self) -> None:
        self._tolerance_gesture_before=(self.current_slot,copy.deepcopy(self.character.parts[self.current_slot]))

    def _finish_tolerance_gesture(self) -> None:
        gesture=self._tolerance_gesture_before; self._tolerance_gesture_before=None
        if not gesture: return
        slot,before=gesture
        self._push_part_snapshot(tr("ui.workshop_ui.075ace09a634"),self.character,slot,before,
                                 f"workshop:{slot}:tolerance")

    def _context_variant(self, instance_id: str, slot: str, name: str) -> None:
        if instance_id != "workshop": return
        part = self.character.parts[slot]
        if not part.variant(name): return
        before = copy.deepcopy(part)
        part.active_variant = name
        self.current_slot = slot; self.current_variant = name
        self.canvas.set_active_pose("workshop", slot, Pose(part.x, part.y, part.rotation, name,
                                                            part.scale_x, part.scale_y, part.flip_x))
        self._refresh_variants(); self._sync_controls()
        self._push_part_snapshot(tr("ui.workshop_ui.bb4597ccfa51"), self.character, slot, before)

    def _context_flip(self, instance_id: str, slot: str) -> None:
        if instance_id != "workshop": return
        part = self.character.parts[slot]; before = copy.deepcopy(part); part.flip_x = not part.flip_x
        self.current_slot = slot
        self.canvas.set_active_pose("workshop", slot, Pose(part.x, part.y, part.rotation, part.active_variant,
                                                            part.scale_x, part.scale_y, part.flip_x))
        self._sync_controls(); self._push_part_snapshot(tr("ui.workshop_ui.0a380deb1b28"), self.character, slot, before)

    def _context_reset_scale(self, instance_id: str, slot: str) -> None:
        if instance_id != "workshop": return
        part = self.character.parts[slot]; before = copy.deepcopy(part); part.scale_x = part.scale_y = 1.0
        self.current_slot = slot
        self.canvas.set_active_pose("workshop", slot, Pose(part.x, part.y, part.rotation, part.active_variant,
                                                            1.0, 1.0, part.flip_x))
        self._sync_controls(); self._push_part_snapshot(tr("ui.workshop_ui.ef122255f07a"), self.character, slot, before)

    def _save_character(self) -> None:
        self.character.name = self.name_edit.text().strip() or tr("app.default_character")
        try:
            rig = self.library.save(self.character)
            self.libraryChanged.emit()
            QMessageBox.information(self, tr("ui.workshop_ui.09d6fbbbcbcd"), tr("ui.workshop_ui.1c0a66d5cc80", rig=rig))
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, tr("ui.workshop_ui.da5ecf34e3c9"), str(exc))


