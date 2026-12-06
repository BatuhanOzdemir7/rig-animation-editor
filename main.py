"""Entry point and PyQt6 UI for Cutout Studio."""
from __future__ import annotations

import json
import copy
import math
import shutil
import sys
import time
import wave
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt, QTimer, QSize, QUrl, pyqtSignal, QSettings
from PyQt6.QtGui import (QAction, QColor, QIcon, QKeySequence, QPalette, QPixmap,
                         QUndoCommand, QUndoGroup, QUndoStack)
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
from episode_models import EpisodeScene, ScriptLine
from joint_splitter import split_limb
from library import CharacterLibrary
from models import (AnimationTrack, CharacterDefinition, ImageVariant, Pose, Project,
                    SLOT_LABELS, SLOT_PARENTS, SYMMETRIC_SLOT, SceneInstance, SceneObject,
                    slot_label, slugify_ascii)
from timeline import TimelineWidget
from workshop import apply_expression, apply_pose, capture_expression, capture_pose
from i18n import available_locales, current_language, retranslate_widget_tree, set_language, tr
from project_recovery import RecoveryStore


from workshop_ui import CharacterWorkshop
from scene_editor import SceneAnimationWidget
from undo_commands import SnapshotCommand

APP_STYLE = """
QWidget { background:#191c23; color:#e7eaf0; font-size:12px; }
QMainWindow, QTabWidget::pane { background:#111318; border:1px solid #2e333e; }
QToolBar { background:#191c23; border:0; border-bottom:1px solid #303541; spacing:6px; padding:6px; }
QToolButton, QPushButton { background:#252a34; border:1px solid #373d49; border-radius:6px; padding:6px 9px; }
QToolButton:hover, QPushButton:hover { background:#303744; border-color:#625588; }
QPushButton:checked, QToolButton:checked { color:#dcd2ff; background:#382f50; border-color:#806ac2; }
QPushButton:disabled { color:#777f8d; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background:#11141a; border:1px solid #363c47; border-radius:5px; padding:5px; selection-background-color:#725db2; }
QListWidget, QScrollArea, QGraphicsView { background:#14171d; border:1px solid #303541; border-radius:5px; }
QListWidget::item { padding:6px; border-radius:4px; }
QListWidget::item:selected { background:#382f50; color:#eee9ff; }
QTabBar::tab { background:#1c2028; border:1px solid #303541; padding:9px 16px; margin-right:3px; border-top-left-radius:6px; border-top-right-radius:6px; }
QTabBar::tab:selected { background:#302944; color:#e3d9ff; border-bottom-color:#806ac2; }
QGroupBox { border:1px solid #303541; border-radius:7px; margin-top:10px; padding:10px 8px 8px; font-weight:600; color:#c4cad5; }
QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 4px; }
QSlider::groove:horizontal { background:#343a46; height:4px; border-radius:2px; }
QSlider::handle:horizontal { background:#ad98f0; width:12px; margin:-5px 0; border-radius:6px; }
QCheckBox { spacing:7px; } QCheckBox::indicator { width:14px; height:14px; }
QCheckBox::indicator:checked { background:#9f87e8; border:1px solid #c1b1ff; border-radius:3px; }
QStatusBar { background:#15181e; color:#929baa; border-top:1px solid #303541; }
QToolTip { background:#272c36; color:#f0f1f5; border:1px solid #51596a; padding:5px; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(100)
        self.undo_group = QUndoGroup(self)
        self.undo_group.addStack(self.undo_stack)
        self.undo_group.setActiveStack(self.undo_stack)
        self._applying_undo = False
        self.settings = QSettings("CutoutStudio", "CutoutStudio")
        self.recovery_store = RecoveryStore()
        self.autosave_path = self.recovery_store.path
        self._restoring_recovery = False
        self._recovered_unsaved = False
        self._last_save_path = ""
        self.setWindowTitle(tr("app.title"))
        self.resize(1440, 930); self.setMinimumSize(1020, 700)
        self.library = CharacterLibrary(Path.cwd())
        self.project = Project()
        self.characters: dict[str, CharacterDefinition] = {}
        self.current_frame = 0
        self._last_tick = None
        self._accumulator = 0.0
        self._export_worker = None
        self._export_dialog = None
        self._export_success_title = tr("ui.main.1824f92c8457")
        self._load_library()
        self._build_ui()
        self._build_toolbar()
        self._build_menus()
        self.undo_stack.cleanChanged.connect(self._refresh_dirty_status)
        for scene in self.episode_studio.scenes:
            self.watch_episode_stack(scene.undo_stack)
        self.play_timer = QTimer(self); self.play_timer.setInterval(4); self.play_timer.timeout.connect(self._play_tick)
        self.statusBar().showMessage(tr("app.ready"))
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(60_000)
        self.autosave_timer.timeout.connect(self._write_autosave_if_dirty)
        self.autosave_timer.start()

    def _build_ui(self) -> None:
        self.tabs = QTabWidget()
        self.workshop = CharacterWorkshop(self.library, self)
        self.scene_page = SceneAnimationWidget(self)
        self.episode_studio = EpisodeStudioWidget(self)
        self.tabs.addTab(self.workshop, tr("tabs.workshop"))
        self.tabs.addTab(self.scene_page, tr("tabs.scene"))
        self.tabs.addTab(self.episode_studio, tr("tabs.episode"))
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.tabs)
        self.workshop.libraryChanged.connect(self.refresh_library)
        self.scene_page.set_library_data(self.characters, self._library_errors)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar(tr("toolbar.new")); toolbar.setMovable(False); self.addToolBar(toolbar)
        self.new_project_action = QAction(tr("toolbar.new"), self); self.new_project_action.setShortcut(QKeySequence.StandardKey.New); self.new_project_action.triggered.connect(self.new_project)
        self.open_action = QAction(tr("toolbar.open"), self); self.open_action.setShortcut(QKeySequence.StandardKey.Open); self.open_action.triggered.connect(self.open_project)
        self.save_action = QAction(tr("toolbar.save"), self); self.save_action.setShortcut(QKeySequence.StandardKey.Save); self.save_action.triggered.connect(self.save_project)
        for action in (self.new_project_action, self.open_action, self.save_action): toolbar.addAction(action)
        toolbar.addSeparator()
        self.undo_action = self.undo_group.createUndoAction(self, tr("toolbar.undo"))
        self.undo_action.setShortcuts([QKeySequence(QKeySequence.StandardKey.Undo)])
        self.redo_action = self.undo_group.createRedoAction(self, tr("toolbar.redo"))
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        toolbar.addAction(self.undo_action); toolbar.addAction(self.redo_action)
        toolbar.addSeparator()
        toolbar.addWidget(QLabel(tr("toolbar.fps")))
        self.fps_box = QSpinBox(); self.fps_box.setRange(1,60); self.fps_box.setValue(12); self.fps_box.setFixedWidth(58)
        toolbar.addWidget(self.fps_box)
        toolbar.addWidget(QLabel(tr("toolbar.frame")))
        self.frame_count_box = QSpinBox(); self.frame_count_box.setRange(2,36000); self.frame_count_box.setValue(120); self.frame_count_box.setFixedWidth(78)
        toolbar.addWidget(self.frame_count_box)
        toolbar.addWidget(QLabel(tr("toolbar.interpolation")))
        self.interpolation_box = QComboBox()
        for label_key, mode in (("timeline.ease_in_out", "ease"), ("timeline.linear", "linear"),
                                ("timeline.ease_out", "ease_out"), ("timeline.overshoot", "overshoot"),
                                ("timeline.step", "step")):
            self.interpolation_box.addItem(tr(label_key), mode)
        toolbar.addWidget(self.interpolation_box)
        self.loop_check = QCheckBox(tr("timeline.loop")); self.loop_check.setChecked(True); toolbar.addWidget(self.loop_check)
        self.onion_check = QCheckBox(tr("timeline.onion_skin")); self.onion_check.setChecked(True); toolbar.addWidget(self.onion_check)
        toolbar.addSeparator()
        self.play_action = QAction(tr("toolbar.play"), self); self.play_action.setShortcut(QKeySequence("F5")); self.play_action.triggered.connect(self.toggle_play); toolbar.addAction(self.play_action)
        self.frame_label = QLabel(tr("ui.main.9f0dcfa1106c")); toolbar.addWidget(self.frame_label)
        export_button = QPushButton(tr("toolbar.export"))
        export_menu = QMenu(export_button)
        for label, kind in ((tr("toolbar.mp4"), "mp4"), (tr("toolbar.gif"), "gif"), (tr("toolbar.png"), "png")):
            action = export_menu.addAction(label); action.triggered.connect(lambda checked=False, k=kind: self.export_animation(k))
        export_button.setMenu(export_menu); toolbar.addWidget(export_button)
        toolbar.addSeparator()
        self.language_box = QComboBox()
        self.language_box.setToolTip(tr("menu.language"))
        for code, name in available_locales().items():
            self.language_box.addItem(name, code)
        self.language_box.setCurrentIndex(max(0, self.language_box.findData(current_language())))
        self.language_box.currentIndexChanged.connect(self._language_combo_changed)
        toolbar.addWidget(self.language_box)
        self.fps_box.valueChanged.connect(self._set_fps)
        self.frame_count_box.valueChanged.connect(self._set_frame_count)
        self.interpolation_box.currentIndexChanged.connect(self._set_interpolation)
        self.loop_check.toggled.connect(self._set_loop)
        self.onion_check.toggled.connect(self._set_onion)

    def _build_menus(self) -> None:
        self.file_menu = self.menuBar().addMenu(tr("menu.file"))
        self.file_menu.addAction(self.new_project_action); self.file_menu.addAction(self.open_action); self.file_menu.addAction(self.save_action)
        cleanup_action=self.file_menu.addAction(tr("menu.clean_audio"))
        cleanup_action.triggered.connect(self.clean_unused_audio)
        self.edit_menu = self.menuBar().addMenu(tr("menu.edit"))
        self.edit_menu.addAction(self.undo_action); self.edit_menu.addAction(self.redo_action)
        self.export_menu = self.menuBar().addMenu(tr("menu.export"))
        for label, kind in ((tr("toolbar.mp4"), "mp4"), (tr("toolbar.gif"), "gif"), (tr("toolbar.png"), "png")):
            action = self.export_menu.addAction(label); action.triggered.connect(lambda checked=False, k=kind: self.export_animation(k))
        self.language_menu = self.menuBar().addMenu(tr("menu.language"))
        self.language_menu_actions = []
        self._populate_language_menu()

    def _populate_language_menu(self) -> None:
        for action in self.language_menu_actions:
            self.language_menu.removeAction(action)
            action.deleteLater()
        self.language_menu_actions = []
        for code, name in available_locales().items():
            action = QAction(name, self)
            action.setCheckable(True)
            action.setChecked(code == current_language())
            action.triggered.connect(lambda checked=False, value=code: self.change_language(value))
            self.language_menu.addAction(action)
            self.language_menu_actions.append(action)

    def _language_combo_changed(self, index: int) -> None:
        code = str(self.language_box.itemData(index) or "")
        if code and code != current_language():
            self.change_language(code)

    def change_language(self, code: str) -> None:
        previous_code = current_language()
        if not set_language(code):
            return
        self._previous_locale = previous_code
        self._retranslate_ui()
        QMessageBox.information(self, tr("menu.language"), tr("status.language_changed"))

    def _retranslate_ui(self) -> None:
        retranslate_widget_tree(self, getattr(self, "_previous_locale", current_language()))
        self.setWindowTitle(tr("app.title") + (" *" if self._is_dirty() else ""))
        self.file_menu.setTitle(tr("menu.file"))
        self.edit_menu.setTitle(tr("menu.edit"))
        self.export_menu.setTitle(tr("menu.export"))
        self.language_menu.setTitle(tr("menu.language"))
        self.new_project_action.setText(tr("toolbar.new"))
        self.open_action.setText(tr("toolbar.open"))
        self.save_action.setText(tr("toolbar.save"))
        self.undo_action.setText(tr("toolbar.undo"))
        self.redo_action.setText(tr("toolbar.redo"))
        self.play_action.setText(tr("toolbar.pause") if self.play_timer.isActive() else tr("toolbar.play"))
        self.tabs.setTabText(0, tr("tabs.workshop"))
        self.tabs.setTabText(1, tr("tabs.scene"))
        self.tabs.setTabText(2, tr("tabs.episode"))
        for index, key in enumerate(("timeline.ease_in_out", "timeline.linear", "timeline.ease_out",
                                     "timeline.overshoot", "timeline.step")):
            self.interpolation_box.setItemText(index, tr(key))
        self.language_box.blockSignals(True)
        self.language_box.clear()
        for locale_code, locale_name in available_locales().items():
            self.language_box.addItem(locale_name, locale_code)
        self.language_box.setCurrentIndex(max(0, self.language_box.findData(current_language())))
        self.language_box.blockSignals(False)
        self._populate_language_menu()
        for widget in (self.workshop, self.scene_page, self.episode_studio):
            refresh = getattr(widget, "retranslate_ui", None)
            if callable(refresh):
                refresh()
        self.set_frame(self.current_frame)
        self._refresh_dirty_status()

    def watch_episode_stack(self, stack: QUndoStack) -> None:
        if self.undo_group.stacks() and stack in self.undo_group.stacks():
            return
        stack.setUndoLimit(100)
        self.undo_group.addStack(stack)
        stack.cleanChanged.connect(self._refresh_dirty_status)

    def set_active_episode_stack(self, stack: QUndoStack) -> None:
        self.watch_episode_stack(stack)
        self.undo_group.setActiveStack(stack)

    def _is_dirty(self) -> bool:
        return (self._recovered_unsaved or self.episode_studio.structure_dirty
                or not self.undo_stack.isClean() or any(
            not scene.undo_stack.isClean() for scene in self.episode_studio.scenes
        ))

    def _refresh_dirty_status(self, *_args) -> None:
        title = tr("app.title")
        if self._is_dirty():
            title += " *"
        self.setWindowTitle(title)

    def _recovery_payload(self) -> dict:
        episode = {
            "format": "cutout-studio-episode",
            "path": self.episode_studio.episode_path,
            "active_scene_id": self.episode_studio.active_scene_id,
            "connections": [list(pair) for pair in self.episode_studio.connections],
            "passive_idle": self.episode_studio.passive_idle.isChecked(),
            "scenes": [{
                "id": scene.id, "name": scene.name,
                "transition_in": scene.transition_in,
                "project": scene.project.to_dict("characters"),
                "lines": [line.to_dict() for line in scene.lines],
            } for scene in self.episode_studio.scenes],
        }
        return {
            "format": "cutout-studio-recovery", "timestamp": time.time(),
            "project_path": self.project.path,
            "current_frame": self.current_frame,
            "project": self.project.to_dict("characters"),
            "episode": episode,
        }

    def _write_autosave_if_dirty(self) -> None:
        if self._restoring_recovery or not self._is_dirty():
            return
        try:
            self.recovery_store.write(self._recovery_payload())
        except (OSError, TypeError, ValueError) as exc:
            self.statusBar().showMessage(tr("status.autosave_failed", error=str(exc)), 5000)

    def offer_recovery(self) -> None:
        if not self.autosave_path.is_file():
            return
        try:
            payload = self.recovery_store.load()
            saved_paths = (payload.get("project_path", ""),
                           payload.get("episode", {}).get("path", ""))
            if not self.recovery_store.is_newer_than(saved_paths):
                self.recovery_store.remove()
                return
            dialog = QMessageBox(self)
            dialog.setIcon(QMessageBox.Icon.Question)
            dialog.setWindowTitle(tr("dialogs.recover_title"))
            dialog.setText(tr("dialogs.recover_message"))
            recover_button = dialog.addButton(tr("dialogs.recover"), QMessageBox.ButtonRole.AcceptRole)
            discard_button = dialog.addButton(tr("dialogs.discard"), QMessageBox.ButtonRole.DestructiveRole)
            dialog.setDefaultButton(recover_button)
            dialog.exec()
            if dialog.clickedButton() == recover_button:
                self._restore_recovery(payload)
            elif dialog.clickedButton() == discard_button:
                self.recovery_store.remove()
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, tr("dialogs.error"), tr("status.recovery_failed", error=str(exc)))

    def _restore_recovery(self, payload: dict) -> None:
        self._restoring_recovery = True
        try:
            project = Project.from_dict(payload.get("project", {}))
            project.path = str(payload.get("project_path", ""))
            episode_data = payload.get("episode", {})
            scenes = []
            for item in episode_data.get("scenes", []):
                scene_project = Project.from_dict(item.get("project", {}))
                lines = [ScriptLine.from_dict(line, Path.cwd()) for line in item.get("lines", [])]
                name = str(item.get("name", tr("episode.new_scene")))
                transition = str(item.get("transition_in", "cut"))
                scene_id = str(item.get("id", ""))
                if scene_id:
                    scene = EpisodeScene(name, scene_project, id=scene_id,
                                         transition_in=transition, lines=lines)
                else:
                    scene = EpisodeScene(name, scene_project, transition_in=transition, lines=lines)
                scenes.append(scene)
            if not scenes:
                scenes = [EpisodeScene(tr("episode.new_scene"), copy.deepcopy(project))]
            self.project = project
            self.current_frame = max(0, min(int(payload.get("current_frame", 0)), project.frame_count - 1))
            self.fps_box.blockSignals(True); self.fps_box.setValue(project.fps); self.fps_box.blockSignals(False)
            self.frame_count_box.blockSignals(True); self.frame_count_box.setValue(project.frame_count); self.frame_count_box.blockSignals(False)
            self.loop_check.blockSignals(True); self.loop_check.setChecked(project.loop); self.loop_check.blockSignals(False)
            self.onion_check.blockSignals(True); self.onion_check.setChecked(project.onion_skin); self.onion_check.blockSignals(False)
            self.interpolation_box.blockSignals(True)
            self.interpolation_box.setCurrentIndex(max(0, self.interpolation_box.findData(project.interpolation)))
            self.interpolation_box.blockSignals(False)
            self.scene_page.set_project(project)
            self.episode_studio.scenes = scenes
            self.episode_studio.active_scene_id = str(episode_data.get("active_scene_id", scenes[0].id))
            if not any(scene.id == self.episode_studio.active_scene_id for scene in scenes):
                self.episode_studio.active_scene_id = scenes[0].id
            self.episode_studio.connections = [tuple(pair) for pair in episode_data.get("connections", [])
                                                if isinstance(pair, list) and len(pair) == 2]
            self.episode_studio.episode_path = str(episode_data.get("path", ""))
            self.episode_studio.passive_idle.blockSignals(True)
            self.episode_studio.passive_idle.setChecked(bool(episode_data.get("passive_idle", True)))
            self.episode_studio.passive_idle.blockSignals(False)
            self.episode_studio.active_scene.project = project
            self.episode_studio.watch_scene_stacks()
            self.episode_studio.structure_dirty = True
            self.undo_group.setActiveStack(self.episode_studio.active_scene.undo_stack
                                           if self.tabs.currentIndex() == 2 else self.undo_stack)
            self.episode_studio._refresh_all()
            self.undo_stack.clear()
            self.undo_stack.setClean()
            self._recovered_unsaved = True
            self.set_frame(self.current_frame)
            self._refresh_dirty_status()
        finally:
            self._restoring_recovery = False

    def _remove_autosave(self) -> None:
        try:
            self.recovery_store.remove()
        except OSError:
            pass

    def closeEvent(self, event) -> None:
        if self._is_dirty():
            dialog = QMessageBox(self)
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setWindowTitle(tr("dialogs.dirty_title"))
            dialog.setText(tr("dialogs.dirty_message"))
            save_button = dialog.addButton(tr("dialogs.save"), QMessageBox.ButtonRole.AcceptRole)
            discard_button = dialog.addButton(tr("dialogs.discard"), QMessageBox.ButtonRole.DestructiveRole)
            cancel_button = dialog.addButton(tr("dialogs.cancel"), QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(save_button)
            dialog.exec()
            clicked = dialog.clickedButton()
            if clicked == cancel_button:
                event.ignore()
                return
            if clicked == save_button:
                if (self.episode_studio.structure_dirty
                        or any(not scene.undo_stack.isClean() for scene in self.episode_studio.scenes)):
                    self.episode_studio.save_episode()
                else:
                    self.save_project()
                if self._is_dirty():
                    event.ignore()
                    return
            elif clicked == discard_button:
                self.undo_stack.clear()
                for scene in self.episode_studio.scenes:
                    scene.undo_stack.clear()
                self._remove_autosave()
            elif clicked != discard_button:
                event.ignore()
                return
        if self.play_timer.isActive():
            self.toggle_play()
        if self.scene_page._recording:
            self.scene_page.stop_recording()
        if self.episode_studio._recording_line is not None:
            self.episode_studio.stop_line_recording()
        self.autosave_timer.stop()
        if not self._is_dirty():
            self._remove_autosave()
        event.accept()

    def _load_library(self) -> None:
        characters, errors = self.library.load_all()
        self.characters = {character.folder: character for character in characters}
        if errors:
            # The UI is not built yet; details can be discovered in the status bar later.
            self._library_errors = errors
        else:
            self._library_errors = []

    def refresh_library(self) -> None:
        self._load_library()
        self.scene_page.set_library_data(self.characters, self._library_errors)

    def _tab_changed(self, index: int) -> None:
        if index == 2:
            self.set_active_episode_stack(self.episode_studio.active_scene.undo_stack)
            self.episode_studio.refresh_from_project()
            self.episode_studio.mark_preview_dirty()
        else:
            self.undo_group.setActiveStack(self.undo_stack)

    def start_export_task(self, task, title: str, message: str,
                          success_title: str = tr("ui.main.1824f92c8457")) -> None:
        if self._export_worker is not None and self._export_worker.isRunning():
            QMessageBox.information(self,tr("ui.main.a69d2ac85962"),tr("ui.main.c6fc0380ebee"))
            return
        self._export_success_title=success_title
        dialog=QProgressDialog(message,tr("ui.main.baad59766965"),0,0,self)
        dialog.setWindowTitle(title); dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0); dialog.setAutoClose(False); dialog.setAutoReset(False)
        worker=ExportWorker(task,self)
        self._export_dialog=dialog; self._export_worker=worker
        dialog.canceled.connect(worker.cancel)
        worker.progress.connect(self._update_export_progress)
        worker.resultReady.connect(self._export_succeeded)
        worker.errorOccurred.connect(self._export_failed)
        worker.cancelled.connect(self._export_cancelled)
        worker.finished.connect(worker.deleteLater)
        worker.start(); dialog.show()

    def _update_export_progress(self, value) -> None:
        dialog=self._export_dialog
        if dialog is None: return
        if isinstance(value,tuple) and len(value)==2:
            done,total=int(value[0]),max(1,int(value[1]))
            dialog.setRange(0,total); dialog.setValue(done)
            dialog.setLabelText(tr("ui.main.05ccc0cd98fd", done=done, total=total))
        else:
            dialog.setLabelText(str(value))

    def _finish_export_worker(self) -> None:
        if self._export_dialog is not None:
            self._export_dialog.close(); self._export_dialog.deleteLater(); self._export_dialog=None
        self._export_worker=None

    def _export_succeeded(self, result) -> None:
        self._finish_export_worker()
        QMessageBox.information(self,self._export_success_title,tr("ui.main.f7b1b7e737a1", result=result))

    def _export_failed(self, message: str) -> None:
        self._finish_export_worker()
        QMessageBox.critical(self,tr("ui.main.9f7af7c8777c"),message)

    def _export_cancelled(self) -> None:
        self._finish_export_worker()
        self.statusBar().showMessage(tr("ui.main.1f58043b08eb"),4000)

    def clean_unused_audio(self) -> None:
        audio_dir=self.library.root/"audio_assets"
        if not audio_dir.is_dir():
            QMessageBox.information(self,tr("ui.main.2246d7920b13"),tr("ui.main.6fee216ba745")); return
        referenced=set()
        def collect(project) -> None:
            for instance in project.instances:
                for attribute in ("audio_path","audio_original_path"):
                    value=getattr(instance,attribute,"")
                    if value: referenced.add(str(Path(value).resolve()))
        collect(self.project)
        for scene in self.episode_studio.scenes:
            collect(scene.project)
            for line in scene.lines:
                for value in (line.audio_path,line.source_audio_path):
                    if value: referenced.add(str(Path(value).resolve()))
        for audio_state in self.episode_studio._base_audio.values():
            for value in (audio_state[0],audio_state[2]):
                if value: referenced.add(str(Path(value).resolve()))
        def collect_undo(value) -> None:
            if hasattr(value,"audio_path"):
                for attribute in ("audio_path","audio_original_path","source_audio_path"):
                    audio_value=getattr(value,attribute,"")
                    if audio_value: referenced.add(str(Path(audio_value).resolve()))
            if isinstance(value,dict):
                for nested in value.values(): collect_undo(nested)
            elif isinstance(value,(list,tuple,set)):
                for nested in value: collect_undo(nested)
        for index in range(self.undo_stack.count()):
            command=self.undo_stack.command(index)
            collect_undo(getattr(command,"before",None)); collect_undo(getattr(command,"after",None))
        removed=0
        for audio_path in audio_dir.glob("*.wav"):
            resolved=str(audio_path.resolve())
            if resolved in referenced: continue
            self.scene_page.dispose_players({resolved})
            self.episode_studio.dispose_players({resolved})
            try: audio_path.unlink(missing_ok=True); removed+=1
            except OSError: continue
        QMessageBox.information(self,tr("ui.main.2246d7920b13"),tr("ui.main.bed72eecf1de", removed=removed))

    def push_snapshot(self, label: str, apply, before, after, merge_key: str = "") -> None:
        if self._applying_undo or before == after: return
        stack = self.undo_group.activeStack() or self.undo_stack
        stack.push(SnapshotCommand(self, label, apply, before, after, merge_key))

    def capture_scene_state(self):
        return (copy.deepcopy(self.project.instances), copy.deepcopy(self.project.scene_objects),
                list(self.project.layer_order), copy.deepcopy(self.scene_page.selected),
                self.project.frame_count)

    def apply_scene_state(self, state) -> None:
        instances, objects, order, selected, frame_count = state
        self.project.instances = copy.deepcopy(instances)
        self.project.scene_objects = copy.deepcopy(objects)
        self.project.layer_order = list(order)
        self.scene_page.selected = copy.deepcopy(selected)
        self.project.frame_count = max(2, min(36000, int(frame_count)))
        self.frame_count_box.blockSignals(True)
        self.frame_count_box.setValue(self.project.frame_count)
        self.frame_count_box.blockSignals(False)
        self.current_frame = min(self.current_frame, self.project.frame_count-1)
        self.frame_label.setText(tr("ui.main.af7a39419649", current_frame=self.current_frame, value1=self.project.frame_count-1))
        self.scene_page.sync_scene()
        if selected:
            self.scene_page.canvas.select_part(*selected)
        else:
            self.scene_page.canvas.graphics_scene.clearSelection()
            self.scene_page.canvas._selected = None
            self.scene_page.canvas.viewport().update()
        if hasattr(self,"episode_studio"):
            self.episode_studio.mark_preview_dirty()

    def set_frame(self, frame: int) -> None:
        frame = max(0, min(self.project.frame_count-1, int(frame)))
        self.current_frame = frame
        self.frame_label.setText(tr("ui.main.9aa51ab221fc", frame=frame, value1=self.project.frame_count-1))
        self.scene_page.set_frame(frame)
        if hasattr(self,"episode_studio"):
            self.episode_studio.mark_preview_dirty()

    def ensure_scene_frame_count(self, minimum: int) -> None:
        required = max(2, min(36000, int(minimum)))
        if required <= self.project.frame_count:
            return
        self.project.frame_count = required
        self.frame_count_box.blockSignals(True)
        self.frame_count_box.setValue(required)
        self.frame_count_box.blockSignals(False)
        self.frame_label.setText(tr("ui.main.af7a39419649", current_frame=self.current_frame, value1=required-1))
        self.scene_page.timeline.update_data(self.project, self.scene_page.characters,
                                             self.current_frame, self.scene_page.selected)

    def _capture_project_settings(self) -> dict:
        return {"fps": self.project.fps, "frame_count": self.project.frame_count,
                "loop": self.project.loop, "interpolation": self.project.interpolation,
                "onion_skin": self.project.onion_skin}

    def _apply_project_settings(self, state: dict) -> None:
        self.project.fps = max(1, min(60, int(state.get("fps", 12))))
        self.project.frame_count = max(2, min(36000, int(state.get("frame_count", 120))))
        self.project.loop = bool(state.get("loop", True))
        self.project.interpolation = str(state.get("interpolation", "ease"))
        self.project.onion_skin = bool(state.get("onion_skin", True))
        for widget, value in ((self.fps_box, self.project.fps),
                             (self.frame_count_box, self.project.frame_count),
                             (self.loop_check, self.project.loop),
                             (self.onion_check, self.project.onion_skin)):
            widget.blockSignals(True)
            widget.setValue(value) if isinstance(widget, QSpinBox) else widget.setChecked(value)
            widget.blockSignals(False)
        interpolation_index = self.interpolation_box.findData(self.project.interpolation)
        self.interpolation_box.blockSignals(True)
        self.interpolation_box.setCurrentIndex(max(0, interpolation_index))
        self.interpolation_box.blockSignals(False)
        self.current_frame = min(self.current_frame, self.project.frame_count - 1)
        for instance in self.project.instances:
            if instance.audio_path and Path(instance.audio_path).is_file():
                self.scene_page._refresh_audio_clip(instance, rebake=True)
        self.scene_page.sync_scene()
        if hasattr(self, "episode_studio"):
            self.episode_studio.project_timing_changed()
        self.set_frame(self.current_frame)

    def _record_project_settings(self, before: dict) -> None:
        after = self._capture_project_settings()
        self.push_snapshot(tr("history.change_project_settings"),
                           self._apply_project_settings, before, after,
                           merge_key="project-settings")

    def _set_fps(self, fps: int) -> None:
        before = self._capture_project_settings()
        self.project.fps = max(1, min(60, int(fps)))
        required = max((instance.audio_start_frame+
                        math.ceil(instance.audio_duration_sec*self.project.fps)
                        for instance in self.project.instances if instance.audio_duration_sec > 0),
                       default=2)
        self.ensure_scene_frame_count(required)
        for instance in self.project.instances:
            if instance.audio_path and Path(instance.audio_path).is_file():
                self.scene_page._refresh_audio_clip(instance, rebake=True)
        self.scene_page.sync_scene()
        if hasattr(self,"episode_studio"):
            self.episode_studio.project_timing_changed()
        self._record_project_settings(before)

    def _set_frame_count(self, count: int) -> None:
        before = self._capture_project_settings()
        minimum = max((instance.audio_start_frame+
                       math.ceil(instance.audio_duration_sec*self.project.fps)
                       for instance in self.project.instances if instance.audio_duration_sec > 0), default=2)
        count = max(int(count), minimum)
        self.project.frame_count = min(36000, count)
        if self.frame_count_box.value() != self.project.frame_count:
            self.frame_count_box.blockSignals(True)
            self.frame_count_box.setValue(self.project.frame_count)
            self.frame_count_box.blockSignals(False)
        self.current_frame = min(self.current_frame, self.project.frame_count-1)
        self.scene_page.sync_scene()
        self.set_frame(self.current_frame)
        self._record_project_settings(before)

    def _set_interpolation(self, index: int) -> None:
        before = self._capture_project_settings()
        self.project.interpolation = self.interpolation_box.currentData()
        self.scene_page.set_frame(self.current_frame)
        self._record_project_settings(before)

    def _set_loop(self, checked: bool) -> None:
        before = self._capture_project_settings()
        self.project.loop = checked
        self.scene_page.sync_scene()
        self._record_project_settings(before)

    def _set_onion(self, checked: bool) -> None:
        before = self._capture_project_settings()
        self.project.onion_skin = checked
        self.scene_page.sync_scene()
        self._record_project_settings(before)

    def toggle_play(self) -> None:
        if self.play_timer.isActive():
            self.play_timer.stop(); self._last_tick = None; self.play_action.setText(tr("toolbar.play"))
            self.scene_page.stop_synced_audio()
        else:
            self._last_tick = time.perf_counter(); self._accumulator = 0.0
            self.play_action.setText(tr("toolbar.pause")); self.play_timer.start()
            self.scene_page.sync_audio_to_frame(self.current_frame)

    def _play_tick(self) -> None:
        now = time.perf_counter()
        if self._last_tick is None: self._last_tick = now
        self._accumulator += max(0.0, now-self._last_tick); self._last_tick = now
        interval = 1.0 / max(1, self.project.fps)
        advanced = False
        while self._accumulator >= interval:
            self._accumulator -= interval
            next_frame = self.current_frame + 1
            if next_frame >= self.project.frame_count:
                if self.project.loop: next_frame = 0
                else: self.toggle_play(); return
            self.current_frame = next_frame; advanced = True
        if advanced: self.set_frame(self.current_frame)
        # Microphone capture can outlive the timeline's current end. Keep a small
        # runway ahead of the playhead; the recorder restores its prior duration
        # before attaching the measured clip, which then sets the exact minimum.
        recording = (self.scene_page._recording or
                     self.episode_studio._recording_line is not None)
        if recording and self.current_frame >= self.project.frame_count-2:
            self.ensure_scene_frame_count(self.project.frame_count+max(30, self.project.fps*2))
        self.scene_page.sync_audio_to_frame(self.current_frame)

    def new_project(self) -> None:
        if self.episode_studio._recording_line is not None:
            self.episode_studio.stop_line_recording()
        if self.scene_page._recording: self.scene_page.stop_recording()
        if self.play_timer.isActive(): self.toggle_play()
        self.undo_stack.clear()
        self.undo_stack.setClean()
        self._recovered_unsaved = False
        self.undo_group.setActiveStack(self.undo_stack)
        self.project = Project(); self.current_frame = 0
        for widget in (self.fps_box, self.frame_count_box, self.loop_check,
                       self.onion_check, self.interpolation_box): widget.blockSignals(True)
        self.fps_box.setValue(self.project.fps); self.frame_count_box.setValue(self.project.frame_count)
        self.loop_check.setChecked(self.project.loop); self.onion_check.setChecked(self.project.onion_skin)
        self.interpolation_box.setCurrentIndex(0)
        for widget in (self.fps_box, self.frame_count_box, self.loop_check,
                       self.onion_check, self.interpolation_box): widget.blockSignals(False)
        self.scene_page.set_project(self.project); self.set_frame(0)
        self.episode_studio.reset_project(self.project)

    def save_project(self) -> None:
        if self.tabs.currentIndex() == 2:
            self.episode_studio.save_episode()
            return
        if self.episode_studio._recording_line is not None:
            self.episode_studio.stop_line_recording()
        if self.scene_page._recording:
            self.scene_page.stop_recording()
        path = Path(self.project.path) if self.project.path else None
        if path is None:
            projects_root = Path.cwd() / "projects"
            projects_root.mkdir(parents=True, exist_ok=True)
            name, _ = QFileDialog.getSaveFileName(self, tr("dialogs.save_project"), str(projects_root / "project.json"), tr("ui.main.bb2bad3df999"))
            if not name: return
            path = Path(name)
        if path.suffix.lower() != ".json": path = path.with_suffix(".json")
        projects_root = (Path.cwd() / "projects").resolve()
        try:
            relative_path = path.resolve().relative_to(projects_root)
        except ValueError:
            relative_path = Path()
        if len(relative_path.parts) < 2:
            slug = slugify_ascii(path.stem) or "cutout-project"
            path = projects_root / slug / "project.json"
        else:
            path = projects_root / relative_path.parts[0] / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        for folder_name in ("audio_assets", "scene_assets", "exports"):
            (path.parent / folder_name).mkdir(parents=True, exist_ok=True)
        if path.parent.resolve() != self.library.root:
            self.library.set_root(path.parent, copy_existing=True)
            self.refresh_library()
        self.project.path = str(path.resolve())
        asset_dir = path.parent / "scene_assets"
        try:
            for obj in self.project.scene_objects:
                source = Path(obj.path)
                if not source.is_file():
                    continue
                asset_dir.mkdir(parents=True, exist_ok=True)
                destination = asset_dir / f"{obj.id}_{source.name}"
                if source.resolve() != destination.resolve():
                    shutil.copy2(source, destination)
                obj.path = str(destination.resolve())
            for instance in self.project.instances:
                audio_dir = path.parent / "audio_assets"
                path_map = {}
                for attribute, label in (("audio_path", "active"), ("audio_original_path", "original")):
                    raw_source = getattr(instance, attribute)
                    if not raw_source: continue
                    source = Path(raw_source)
                    if not source.is_file(): continue
                    resolved_source = str(source.resolve())
                    if resolved_source in path_map:
                        setattr(instance, attribute, path_map[resolved_source]); continue
                    audio_dir.mkdir(parents=True, exist_ok=True)
                    destination = (source if source.parent.resolve() == audio_dir.resolve()
                                  and source.name.startswith(instance.id+"_")
                                  else audio_dir / f"{instance.id}_{label}_{source.name}")
                    if source.resolve() != destination.resolve(): shutil.copy2(source, destination)
                    path_map[resolved_source] = str(destination.resolve())
                    setattr(instance, attribute, str(destination.resolve()))
        except OSError as exc:
            QMessageBox.critical(self, tr("dialogs.error"), str(exc)); return
        payload = self.project.to_dict("characters", path.parent)
        temp = path.with_suffix(path.suffix+".tmp")
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        except OSError as exc:
            QMessageBox.critical(self, tr("dialogs.error"), str(exc)); return
        self._last_save_path = str(path.resolve())
        self._recovered_unsaved = False
        self.undo_stack.setClean()
        if not self._is_dirty():
            self._remove_autosave()
        else:
            self._write_autosave_if_dirty()
        self._refresh_dirty_status()
        self.statusBar().showMessage(tr("status.project_saved", path=path), 4000)

    def open_project(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, tr("dialogs.open_project"), str(self.library.root), tr("ui.main.bb2bad3df999"))
        if not filename: return
        if self.episode_studio._recording_line is not None:
            self.episode_studio.stop_line_recording()
        if self.scene_page._recording: self.scene_page.stop_recording()
        if self.play_timer.isActive(): self.toggle_play()
        path = Path(filename)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("format") != "cutout-studio-project": raise ValueError(tr("ui.main.6e7f937689d2"))
            project = Project.from_dict(payload, path.parent); project.path = str(path.resolve())
            for instance in project.instances:
                if instance.audio_path: instance.audio_duration_sec = 0.0
            library_root = payload.get("library_root", "characters")
            lib_path = Path(library_root)
            root = (path.parent / lib_path.parent) if lib_path.name == "characters" and lib_path.parent != Path(".") else path.parent
            self.library.set_root(root, copy_existing=False)
            self.scene_page.dispose_players()
            self.episode_studio.dispose_players()
            self.project = project; self.current_frame = 0
            self._recovered_unsaved = False
            self.undo_stack.clear()
            self.undo_stack.setClean()
            self.undo_group.setActiveStack(self.undo_stack)
            self.fps_box.blockSignals(True); self.fps_box.setValue(project.fps); self.fps_box.blockSignals(False)
            self.frame_count_box.blockSignals(True); self.frame_count_box.setValue(project.frame_count); self.frame_count_box.blockSignals(False)
            self.loop_check.blockSignals(True); self.loop_check.setChecked(project.loop); self.loop_check.blockSignals(False)
            self.onion_check.blockSignals(True); self.onion_check.setChecked(project.onion_skin); self.onion_check.blockSignals(False)
            index = self.interpolation_box.findData(project.interpolation)
            self.interpolation_box.blockSignals(True); self.interpolation_box.setCurrentIndex(max(0,index)); self.interpolation_box.blockSignals(False)
            self._load_library(); self.scene_page.project = self.project; self.scene_page.set_library_data(self.characters, self._library_errors)
            self.set_frame(0)
            self.episode_studio.reset_project(self.project)
            missing = [i.name for i in project.instances if i.character_folder not in self.characters]
            if missing: QMessageBox.warning(self, tr("dialogs.error"), tr("dialogs.missing_characters")+"\n"+"\n".join(missing))
            self._last_save_path = str(path.resolve())
            self._remove_autosave()
            self._refresh_dirty_status()
            self.statusBar().showMessage(tr("status.project_opened", path=path), 3500)
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, tr("dialogs.error"), str(exc))

    def export_animation(self, kind: str) -> None:
        workspace = Path(self.project.path).parent if self.project.path else self.library.root
        export_directory = workspace / "exports"
        export_directory.mkdir(parents=True, exist_ok=True)
        default = str(export_directory)
        if kind == "png":
            output = QFileDialog.getExistingDirectory(self, tr("ui.main.428240d43222"), default)
        else:
            output, _ = QFileDialog.getSaveFileName(self, tr("ui.main.e2e2df160f50", value0=kind.upper()), str(Path(default) / f"animation.{kind}"), tr("ui.main.2e9880f48bd8", value0=kind.upper(), kind=kind))
        if not output: return
        if kind != "png" and Path(output).suffix.lower() != f".{kind}": output += f".{kind}"
        project_snapshot=copy.deepcopy(self.project)
        characters_snapshot=copy.deepcopy(self.characters)
        library=self.library
        def task(cancel_check,process_holder,report_progress):
            return export_project(project_snapshot,library,characters_snapshot,output,kind,
                progress=lambda done,total: report_progress((done,total)),
                cancel_check=cancel_check,process_holder=process_holder)
        self.start_export_task(task,tr("ui.main.f3d85942f5d2"), tr("ui.main.ded497c4654a"))


def apply_dark_palette(app: QApplication) -> None:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#191c23"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#e7eaf0"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#11141a"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#20242c"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#e7eaf0"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#252a34"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#e7eaf0"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#7963bf"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Cutout Studio")
    app.setOrganizationName("CutoutStudio")
    app.setStyle("Fusion")
    apply_dark_palette(app)
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.offer_recovery()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

