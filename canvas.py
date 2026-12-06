"""QGraphicsView canvas with real parent-child rig transforms and pivot editing."""
from __future__ import annotations

from i18n import tr

from pathlib import Path
from functools import lru_cache
import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QBrush, QPainter, QPen, QPixmap, QTransform, QPolygonF
from PyQt6.QtWidgets import (QGraphicsItem, QGraphicsObject, QGraphicsRectItem,
                             QGraphicsScene, QGraphicsView, QFrame, QMenu)

from image_utils import load_qpixmap
from models import (AnimationTrack, CharacterDefinition, PartDefinition, Pose,
                    SLOT_PARENTS, SceneInstance, SceneObject)


STAGE_RECT = QRectF(-640, -400, 1280, 800)
FALLBACK_SIZES: dict[str, tuple[int, int]] = {
    "govde": (280, 360), "kafa": (170, 165), "sol_goz": (45, 34), "sag_goz": (45, 34), "agiz": (70, 28),
    "sol_kol": (90, 210), "sag_kol": (90, 210), "sol_el": (72, 72), "sag_el": (72, 72),
    "sol_bacak": (100, 180), "sag_bacak": (100, 180), "sol_ayak": (100, 56), "sag_ayak": (100, 56),
}


def image_size(part: PartDefinition) -> tuple[int, int]:
    variant = part.variant()
    if variant and Path(variant.path).is_file():
        pixmap = pixmap_for(part)
        if not pixmap.isNull():
            return pixmap.width(), pixmap.height()
    return FALLBACK_SIZES.get(part.slot, (100, 100))


def default_offset(character: CharacterDefinition, slot: str, width: int, height: int) -> tuple[float, float]:
    """Return a readable starting layout for separately cropped body pieces."""
    parent_slot = character.parent_map().get(slot, SLOT_PARENTS.get(slot))
    if parent_slot is None:
        return -width / 2, -height / 2
    if parent_slot not in character.parts: return 0, 0
    pw, ph = image_size(character.parts[parent_slot])
    if slot == "kafa": return (pw-width)/2, -height*.72
    if slot == "sol_goz": return pw*.27-width/2, ph*.39
    if slot == "sag_goz": return pw*.73-width/2, ph*.39
    if slot == "agiz": return (pw-width)/2, ph*.65
    if slot == "sol_kol": return -width*.70, ph*.18
    if slot == "sag_kol": return pw-width*.30, ph*.18
    if slot in {"sol_el", "sag_el"}: return (pw-width)/2, ph*.76
    if slot == "sol_bacak": return pw*.58, ph*.69
    if slot == "sag_bacak": return pw*.12, ph*.69
    if slot in {"sol_ayak", "sag_ayak"}: return (pw-width)/2, ph*.78
    if slot.endswith("_ust"): return (pw-width)/2, ph*.68
    if slot.endswith("_alt"): return (pw-width)/2, ph*.35
    return 0, 0


@lru_cache(maxsize=256)
def _cached_pixmap(path: str, white_background: bool, tolerance: int,
                   crop: tuple[float, float, float, float] | None, flip_x: bool, modified: int) -> QPixmap:
    try:
        return load_qpixmap(path, white_background, tolerance, crop, flip_x)
    except (OSError, ValueError):
        return QPixmap()


def pixmap_for(part: PartDefinition, variant_name: str | None = None) -> QPixmap:
    variant = part.variant(variant_name)
    if not variant or not Path(variant.path).is_file():
        return QPixmap()
    path = Path(variant.path)
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        return QPixmap()
    return _cached_pixmap(str(path.resolve()), variant.white_background, variant.tolerance,
                          variant.crop, variant.flip_x, modified)


def _scene_object_pixmap(obj: SceneObject) -> QPixmap:
    path = Path(obj.path)
    if not path.is_file():
        return QPixmap()
    try:
        modified = path.stat().st_mtime_ns
        return _cached_pixmap(str(path.resolve()), obj.white_background, obj.tolerance, None, False, modified)
    except OSError:
        return QPixmap()


