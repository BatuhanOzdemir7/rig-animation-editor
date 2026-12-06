"""Frame rendering and MP4, GIF, and transparent PNG sequence export."""
from __future__ import annotations

from i18n import tr

from pathlib import Path
from typing import Callable
import subprocess
import tempfile
import time
import threading

from PIL import Image
from PyQt6.QtCore import QRect, QRectF, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QTransform
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsRectItem, QGraphicsScene

from canvas import STAGE_RECT
from image_utils import load_qimage_cached
from library import CharacterLibrary
from models import Project


class ExportCancelledError(RuntimeError):
    """Raised when an export is cancelled by the user."""


def _cancelled(cancel_check: Callable[[], bool] | None) -> bool:
    return bool(cancel_check and cancel_check())


def _stop_process(process: subprocess.Popen, process_holder: list | None = None) -> None:
    if process.poll() is None:
        try: process.terminate()
        except OSError: pass
        try: process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            try: process.kill()
            except OSError: pass
            process.wait()
    if process_holder is not None and process in process_holder:
        process_holder.remove(process)


def _run_cancellable(args: list[str], cancel_check: Callable[[], bool] | None = None,
                      process_holder: list | None = None) -> subprocess.CompletedProcess:
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if process_holder is not None: process_holder.append(process)
    try:
        while process.poll() is None:
            if _cancelled(cancel_check):
                _stop_process(process, process_holder)
                raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
            time.sleep(.1)
        stdout, stderr = process.communicate()
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    finally:
        if process_holder is not None and process in process_holder:
            process_holder.remove(process)


class ExportWorker(QThread):
    """Run an export callable outside the GUI thread with cooperative cancellation."""
    progress = pyqtSignal(object)
    resultReady = pyqtSignal(object)
    errorOccurred = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, task: Callable, parent=None):
        super().__init__(parent)
        self.task = task
        self._cancel_event = threading.Event()
        self._processes: list[subprocess.Popen] = []

    def cancel(self) -> None:
        self._cancel_event.set()
        for process in list(self._processes):
            if process.poll() is None:
                try: process.terminate()
                except OSError: pass

    def _is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def run(self) -> None:
        try:
            result = self.task(self._is_cancelled, self._processes, self.progress.emit)
            if self._is_cancelled(): self.cancelled.emit()
            else: self.resultReady.emit(result)
        except ExportCancelledError:
            self.cancelled.emit()
        except Exception as exc:
            if self._is_cancelled(): self.cancelled.emit()
            else: self.errorOccurred.emit(str(exc))


class _ImageItem(QGraphicsItem):
    """QGraphicsItem backed by QImage, safe to create in a render worker."""
    def __init__(self, image: QImage):
        super().__init__()
        self._image = image

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._image.width(), self._image.height())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if not self._image.isNull(): painter.drawImage(0, 0, self._image)


def _cached_image(path: str, white_background: bool = False, tolerance: int = 32,
                  crop=None, flip_x: bool = False) -> QImage:
    source = Path(path)
    modified_ns = source.stat().st_mtime_ns if source.is_file() else 0
    return load_qimage_cached(str(source), bool(white_background), int(tolerance),
                              modified_ns, tuple(crop) if crop else None, bool(flip_x))