class RigPartItem(QGraphicsObject):
    """A pixmap rig part. Its QGraphicsItem parent is its anatomical parent."""
    changed = pyqtSignal(str, str, float, float, float, float, float, bool)

    def __init__(self, instance_id: str, slot: str, pixmap: QPixmap,
                 interactive: bool = True, parent: QGraphicsItem | None = None):
        super().__init__(parent)
        self.instance_id = instance_id
        self.slot = slot
        self._pixmap = pixmap
        self._suspend = False
        self.interactive = interactive
        self.scale_x = 1.0
        self.scale_y = 1.0
        self.flip_x = False
        self.setData(0, instance_id)
        self.setData(1, slot)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, interactive)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, False)

    def boundingRect(self) -> QRectF:
        if self._pixmap.isNull():
            return QRectF(0, 0, 2, 2)
        return QRectF(0, 0, self._pixmap.width(), self._pixmap.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if not self._pixmap.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(0, 0, self._pixmap)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self.prepareGeometryChange()
        self._pixmap = pixmap
        self.update()

    def pixmap_size(self) -> tuple[float, float]:
        if self._pixmap.isNull(): return 0.0, 0.0
        return float(self._pixmap.width()), float(self._pixmap.height())

    def set_pose(self, pose: Pose, pivot: QPointF | None = None) -> None:
        self._suspend = True
        if pivot is not None:
            self.setTransformOriginPoint(pivot)
        self.scale_x, self.scale_y, self.flip_x = pose.scale_x, pose.scale_y, pose.flip_x
        self.setTransform(self._scale_transform(self.scale_x, self.scale_y, self.flip_x,
                                                self.transformOriginPoint()))
        self.setPos(pose.x, pose.y)
        self.setRotation(pose.rotation)
        self._suspend = False

    def set_scale_anchored(self, scale_x: float, scale_y: float,
                           anchor_local: QPointF, anchor_parent: QPointF) -> None:
        self._suspend = True
        self.scale_x = max(.05, min(8.0, scale_x))
        self.scale_y = max(.05, min(8.0, scale_y))
        self.setTransform(self._scale_transform(self.scale_x, self.scale_y, self.flip_x,
                                                self.transformOriginPoint()))
        self.setPos(self.pos() + anchor_parent - self.mapToParent(anchor_local))
        self._suspend = False
        self._emit_changed()

    def set_flip(self, flipped: bool) -> None:
        self._suspend = True
        self.flip_x = bool(flipped)
        self.setTransform(self._scale_transform(self.scale_x, self.scale_y, self.flip_x,
                                                self.transformOriginPoint()))
        self._suspend = False
        self._emit_changed()

    def _emit_changed(self) -> None:
        self.changed.emit(self.instance_id, self.slot, self.pos().x(), self.pos().y(),
                          self.rotation(), self.scale_x, self.scale_y, self.flip_x)

    @staticmethod
    def _scale_transform(scale_x: float, scale_y: float, flip_x: bool, pivot: QPointF) -> QTransform:
        signed_x = -scale_x if flip_x else scale_x
        return QTransform(signed_x, 0, 0, scale_y,
                          pivot.x()*(1-signed_x), pivot.y()*(1-scale_y))

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value):
        result = super().itemChange(change, value)
        if not self._suspend and change in {QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged,
                                           QGraphicsItem.GraphicsItemChange.ItemRotationHasChanged}:
            self._emit_changed()
        return result