def _render_scene(project: Project, library: CharacterLibrary, characters: dict,
                  width: int, height: int, frame: int) -> QImage:
    scene = QGraphicsScene()
    scene.setSceneRect(QRectF(-width/2, -height/2, width, height))
    valid = {x.id for x in project.instances} | {x.id for x in project.scene_objects}
    order = [x for x in project.layer_order if x in valid]
    order.extend(x for x in [i.id for i in reversed(project.instances)] +
                 [o.id for o in project.scene_objects if o.kind == "prop"] +
                 [o.id for o in project.scene_objects if o.kind == "background"] if x not in order)
    z_for = {layer_id: len(order)-index for index, layer_id in enumerate(order)}
    character_items: dict[str, dict[str, _ImageItem]] = {}
    for instance in project.instances:
        character = characters.get(instance.character_folder) or library.find(instance.character_folder)
        if not character:
            continue
        root = QGraphicsRectItem(QRectF(-1, -1, 2, 2))
        root.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, True)
        root.setPos(instance.x, instance.y)
        root.setZValue(z_for.get(instance.id, 0))
        root.setVisible(instance.visible)
        root_track=instance.tracks.get("__root__")
        flipped=root_track.evaluate(frame,project.interpolation).flip_x if root_track else instance.flip_x
        if flipped:
            root.setTransform(QTransform(-1, 0, 0, 1, 0, 0))
        scene.addItem(root)
        items: dict[str, _ImageItem] = {}
        for slot in character.parts:
            part = character.parts[slot]
            track = instance.tracks.get(slot)
            pose = track.evaluate(frame, project.interpolation) if track else None
            variant = (pose.variant if pose else "") or part.active_variant
            image_variant = part.variant(variant)
            image = QImage()
            if image_variant is not None and image_variant.path:
                try:
                    image = _cached_image(image_variant.path, image_variant.white_background,
                                          image_variant.tolerance, image_variant.crop, image_variant.flip_x)
                except (OSError, ValueError):
                    image = QImage()
            item = _ImageItem(image)
            z_index = instance.part_z.get(slot, part.z_index)
            item.setZValue(z_index)
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, z_index < 0)
            item.setVisible(part.visible and instance.part_visibility.get(slot, True))
            width_px, height_px = image.width(), image.height()
            item.setTransformOriginPoint(part.pivot_x*width_px, part.pivot_y*height_px)
            item.setPos(pose.x if pose else part.x, pose.y if pose else part.y)
            item.setRotation(pose.rotation if pose else part.rotation)
            sx = pose.scale_x if pose else part.scale_x
            sy = pose.scale_y if pose else part.scale_y
            flip = pose.flip_x if pose else part.flip_x
            signed_x = -sx if flip else sx
            pivot_x, pivot_y = part.pivot_x*width_px, part.pivot_y*height_px
            item.setTransform(QTransform(signed_x, 0, 0, sy,
                                         pivot_x*(1-signed_x), pivot_y*(1-sy)))
            items[slot] = item
        for slot, parent_slot in character.parent_map().items():
            item = items[slot]
            item.setParentItem(items[parent_slot] if parent_slot else root)
        character_items[instance.id] = items
    for obj in project.scene_objects:
        try:
            image = _cached_image(obj.path, obj.white_background, obj.tolerance)
        except (OSError, ValueError):
            continue
        item = _ImageItem(image)
        pose = obj.track.evaluate(frame, project.interpolation)
        width_px, height_px = image.width(), image.height()
        pivot_x, pivot_y = obj.pivot_x*width_px, obj.pivot_y*height_px
        parent = character_items.get(obj.attached_instance_id, {}).get(obj.attached_slot) \
            if obj.attached_instance_id and obj.attached_slot else None
        if parent is not None:
            item.setZValue(10)
            item.setParentItem(parent)
        else:
            item.setZValue(z_for.get(obj.id, 0))
            scene.addItem(item)
        item.setTransformOriginPoint(pivot_x, pivot_y)
        item.setPos(pose.x, pose.y)
        item.setRotation(pose.rotation)
        signed_x = -pose.scale_x if pose.flip_x else pose.scale_x
        item.setTransform(QTransform(signed_x, 0, 0, pose.scale_y,
                                     pivot_x*(1-signed_x), pivot_y*(1-pose.scale_y)))
        item.setVisible(obj.is_visible(frame))
    output = QImage(width, height, QImage.Format.Format_RGBA8888)
    output.fill(Qt.GlobalColor.transparent)
    painter = QPainter(output)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    scene.render(painter, QRectF(0, 0, width, height), scene.sceneRect(), Qt.AspectRatioMode.IgnoreAspectRatio)
    painter.end()
    scene.clear()
    subtitle = next((cue for cue in getattr(project,"subtitle_cues",[])
                    if int(cue.get("start_frame",0))<=frame<int(cue.get("end_frame",0))),None)
    if subtitle and str(subtitle.get("text"," ")).strip():
        overlay=QPainter(output); overlay.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        box=QRect(round(width*.06),round(height*.82),round(width*.88),round(height*.14))
        overlay.setPen(QPen(Qt.PenStyle.NoPen)); overlay.setBrush(QBrush(QColor(0,0,0,190)))
        overlay.drawRoundedRect(QRectF(box),10.0,10.0)
        font=QFont("Segoe UI",max(14,round(height*.038)),QFont.Weight.DemiBold)
        overlay.setFont(font); overlay.setPen(QColor("#ffffff"))
        overlay.drawText(box.adjusted(16,5,-16,-5),Qt.AlignmentFlag.AlignCenter|Qt.TextFlag.TextWordWrap,
                         str(subtitle.get("text","")))
        overlay.end()
    return output