class RigCanvasView(QGraphicsView):
    partSelected = pyqtSignal(str, str)
    partTransformChanged = pyqtSignal(str, str, float, float, float, float, float, bool)
    pivotChanged = pyqtSignal(str, float, float)
    contextVariantRequested = pyqtSignal(str, str, str)
    flipRequested = pyqtSignal(str, str)
    resetScaleRequested = pyqtSignal(str, str)
    sceneClicked = pyqtSignal()
    transformGestureStarted = pyqtSignal(str, str)
    transformGestureFinished = pyqtSignal(str, str)
    selectionCleared = pyqtSignal()
    pivotModeCanceled = pyqtSignal()
    deleteRequested = pyqtSignal()

    def __init__(self, parent=None):
        self.graphics_scene = QGraphicsScene()
        super().__init__(self.graphics_scene, parent)
        self.setSceneRect(STAGE_RECT)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setBackgroundBrush(QBrush(QColor("#151820")))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.workshop_character: CharacterDefinition | None = None
        self.instances: list[SceneInstance] = []
        self.scene_objects: list[SceneObject] = []
        self.layer_order: list[str] = []
        self.characters: dict[str, CharacterDefinition] = {}
        self.frame = 0
        self.interpolation = "ease"
        self.interactive = True
        self.onion_enabled = False
        self.loop = True
        self.frame_count = 120
        self._ghost_roots: list[QGraphicsRectItem] = []
        self.pivot_mode = False
        self.pivot_target: tuple[str, str] | None = None
        self.items_by_key: dict[tuple[str, str], RigPartItem] = {}
        self.roots: dict[str, QGraphicsRectItem] = {}
        self._selected: tuple[str, str] | None = None
        self._resize_drag = None
        self._rotation_drag = None
        self._gesture_key: tuple[str, str] | None = None
        self._panning = False
        self._space_down = False
        self._pan_last = None
        self._manual_zoom = False
        self.graphics_scene.selectionChanged.connect(self._on_selection_changed)
        self.scale(1.0, 1.0)

    @property
    def selected_key(self) -> tuple[str, str] | None:
        return self._selected

    def set_workshop_character(self, character: CharacterDefinition) -> None:
        self.workshop_character = character
        self.instances = []
        self.characters = {}
        self._rebuild()

    def _start_transform_gesture(self, item: RigPartItem) -> None:
        if self._gesture_key is None:
            self._gesture_key = (item.instance_id, item.slot)
            self.transformGestureStarted.emit(*self._gesture_key)

    def _finish_transform_gesture(self) -> None:
        if self._gesture_key is not None:
            key = self._gesture_key
            self._gesture_key = None
            self.transformGestureFinished.emit(*key)

    def set_instances(self, instances: list[SceneInstance], characters: dict[str, CharacterDefinition],
                      frame: int, interpolation: str, onion_enabled: bool = False,
                      loop: bool = True, frame_count: int = 120,
                      scene_objects: list[SceneObject] | None = None,
                      layer_order: list[str] | None = None) -> None:
        selected = self._selected
        self.workshop_character = None
        self.instances = instances
        self.scene_objects = scene_objects or []
        self.layer_order = list(layer_order or [])
        self.characters = characters
        self.frame = frame
        self.interpolation = interpolation
        self.onion_enabled = onion_enabled
        self.loop = loop
        self.frame_count = frame_count
        self._rebuild(selected)

    def _rebuild(self, selected: tuple[str, str] | None = None) -> None:
        view_transform = self.transform()
        horizontal_position = self.horizontalScrollBar().value()
        vertical_position = self.verticalScrollBar().value()
        self.graphics_scene.clear()
        self.items_by_key.clear()
        self.roots.clear()
        self._ghost_roots.clear()
        if self.workshop_character is not None:
            self._add_character(self.workshop_character, None, "workshop")
        else:
            order = self._ordered_layer_ids()
            z_for = {layer_id: len(order)-index for index, layer_id in enumerate(order)}
            for instance in self.instances:
                char = self.characters.get(instance.character_folder)
                if char:
                    actor_z = z_for.get(instance.id, 0)
                    if self.onion_enabled:
                        for onion_index, onion_frame in enumerate(self._onion_frames()):
                            self._add_character(char, instance, instance.id, onion_frame,
                                                ghost=True, actor_z=actor_z-.02+onion_index*.005)
                    self._add_character(char, instance, instance.id, self.frame, actor_z=actor_z)
            for obj in self.scene_objects:
                self._add_scene_object(obj, z_for.get(obj.id, 0))
        self._selected = None
        if selected and selected in self.items_by_key:
            item = self.items_by_key[selected]
            item.setSelected(True)
            self._selected = selected
        if not self._manual_zoom:
            self.fit_scene()
        else:
            self.setTransform(view_transform)
            self.horizontalScrollBar().setValue(horizontal_position)
            self.verticalScrollBar().setValue(vertical_position)
        self.viewport().update()

    def _ordered_layer_ids(self) -> list[str]:
        valid = {x.id for x in self.instances} | {x.id for x in self.scene_objects}
        order = [x for x in self.layer_order if x in valid]
        order.extend(x.id for x in self.instances + self.scene_objects if x.id not in order)
        return order

    def _onion_frames(self) -> list[int]:
        previous = self.frame-1 if self.frame > 0 else (self.frame_count-1 if self.loop else None)
        following = self.frame+1 if self.frame < self.frame_count-1 else (0 if self.loop else None)
        return [f for f in (previous, following) if f is not None and f != self.frame]

    def _add_character(self, character: CharacterDefinition, instance: SceneInstance | None, instance_id: str,
                       frame: int | None = None, ghost: bool = False, actor_z: int = 0) -> None:
        frame = self.frame if frame is None else frame
        root = QGraphicsRectItem(QRectF(-1, -1, 2, 2))
        root.setPen(QPen(Qt.PenStyle.NoPen))
        root.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        root.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, True)
        root.setPos(instance.x if instance else 0, instance.y if instance else 0)
        root_track = instance.tracks.get("__root__") if instance else None
        facing = root_track.evaluate(frame if frame is not None else self.frame, self.interpolation).flip_x if root_track else (instance.flip_x if instance else False)
        if facing:
            root.setTransform(QTransform(-1, 0, 0, 1, 0, 0))
        root.setZValue(actor_z)
        root.setVisible(instance.visible if instance else True)
        if ghost:
            root.setOpacity(.16)
            root.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._ghost_roots.append(root)
        self.graphics_scene.addItem(root)
        if not ghost: self.roots[instance_id] = root
        local_items: dict[str, RigPartItem] = {}
        for slot in character.parts:
            part = character.parts[slot]
            track = instance.tracks.get(slot) if instance else None
            pose = track.evaluate(frame, self.interpolation) if track else Pose(
                part.x, part.y, part.rotation, part.active_variant, part.scale_x, part.scale_y, part.flip_x)
            variant_name = pose.variant or part.active_variant
            pixmap = pixmap_for(part, variant_name)
            item = RigPartItem(instance_id, slot, pixmap, self.interactive and not ghost)
            if not ghost: item.changed.connect(self._on_item_changed)
            z_index = instance.part_z.get(slot, part.z_index) if instance else part.z_index
            item.setZValue(z_index)
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, z_index < 0)
            if ghost: item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            width, height = item.pixmap_size()
            pivot = QPointF(max(0, min(1, part.pivot_x))*width, max(0, min(1, part.pivot_y))*height)
            item.set_pose(pose, pivot)
            # Empty optional parts remain as invisible-to-the-eye transform anchors so
            # an uploaded child (for example mouth without a head image) still works.
            item.setVisible(part.visible)
            if instance:
                item.setVisible(part.visible and instance.part_visibility.get(slot, True))
                item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                             self.interactive and not ghost and not instance.locked and not instance.part_locks.get(slot, False))
            local_items[slot] = item
            if not ghost: self.items_by_key[(instance_id, slot)] = item
        # Attach every part to its anatomical parent, including empty optional slots.
        for slot, parent_slot in character.parent_map().items():
            item = local_items[slot]
            parent = local_items[parent_slot] if parent_slot else root
            item.setParentItem(parent)

    def _add_scene_object(self, obj: SceneObject, z_value: float) -> None:
        pixmap = _scene_object_pixmap(obj)
        item = RigPartItem(obj.id, "prop", pixmap, self.interactive)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, self.interactive and not obj.locked)
        item.changed.connect(self._on_item_changed)
        item.setZValue(z_value)
        pose = obj.track.evaluate(self.frame, self.interpolation)
        width, height = item.pixmap_size()
        pivot = QPointF(obj.pivot_x*width, obj.pivot_y*height)
        parent = self.items_by_key.get((obj.attached_instance_id, obj.attached_slot)) if obj.attached_instance_id and obj.attached_slot else None
        if parent is not None:
            item.setZValue(10)
            item.setParentItem(parent)
        else:
            item.setZValue(z_value)
            self.graphics_scene.addItem(item)
        item.set_pose(pose, pivot)
        item.setVisible(obj.is_visible(self.frame))
        self.items_by_key[(obj.id, "prop")] = item

    def fit_scene(self) -> None:
        self._manual_zoom = False
        self.setSceneRect(STAGE_RECT)
        if self.viewport().width() > 0 and self.viewport().height() > 0:
            self.fitInView(STAGE_RECT, Qt.AspectRatioMode.KeepAspectRatio)

    def set_frame(self, frame: int, interpolation: str | None = None) -> None:
        self.frame = frame
        if interpolation is not None:
            self.interpolation = interpolation
        if self.workshop_character:
            return
        self._suspend_updates(True)
        for instance in self.instances:
            char = self.characters.get(instance.character_folder)
            if not char: continue
            for slot, part in char.parts.items():
                item = self.items_by_key.get((instance.id, slot))
                if not item: continue
                track = instance.tracks.get(slot)
                pose = track.evaluate(frame, self.interpolation) if track else Pose(
                    part.x, part.y, part.rotation, part.active_variant, part.scale_x, part.scale_y, part.flip_x)
                pixmap = pixmap_for(part, pose.variant or part.active_variant)
                if pixmap.cacheKey() != item._pixmap.cacheKey(): item.set_pixmap(pixmap)
                width, height = item.pixmap_size()
                item.set_pose(pose, QPointF(part.pivot_x*width, part.pivot_y*height))
                item.setVisible(part.visible)
                item.setVisible(part.visible and instance.part_visibility.get(slot, True))
                item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                             self.interactive and not instance.locked and not instance.part_locks.get(slot, False))
            root = self.roots.get(instance.id)
            if root:
                root.setVisible(instance.visible)
                root_track=instance.tracks.get("__root__")
                flipped=root_track.evaluate(frame,self.interpolation).flip_x if root_track else instance.flip_x
                root.setTransform(QTransform(-1, 0, 0, 1, 0, 0) if flipped else QTransform())
        for obj in self.scene_objects:
            item = self.items_by_key.get((obj.id, "prop"))
            if not item: continue
            pixmap = _scene_object_pixmap(obj)
            if pixmap.cacheKey() != item._pixmap.cacheKey(): item.set_pixmap(pixmap)
            width, height = item.pixmap_size()
            pose = obj.track.evaluate(frame, self.interpolation)
            item.set_pose(pose, QPointF(obj.pivot_x*width, obj.pivot_y*height))
            item.setVisible(obj.is_visible(frame))
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, self.interactive and not obj.locked)
            if obj.attached_instance_id and obj.attached_slot:
                parent = self.items_by_key.get((obj.attached_instance_id, obj.attached_slot))
                if parent is not None and item.parentItem() is not parent:
                    item.setParentItem(parent)
        self._suspend_updates(False)
        self._rebuild_ghosts()
        self.viewport().update()

    def _rebuild_ghosts(self) -> None:
        for root in self._ghost_roots:
            self.graphics_scene.removeItem(root)
        self._ghost_roots.clear()
        if not self.onion_enabled or self.workshop_character is not None: return
        order = self._ordered_layer_ids()
        z_for = {layer_id: len(order)-index for index, layer_id in enumerate(order)}
        for instance in self.instances:
            char = self.characters.get(instance.character_folder)
            if not char: continue
            for onion_index, onion_frame in enumerate(self._onion_frames()):
                self._add_character(char, instance, instance.id, onion_frame, ghost=True,
                                    actor_z=z_for.get(instance.id, 0)-.02+onion_index*.005)
        self.viewport().update()

    def refresh_character(self, folder: str | None = None) -> None:
        if self.workshop_character is not None:
            self._rebuild(self._selected)
            return
        if folder is None or any(i.character_folder == folder for i in self.instances):
            self._rebuild(self._selected)

    def _suspend_updates(self, value: bool) -> None:
        for item in self.items_by_key.values(): item._suspend = value

    def select_part(self, instance_id: str, slot: str) -> None:
        item = self.items_by_key.get((instance_id, slot))
        if not item: return
        self.graphics_scene.clearSelection()
        item.setSelected(True)
        self._selected = (instance_id, slot)
        self.partSelected.emit(instance_id, slot)
        self.viewport().update()

    def set_active_pose(self, instance_id: str, slot: str, pose: Pose) -> None:
        item = self.items_by_key.get((instance_id, slot))
        if slot == "prop":
            obj = next((x for x in self.scene_objects if x.id == instance_id), None)
            if not item or not obj: return
            pixmap = _scene_object_pixmap(obj)
            if pixmap.cacheKey() != item._pixmap.cacheKey(): item.set_pixmap(pixmap)
            width, height = item.pixmap_size()
            item._suspend = True
            item.set_pose(pose, QPointF(obj.pivot_x*width, obj.pivot_y*height))
            item.setVisible(obj.visible)
            item._suspend = False
            return
        char = self.workshop_character if instance_id == "workshop" else self.characters.get(
            next((x.character_folder for x in self.instances if x.id == instance_id), ""))
        if not item or not char: return
        part = char.parts[slot]
        pixmap = pixmap_for(part, pose.variant or part.active_variant)
        if pixmap.cacheKey() != item._pixmap.cacheKey(): item.set_pixmap(pixmap)
        w, h = item.pixmap_size()
        item._suspend = True
        item.set_pose(pose, QPointF(part.pivot_x*w, part.pivot_y*h))
        item.setVisible(part.visible)
        item._suspend = False

    def set_pivot_mode(self, enabled: bool, target: tuple[str, str] | None = None) -> None:
        self.pivot_mode = enabled
        self.pivot_target = target or self._selected
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.viewport().update()

    def set_part_z(self, instance_id: str, slot: str, z_index: int) -> None:
        item = self.items_by_key.get((instance_id, slot))
        if item:
            item.setZValue(z_index)
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, z_index < 0)
            item.update()

    def set_layer_order(self, layer_order: list[str]) -> None:
        self.layer_order = list(layer_order)
        self._rebuild(self._selected)

    def set_layer_visibility(self, layer_id: str, visible: bool, slot: str | None = None) -> None:
        if slot is None:
            root = self.roots.get(layer_id)
            if root: root.setVisible(visible)
            instance = next((x for x in self.instances if x.id == layer_id), None)
            character = self.characters.get(instance.character_folder) if instance else None
            if instance and character:
                for part_slot, part in character.parts.items():
                    item = self.items_by_key.get((layer_id, part_slot))
                    if item: item.setVisible(part.visible and instance.part_visibility.get(part_slot, True))
            obj = next((x for x in self.scene_objects if x.id == layer_id), None)
            item = self.items_by_key.get((layer_id, "prop"))
            if obj and item: item.setVisible(visible)
        else:
            item = self.items_by_key.get((layer_id, slot))
            if item: item.setVisible(visible)

    def set_layer_locked(self, layer_id: str, locked: bool, slot: str | None = None) -> None:
        if slot is None:
            instance = next((x for x in self.instances if x.id == layer_id), None)
            obj = next((x for x in self.scene_objects if x.id == layer_id), None)
            if instance:
                character = self.characters.get(instance.character_folder)
                part_slots = character.parts if character else ()
                for part_slot in part_slots:
                    item = self.items_by_key.get((layer_id, part_slot))
                    if item: item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                                           self.interactive and not locked and not instance.part_locks.get(part_slot, False))
            if obj:
                item = self.items_by_key.get((layer_id, "prop"))
                if item: item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, self.interactive and not locked)
        else:
            item = self.items_by_key.get((layer_id, slot))
            if item:
                instance = next((x for x in self.instances if x.id == layer_id), None)
                item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                             self.interactive and not (instance.locked if instance else False) and not locked)

    def _handle_points(self, item: RigPartItem):
        width, height = item.pixmap_size()
        local = (QPointF(0, 0), QPointF(width/2, 0), QPointF(width, 0),
                 QPointF(width, height/2), QPointF(width, height),
                 QPointF(width/2, height), QPointF(0, height), QPointF(0, height/2))
        return local, [item.mapToScene(p) for p in local]

    def _handle_at(self, viewport_point):
        if not self._selected: return None
        item = self.items_by_key.get(self._selected)
        if not item or item._pixmap.isNull() or not (item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable): return None
        local_points, scene_points = self._handle_points(item)
        for index, scene_point in enumerate(scene_points):
            view_point = self.mapFromScene(scene_point)
            if (view_point-viewport_point).manhattanLength() <= 15:
                return item, index, local_points
        return None

    def _rotation_handle_points(self, item: RigPartItem) -> tuple[QPointF, QPointF]:
        width, height = item.pixmap_size()
        top = item.mapToScene(QPointF(width/2, 0))
        bottom = item.mapToScene(QPointF(width/2, height))
        dx, dy = top.x()-bottom.x(), top.y()-bottom.y()
        length = max(1e-8, math.hypot(dx, dy))
        zoom = max(.1, math.hypot(self.transform().m11(), self.transform().m12()))
        tip = QPointF(top.x()+dx/length*30/zoom, top.y()+dy/length*30/zoom)
        return top, tip

    def _rotation_handle_at(self, viewport_point):
        if not self._selected: return None
        item = self.items_by_key.get(self._selected)
        if not item or item._pixmap.isNull() or not (item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable):
            return None
        _, tip = self._rotation_handle_points(item)
        if (self.mapFromScene(tip)-viewport_point).manhattanLength() <= 16:
            return item
        return None

    def _rotate_from_pointer(self, viewport_point, modifiers) -> None:
        drag = self._rotation_drag
        if not drag: return
        scene_point = self.mapToScene(viewport_point)
        dx = scene_point.x()-drag["center"].x()
        dy = scene_point.y()-drag["center"].y()
        angle = math.degrees(math.atan2(dy, dx))
        delta = (angle-drag["pointer_angle"]+180.0) % 360.0-180.0
        result = drag["start_rotation"]+delta
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            result = round(result/15.0)*15.0
        drag["item"].setRotation(result)

    def _begin_resize(self, item: RigPartItem, index: int, local_points: list[QPointF], view_point) -> None:
        anchors = (QPointF(item._pixmap.width(), item._pixmap.height()),
                   QPointF(item._pixmap.width()/2, item._pixmap.height()),
                   QPointF(0, item._pixmap.height()), QPointF(0, item._pixmap.height()/2),
                   QPointF(0, 0), QPointF(item._pixmap.width()/2, 0),
                   QPointF(item._pixmap.width(), 0), QPointF(item._pixmap.width(), item._pixmap.height()/2))
        affects_x = index in {0, 2, 3, 4, 6, 7}
        affects_y = index in {0, 1, 2, 4, 5, 6}
        anchor_local = anchors[index]
        anchor_scene = item.mapToScene(anchor_local)
        parent = item.parentItem()
        anchor_parent = parent.mapFromScene(anchor_scene) if parent else anchor_scene
        x_axis = item.mapToScene(QPointF(1, 0))-item.mapToScene(QPointF(0, 0))
        y_axis = item.mapToScene(QPointF(0, 1))-item.mapToScene(QPointF(0, 0))
        x_len = max(1e-8, (x_axis.x()**2+x_axis.y()**2)**.5)
        y_len = max(1e-8, (y_axis.x()**2+y_axis.y()**2)**.5)
        x_axis = QPointF(x_axis.x()/x_len, x_axis.y()/x_len)
        y_axis = QPointF(y_axis.x()/y_len, y_axis.y()/y_len)
        handle_scene = item.mapToScene(local_points[index])
        vector = handle_scene-anchor_scene
        dot_x = abs(vector.x()*x_axis.x()+vector.y()*x_axis.y())
        dot_y = abs(vector.x()*y_axis.x()+vector.y()*y_axis.y())
        self._resize_drag = {"item":item,"index":index,"anchor_local":anchor_local,
            "anchor_scene":anchor_scene,"anchor_parent":anchor_parent,"x_axis":x_axis,"y_axis":y_axis,
            "start_x":item.scale_x,"start_y":item.scale_y,"dot_x":max(1e-8,dot_x),
            "dot_y":max(1e-8,dot_y),"affects_x":affects_x,"affects_y":affects_y}
        self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)

    def _resize_from_pointer(self, event) -> None:
        drag = self._resize_drag
        if not drag: return
        scene_point = self.mapToScene(event.position().toPoint())
        vector = scene_point-drag["anchor_scene"]
        x_proj = abs(vector.x()*drag["x_axis"].x()+vector.y()*drag["x_axis"].y())
        y_proj = abs(vector.x()*drag["y_axis"].x()+vector.y()*drag["y_axis"].y())
        factor_x = x_proj/drag["dot_x"]
        factor_y = y_proj/drag["dot_y"]
        sx, sy = drag["start_x"], drag["start_y"]
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if drag["affects_x"] and drag["affects_y"]:
                factor = (factor_x*factor_y)**.5
            else:
                factor = factor_x if drag["affects_x"] else factor_y
            sx, sy = drag["start_x"]*factor, drag["start_y"]*factor
        else:
            if drag["affects_x"]: sx *= factor_x
            if drag["affects_y"]: sy *= factor_y
        drag["item"].set_scale_anchored(sx, sy, drag["anchor_local"], drag["anchor_parent"])

    def contextMenuEvent(self, event) -> None:
        item = next((candidate for candidate in self.items(event.pos())
                     if isinstance(candidate, RigPartItem) and candidate.interactive), None)
        if not isinstance(item, RigPartItem):
            super().contextMenuEvent(event)
            return
        key = (item.instance_id, item.slot)
        self.select_part(*key)
        character = self.workshop_character if item.instance_id == "workshop" else self.characters.get(
            next((i.character_folder for i in self.instances if i.id == item.instance_id), ""))
        part = character.parts[item.slot] if character else None
        obj = next((x for x in self.scene_objects if x.id == item.instance_id), None) if item.slot == "prop" else None
        if not part and not obj: return
        menu = QMenu(self)
        variants_menu = menu.addMenu(tr("ui.canvas.d66912a312bd"))
        if part and part.variants:
            instance = next((i for i in self.instances if i.id == item.instance_id), None)
            pose = instance.track(item.slot).evaluate(self.frame, self.interpolation) if instance else None
            active = (pose.variant if pose else part.active_variant) or part.active_variant
            for variant in part.variants:
                action = variants_menu.addAction(variant.name)
                action.setCheckable(True); action.setChecked(variant.name == active)
                action.triggered.connect(lambda checked=False, name=variant.name, pair=key:
                                         self.contextVariantRequested.emit(pair[0], pair[1], name))
        else:
            variants_menu.setEnabled(False)
        menu.addSeparator()
        flip = menu.addAction(tr("ui.canvas.f393ded6d26a"))
        flip.setCheckable(True)
        instance = next((i for i in self.instances if i.id == item.instance_id), None)
        pose = (instance.track(item.slot).evaluate(self.frame, self.interpolation) if instance else
                obj.track.evaluate(self.frame, self.interpolation) if obj else None)
        flip.setChecked(pose.flip_x if pose else (part.flip_x if part else False))
        flip.setEnabled(bool(item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable))
        flip.triggered.connect(lambda checked=False, pair=key: self.flipRequested.emit(*pair))
        reset = menu.addAction(tr("ui.canvas.40cad5c9aeb6"))
        reset.setEnabled(bool(item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable))
        reset.triggered.connect(lambda checked=False, pair=key: self.resetScaleRequested.emit(*pair))
        menu.exec(event.globalPos())

    def _on_item_changed(self, instance_id: str, slot: str, x: float, y: float, rotation: float,
                         scale_x: float, scale_y: float, flip_x: bool) -> None:
        self.partTransformChanged.emit(instance_id, slot, x, y, rotation, scale_x, scale_y, flip_x)
        self.viewport().update()

    def _on_selection_changed(self) -> None:
        selected = [item for item in self.graphics_scene.selectedItems() if isinstance(item, RigPartItem)]
        if selected:
            item = selected[-1]
            self._selected = (item.instance_id, item.slot)
            self.partSelected.emit(item.instance_id, item.slot)
        elif self._selected and self._selected not in self.items_by_key:
            self._selected = None
        self.viewport().update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (
                event.button() == Qt.MouseButton.LeftButton and self._space_down):
            self._panning = True
            self._pan_last = event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if self.pivot_mode and event.button() == Qt.MouseButton.LeftButton and self.pivot_target:
            item = self.items_by_key.get(self.pivot_target)
            if item:
                scene_point = self.mapToScene(event.position().toPoint())
                local = item.mapFromScene(scene_point)
                width, height = item.pixmap_size()
                if width > 0 and height > 0:
                    self._start_transform_gesture(item)
                    old = item.transformOriginPoint()
                    delta = QPointF(local.x()-old.x(), local.y()-old.y())
                    # Keep the current image-to-scene mapping fixed while moving its pivot.
                    angle = math.radians(item.rotation())
                    rotated = QPointF(math.cos(angle)*delta.x()-math.sin(angle)*delta.y(),
                                      math.sin(angle)*delta.x()+math.cos(angle)*delta.y())
                    item.setPos(item.pos()+rotated-delta)
                    item.setTransformOriginPoint(local)
                    self.pivotChanged.emit(item.slot, local.x()/width, local.y()/height)
                    self.pivot_mode = False
                    self.set_pivot_mode(False)
                    self.viewport().update()
                    self._finish_transform_gesture()
                    event.accept()
                    return
        if event.button() == Qt.MouseButton.LeftButton:
            rotate_item = self._rotation_handle_at(event.position().toPoint())
            if rotate_item:
                point = self.mapToScene(event.position().toPoint())
                center = rotate_item.mapToScene(rotate_item.transformOriginPoint())
                self._start_transform_gesture(rotate_item)
                self._rotation_drag = {"item": rotate_item, "center": center,
                    "pointer_angle": math.degrees(math.atan2(point.y()-center.y(), point.x()-center.x())),
                    "start_rotation": rotate_item.rotation()}
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
                event.accept()
                return
            handle = self._handle_at(event.position().toPoint())
            if handle:
                self._start_transform_gesture(handle[0])
                self._begin_resize(*handle, event.position().toPoint())
                event.accept()
                return
            candidate = next((x for x in self.items(event.position().toPoint())
                              if isinstance(x, RigPartItem) and x.interactive and
                              x.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable), None)
            if candidate: self._start_transform_gesture(candidate)
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.graphics_scene.selectedItems():
            self.sceneClicked.emit()

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            point = event.position().toPoint()
            delta = point-self._pan_last
            self._pan_last = point
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-delta.y())
            event.accept()
            return
        if self._rotation_drag:
            self._rotate_from_pointer(event.position().toPoint(), event.modifiers())
            event.accept()
            return
        if self._resize_drag:
            self._resize_from_pointer(event)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._panning = False
            self._pan_last = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space_down else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        if self._rotation_drag and event.button() == Qt.MouseButton.LeftButton:
            self._rotation_drag = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self._finish_transform_gesture()
            self.viewport().update()
            event.accept()
            return
        if self._resize_drag and event.button() == Qt.MouseButton.LeftButton:
            self._resize_drag = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self._finish_transform_gesture()
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        selected = [x for x in self.graphics_scene.selectedItems() if isinstance(x, RigPartItem)]
        if selected:
            item = selected[-1]
            self._selected = (item.instance_id, item.slot)
            self.partSelected.emit(item.instance_id, item.slot)
        self._finish_transform_gesture()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space_down = True
            if not self._panning: self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            if self.pivot_mode:
                self.set_pivot_mode(False)
                self.pivotModeCanceled.emit()
            else:
                self.graphics_scene.clearSelection()
                self._selected = None
                self.selectionCleared.emit()
                self.viewport().update()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Delete:
            self.deleteRequested.emit()
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() == Qt.Key.Key_0:
            self.fit_scene()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            item = self.items_by_key.get(self._selected) if self._selected else None
            if item and item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable:
                amount = 10.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
                dx = -amount if event.key() == Qt.Key.Key_Left else amount if event.key() == Qt.Key.Key_Right else 0.0
                dy = -amount if event.key() == Qt.Key.Key_Up else amount if event.key() == Qt.Key.Key_Down else 0.0
                self._start_transform_gesture(item)
                item.setPos(item.pos()+QPointF(dx, dy))
                self._finish_transform_gesture()
                event.accept()
                return
        if event.key() in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
            selected = [x for x in self.graphics_scene.selectedItems() if isinstance(x, RigPartItem)]
            if selected and selected[-1].flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable:
                item = selected[-1]
                self._start_transform_gesture(item)
                item.setRotation(item.rotation() + (-5 if event.key() == Qt.Key.Key_BracketLeft else 5))
                self._finish_transform_gesture()
                event.accept()
                return
        if event.key() == Qt.Key.Key_0:
            self.fit_scene(); event.accept(); return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            if not self._panning: self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1/1.15
        self.scale(factor, factor)
        self._manual_zoom = True
        event.accept()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._manual_zoom:
            self.fitInView(STAGE_RECT, Qt.AspectRatioMode.KeepAspectRatio)

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawForeground(painter, rect)
        if self._selected:
            selected_item = self.items_by_key.get(self._selected)
            if selected_item and not selected_item._pixmap.isNull():
                local, points = self._handle_points(selected_item)
                scale = max(.1, abs(self.transform().m11()))
                painter.save()
                painter.setPen(QPen(QColor("#a68cff"), 1.2/scale))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolygon(QPolygonF(points))
                for p in points:
                    painter.setBrush(QColor("#f1edff"))
                    painter.setPen(QPen(QColor("#705bb1"), 1/scale))
                    painter.drawEllipse(p, 4.5/scale, 4.5/scale)
                top, tip = self._rotation_handle_points(selected_item)
                painter.setPen(QPen(QColor("#e7c777"), 1.5/scale))
                painter.drawLine(top, tip)
                painter.setBrush(QColor("#fff0bb"))
                painter.setPen(QPen(QColor("#8c6e25"), 1.2/scale))
                painter.drawEllipse(tip, 6/scale, 6/scale)
                painter.restore()
        key = self.pivot_target if self.pivot_mode else self._selected
        if not key: return
        item = self.items_by_key.get(key)
        if not item: return
        center = item.mapToScene(item.transformOriginPoint())
        scale = max(.1, abs(self.transform().m11()))
        radius = 8/scale
        painter.save()
        painter.setPen(QPen(QColor("#ffdb78"), 1.4/scale))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, radius*.55, radius*.55)
        painter.drawLine(QPointF(center.x()-radius, center.y()), QPointF(center.x()+radius, center.y()))
        painter.drawLine(QPointF(center.x(), center.y()-radius), QPointF(center.x(), center.y()+radius))
        painter.restore()