def qimage_to_pillow(image: QImage) -> Image.Image:
    converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pointer = converted.bits()
    pointer.setsize(converted.sizeInBytes())
    return Image.frombytes("RGBA", (converted.width(), converted.height()), bytes(pointer),
                           "raw", "RGBA", converted.bytesPerLine(), 1)


def _gif_frame(rgba: Image.Image) -> Image.Image:
    # Reserve palette index 255 for transparent pixels to preserve cut-out alpha.
    rgb = rgba.convert("RGB")
    paletted = rgb.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    palette = paletted.getpalette() or [0] * 768
    palette = (palette + [0] * 768)[:768]
    palette[765:768] = [0, 0, 0]
    paletted.putpalette(palette)
    alpha = rgba.getchannel("A")
    transparent = alpha.point(lambda value: 255 if value < 128 else 0)
    paletted.paste(255, mask=transparent)
    paletted.info["transparency"] = 255
    return paletted


def _mux_project_audio(video_path: Path, project: Project, fps: int,
                      cancel_check: Callable[[], bool] | None = None,
                      process_holder: list | None = None) -> None:
    """Mux linked character audio at its timeline offset using bundled ffmpeg."""
    clips = [instance for instance in project.instances
             if instance.audio_path and Path(instance.audio_path).is_file()]
    if not clips: return
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    duration = project.frame_count / max(1, fps)
    args = [ffmpeg, "-y", "-v", "error", "-i", str(video_path)]
    for instance in clips: args.extend(["-i", instance.audio_path])
    filters = []
    labels = []
    for index, instance in enumerate(clips, start=1):
        delay = max(0, round(instance.audio_start_frame * 1000 / max(1, fps)))
        label = f"aud{index}"
        filters.append(f"[{index}:a]adelay={delay}:all=1,apad,atrim=0:{duration:.6f}[{label}]")
        labels.append(f"[{label}]")
    if len(labels) > 1:
        filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0,atrim=0:{duration:.6f}[outa]")
    else:
        filters.append(f"{labels[0]}anull[outa]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "0:v:0", "-map", "[outa]",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.6f}",
                 "-movflags", "+faststart", str(video_path)])
    # The output cannot overwrite its own input. Replace the rendered silent file atomically.
    handle = tempfile.NamedTemporaryFile(prefix="cutout_mux_", suffix=".mp4", dir=video_path.parent, delete=False)
    muxed_path = Path(handle.name)
    handle.close()
    args[-1] = str(muxed_path)
    try:
        result = _run_cancellable(args, cancel_check, process_holder)
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(tr("errors.mp4_audio_mux", error=detail or result.returncode))
        muxed_path.replace(video_path)
    finally:
        muxed_path.unlink(missing_ok=True)


def export_project(project: Project, library: CharacterLibrary, characters: dict,
                   output: str | Path, kind: str, width: int = 1280, height: int = 800,
                   progress: Callable[[int, int], None] | None = None,
                   cancel_check: Callable[[], bool] | None = None,
                   process_holder: list | None = None) -> Path:
    """Render the complete timeline to mp4, gif, or a directory of transparent PNGs."""
    kind = kind.lower().lstrip(".")
    if kind not in {"mp4", "gif", "png"}:
        raise ValueError(tr("ui.exporter.f1190764b98f"))
    output_path = Path(output).expanduser().resolve()
    total = project.frame_count
    if kind == "png":
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".cutout_png_",dir=output_path.parent) as temporary:
            temporary_path=Path(temporary)
            for frame in range(total):
                if _cancelled(cancel_check): raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
                image = _render_scene(project, library, characters, width, height, frame)
                destination = temporary_path / f"frame_{frame:04d}.png"
                if not image.save(str(destination), "PNG"):
                    raise OSError(tr("errors.png_save_failed", frame=frame))
                if progress: progress(frame+1, total)
            if _cancelled(cancel_check): raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
            output_path.mkdir(parents=True, exist_ok=True)
            for file_path in temporary_path.glob("frame_*.png"):
                file_path.replace(output_path/file_path.name)
        return output_path

    if kind == "mp4":
        import numpy as np
        import imageio_ffmpeg  # noqa: F401 - makes the bundled ffmpeg backend an explicit dependency
        output_path.parent.mkdir(parents=True, exist_ok=True)
        has_audio = any(x.audio_path and Path(x.audio_path).is_file() for x in project.instances)
        handle = tempfile.NamedTemporaryFile(prefix=".cutout_render_", suffix=".mp4", dir=output_path.parent, delete=False)
        render_path = Path(handle.name); handle.close(); render_path.unlink(missing_ok=True)
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        args = [ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s:v", f"{width}x{height}", "-r", str(max(1, project.fps)), "-i", "-",
                "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(render_path)]
        process = None
        try:
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if process_holder is not None: process_holder.append(process)
            background = np.array([20, 23, 30], dtype=np.float32)
            for frame in range(total):
                if _cancelled(cancel_check):
                    _stop_process(process, process_holder)
                    raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
                rgba = np.asarray(qimage_to_pillow(_render_scene(project, library, characters, width, height, frame)), dtype=np.uint8)
                alpha = rgba[..., 3:4].astype(np.float32) / 255.0
                rgb = (rgba[..., :3].astype(np.float32)*alpha + background*(1-alpha)).astype(np.uint8)
                process.stdin.write(rgb.tobytes())
                if progress: progress(frame+1, total)
            process.stdin.close()
            while process.poll() is None:
                if _cancelled(cancel_check):
                    _stop_process(process, process_holder)
                    raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
                time.sleep(.1)
            stderr = process.stderr.read() if process.stderr else b""
            if process.returncode:
                detail = stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(tr("errors.mp4_encode", error=detail or process.returncode))
            if has_audio:
                _mux_project_audio(render_path, project, project.fps, cancel_check, process_holder)
            render_path.replace(output_path)
        finally:
            if process is not None and process.poll() is None: _stop_process(process, process_holder)
            if process_holder is not None and process in process_holder: process_holder.remove(process)
            render_path.unlink(missing_ok=True)
        return output_path

    output_path.parent.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    for frame in range(total):
        if _cancelled(cancel_check): raise ExportCancelledError(tr("ui.exporter.7075c83e69ce"))
        frames.append(_gif_frame(qimage_to_pillow(_render_scene(project, library, characters, width, height, frame))))
        if progress: progress(frame+1, total)
    if frames:
        frames[0].save(output_path, format="GIF", save_all=True, append_images=frames[1:],
                       duration=round(1000/project.fps), loop=0 if project.loop else 1,
                       transparency=255, disposal=2, optimize=False)
    else:
        output_path.write_bytes(b"")
    return output_path

