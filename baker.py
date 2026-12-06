"""Timeline keyframe baking for locomotion, acting, blinking, and audio lip-sync."""
from __future__ import annotations

from i18n import tr

import math
import random
import subprocess
import wave
import copy
from pathlib import Path

from models import AnimationTrack, CharacterDefinition, Pose, SceneInstance


def _track(instance: SceneInstance, slot: str) -> AnimationTrack:
    return instance.track(slot)


def _segment(character: CharacterDefinition, base: str, suffix: str) -> str:
    candidate = f"{base}_{suffix}"
    return candidate if candidate in character.parts and character.parts[candidate].visible else base


def _samples(start: int, end: int, period: int):
    step = max(1, min(6, round(max(1, period)/8)))
    frames = list(range(start, end+1, step))
    if not frames or frames[-1] != end: frames.append(end)
    return frames


def _put(track: AnimationTrack, frame: int, pose: Pose) -> None:
    track.set_key(frame, pose)


def _expression_at(instance: SceneInstance, character: CharacterDefinition, slot: str,
                   frame: int, interpolation: str) -> str:
    track = instance.tracks.get(slot)
    return ((track.evaluate(frame, interpolation).variant if track else "") or
            character.parts[slot].active_variant)


def _set_expression(instance: SceneInstance, character: CharacterDefinition, slot: str,
                    frame: int, name: str) -> bool:
    if slot not in character.parts or not character.parts[slot].variant(name): return False
    _track(instance, slot).set_sprite_key(frame, name)
    return True


def find_variant(character: CharacterDefinition, slot: str, *keywords: str) -> str:
    part = character.parts.get(slot)
    if not part: return ""
    tokens = tuple(x.casefold() for x in keywords)
    for variant in part.variants:
        if any(token in variant.name.casefold() for token in tokens): return variant.name
    return part.active_variant or (part.variants[0].name if part.variants else "")


def _matching_variant(character: CharacterDefinition, slot: str, *keywords: str) -> str:
    part = character.parts.get(slot)
    if not part: return ""
    tokens = tuple(x.casefold() for x in keywords)
    return next((variant.name for variant in part.variants
                 if any(token in variant.name.casefold() for token in tokens)), "")


def bake_transform_cycle(instance: SceneInstance, character: CharacterDefinition,
                         start: int, end: int, interpolation: str, mode: str,
                         period: int = 24, step_width: float = 48.0,
                         in_place: bool = True, amplitude: float = 8.0,
                         angry_eye: str = "", angry_mouth: str = "",
                         angry_right_eye: str = "", repetitions: int = 3,
                         step_height: float = 0.0, depth_scale: float = 0.0,
                         knee_ratio: float = 1.0, bounce_height: float = 7.0,
                         shake_frequency: float = 0.43) -> set[str]:
    """Bake one transform template as ordinary per-part timeline keys."""
    start, end = int(start), int(end)
    if end <= start: raise ValueError(tr("ui.baker.07c0fb7c8840"))
    period = max(2, int(period))
    if mode == "run": period = max(2, round(period * .65))
    frames = _samples(start, end, period)
    source_tracks = {slot: copy.deepcopy(instance.tracks.get(slot, AnimationTrack())) for slot in character.parts}
    touched: set[str] = set()

    def write(slot: str, frame: int, transform) -> None:
        if slot not in character.parts: return
        track = _track(instance, slot)
        pose = source_tracks[slot].evaluate(frame, interpolation)
        transform(pose, frame)
        _put(track, frame, pose)
        touched.add(slot)

    body = "govde" if "govde" in character.parts else next(iter(character.parts), "")
    head = "kafa" if "kafa" in character.parts else ""
    left_leg = _segment(character, "sol_bacak", "ust")
    right_leg = _segment(character, "sag_bacak", "ust")
    left_arm = _segment(character, "sol_kol", "ust")
    right_arm = _segment(character, "sag_kol", "ust")
    left_knee = f"sol_bacak_alt" if f"sol_bacak_alt" in character.parts else ""
    right_knee = f"sag_bacak_alt" if f"sag_bacak_alt" in character.parts else ""
    left_elbow = f"sol_kol_alt" if f"sol_kol_alt" in character.parts else ""
    right_elbow = f"sag_kol_alt" if f"sag_kol_alt" in character.parts else ""
    for frame in frames:
        t = frame-start
        phase = 2*math.pi*t/period
        progress = (t/period)*step_width if not in_place else 0.0
        progress_y = (t/period)*step_height if not in_place else 0.0
        if mode in {"walk", "run"}:
            swing = 45.0 if mode == "run" else 27.0
            bounce = max(0.0, float(bounce_height)) * (2.0 if mode == "run" else 5.0/7.0)
            knee_amp = (62.0 if mode == "run" else 38.0)*max(.1,min(2.0,float(knee_ratio)))
            elbow_amp = 28.0 if mode == "run" else 11.0
            leg_data = ((left_leg, left_knee, "sol_ayak", phase),
                        (right_leg, right_knee, "sag_ayak", phase+math.pi))
            for upper_slot, lower_slot, foot_slot, side_phase in leg_data:
                upper_delta = swing*math.sin(side_phase) if upper_slot else 0.0
                knee_phase = side_phase + .38
                bend = knee_amp*max(0.0, math.sin(knee_phase)) if lower_slot else 0.0
                if upper_slot:
                    lift = max(0.0, math.sin(knee_phase)) if lower_slot else 0.0
                    def upper_pose(p, f, delta=upper_delta, lift_amount=lift):
                        p.rotation += delta
                        p.y -= (5.0 if mode == "run" else 3.0)*lift_amount
                    write(upper_slot, frame, upper_pose)
                if lower_slot:
                    write(lower_slot, frame, lambda p, f, angle=bend: setattr(p, "rotation", p.rotation+angle))
                if foot_slot in character.parts:
                    upper_base = source_tracks[upper_slot].evaluate(frame, interpolation).rotation if upper_slot else 0.0
                    lower_base = source_tracks[lower_slot].evaluate(frame, interpolation).rotation if lower_slot else 0.0
                    foot_base = source_tracks[foot_slot].evaluate(frame, interpolation).rotation
                    foot_rotation = foot_base-((upper_base+upper_delta)+(lower_base+bend))*.85
                    write(foot_slot, frame, lambda p, f, angle=foot_rotation: setattr(p, "rotation", angle))
            for slot, arm_phase in ((left_arm, phase+math.pi), (right_arm, phase)):
                arm_delta = (33.0 if mode == "run" else 18.0)*math.sin(arm_phase)
                write(slot, frame, lambda p, f, delta=arm_delta: setattr(p, "rotation", p.rotation+delta))
            for slot, elbow_phase in ((left_elbow, phase), (right_elbow, phase+math.pi)):
                if slot:
                    elbow_delta = elbow_amp*max(0.0, math.sin(elbow_phase-.32))
                    write(slot, frame, lambda p, f, delta=elbow_delta: setattr(p, "rotation", p.rotation+delta))
            if body:
                def body_walk(p, f):
                    local_phase = 2*math.pi*(f-start)/period
                    p.y -= bounce*abs(math.sin(local_phase))
                    p.x += progress
                    p.y += progress_y
                    if depth_scale:
                        depth = max(.2, min(5.0, 1.0+progress_y*depth_scale))
                        p.scale_x = max(.05, min(8.0, p.scale_x*depth))
                        p.scale_y = max(.05, min(8.0, p.scale_y*depth))
                    if mode == "run": p.rotation -= 8.0
                write(body, frame, body_walk)
            if head:
                write(head, frame, lambda p, f: setattr(p, "rotation", p.rotation+2.0*math.sin(phase-.35)))
        elif mode == "waddle":
            if body:
                def waddle(p, f):
                    p.rotation += float(amplitude)*math.sin(phase)
                    p.y -= max(0.0, float(bounce_height))*abs(math.sin(phase))
                    p.x += progress
                    p.y += progress_y
                    if depth_scale:
                        depth = max(.2, min(5.0, 1.0+progress_y*depth_scale))
                        p.scale_x = max(.05, min(8.0, p.scale_x*depth))
                        p.scale_y = max(.05, min(8.0, p.scale_y*depth))
                write(body, frame, waddle)
            if head:
                write(head, frame, lambda p, f: setattr(p, "rotation", p.rotation-2.0*math.sin(phase-.2)))
        elif mode == "idle":
            if body:
                def idle_body(p, f):
                    p.y += 2.0*math.sin(phase)
                    p.scale_y *= 1.0+.012*math.sin(phase)
                write(body, frame, idle_body)
            for slot, a in ((left_arm, 2.0), (right_arm, 2.0)):
                write(slot, frame, lambda p, f, amp=a: setattr(p, "rotation", p.rotation+amp*math.sin(phase)))
            if head: write(head, frame, lambda p, f: setattr(p, "rotation", p.rotation+1.5*math.sin(phase-.4)))
        elif mode in {"nod_yes", "nod_no"}:
            if head:
                local_phase = 2*math.pi*max(1,int(repetitions))*(frame-start)/max(1, end-start)
                if mode == "nod_yes":
                    def nod_yes(p, f):
                        p.y += 3.0*math.sin(local_phase)
                        p.rotation += float(amplitude)*math.sin(local_phase)
                    write(head, frame, nod_yes)
                else:
                    write(head, frame, lambda p, f: setattr(p, "rotation", p.rotation+float(amplitude)*math.sin(local_phase)))
        elif mode == "angry":
            frequency = max(0.01, float(shake_frequency))
            jitter = math.sin(2*math.pi*t*frequency)
            for slot in (body, head):
                if slot:
                    def shake(p, f, j=jitter):
                        p.x += float(amplitude)*j
                        p.y += float(amplitude)*.6*math.cos(2*math.pi*(f-start)*frequency)
                        p.rotation += float(amplitude)*.25*j
                    write(slot, frame, shake)
    if mode == "angry":
        for slot in ("sol_goz", "sag_goz", "agiz"):
            chosen = angry_mouth if slot == "agiz" else angry_right_eye if slot == "sag_goz" else angry_eye
            if not chosen: chosen = _matching_variant(character, slot, "kizgin", "sinirli", "angry")
            source_track = source_tracks.get(slot, AnimationTrack())
            normal = ""
            if slot in character.parts:
                normal = source_track.evaluate(end, interpolation).variant or character.parts[slot].active_variant
            if chosen and _set_expression(instance, character, slot, start, chosen): touched.add(slot)
            if normal: _set_expression(instance, character, slot, end, normal)
            if slot in character.parts: touched.add(slot)
    return touched


def bake_blinks(instance: SceneInstance, character: CharacterDefinition, start: int, end: int,
                fps: int, closed_left: str = "", closed_right: str = "", seed: int | None = None) -> set[str]:
    if end <= start: raise ValueError(tr("ui.baker.07c0fb7c8840"))
    randomizer = random.Random(seed)
    touched: set[str] = set()
    for slot, chosen in (("sol_goz", closed_left), ("sag_goz", closed_right)):
        part = character.parts.get(slot)
        if not part: continue
        closed = chosen or _matching_variant(character, slot, "kapali", "closed", "blink")
        if not closed or not part.variant(closed): continue
        track = _track(instance, slot)
        base_track = AnimationTrack(track.base.copy(), dict(track.keys), dict(track.sprite_keys))
        frame = start+randomizer.randint(max(1, int(2.5*fps)), max(2, int(4.0*fps)))
        while frame < end:
            duration = randomizer.randint(2, 3)
            open_name = _expression_at(instance, character, slot, frame, "ease")
            track.set_sprite_key(frame, closed)
            reopen = min(end, frame+duration)
            track.set_sprite_key(reopen, open_name or base_track.base.variant or part.active_variant)
            touched.add(slot)
            frame = reopen+randomizer.randint(max(1, int(2.5*fps)), max(2, int(4.0*fps)))
    return touched


def _ffmpeg_pcm(path: str | Path, sample_rate: int = 16000):
    import numpy as np
    import imageio_ffmpeg
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-f", "s16le",
               "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(sample_rate), "pipe:1"]
    result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(tr("errors.audio_file_decode", error=detail or result.returncode))
    return np.frombuffer(result.stdout, dtype="<i2").astype(np.float32)/32768.0, sample_rate


def audio_rms_per_frame(path: str | Path, fps: int) -> list[float]:
    """Return normalized RMS values. WAV PCM uses wave/numpy; MP3 and uncommon WAV use ffmpeg."""
    import numpy as np
    source = Path(path)
    samples = None
    rate = 16000
    if source.suffix.casefold() == ".wav":
        try:
            with wave.open(str(source), "rb") as wav:
                channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
                raw = wav.readframes(wav.getnframes())
            if width == 2:
                samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)/32768.0
                if channels > 1: samples = samples.reshape(-1, channels).mean(axis=1)
            else:
                samples, rate = _ffmpeg_pcm(source)
        except (wave.Error, OSError, ValueError):
            samples, rate = _ffmpeg_pcm(source)
    else:
        samples, rate = _ffmpeg_pcm(source)
    if samples is None or len(samples) == 0: return []
    frames_per_chunk = max(1, round(rate/max(1, fps)))
    values = []
    for offset in range(0, len(samples), frames_per_chunk):
        window = samples[offset:offset+frames_per_chunk]
        values.append(float(np.sqrt(np.mean(window*window))) if len(window) else 0.0)
    return values


def bake_lipsync(instance: SceneInstance, character: CharacterDefinition, start: int, end: int,
                 interpolation: str, rms: list[float], low: float, high: float,
                 silent: str = "", middle: str = "", loud: str = "") -> set[str]:
    if "agiz" not in character.parts: raise ValueError(tr("ui.baker.c01ff5c39de2"))
    if end < start: raise ValueError(tr("ui.baker.cffabf494a8d"))
    part = character.parts["agiz"]
    silent = silent or find_variant(character, "agiz", "kapali", "closed")
    middle = middle or find_variant(character, "agiz", "yarim", "normal")
    loud = loud or find_variant(character, "agiz", "acik", "a_sesi", "o_sesi")
    has_sprite_swaps = len(part.variants) > 1
    track = _track(instance, "agiz")
    source_track = AnimationTrack(track.base.copy(), dict(track.keys), dict(track.sprite_keys))
    previous = None
    for frame in range(start, end+1):
        index = frame-start
        volume = rms[index] if 0 <= index < len(rms) else 0.0
        name = silent if volume < low else middle if volume < high else loud
        if has_sprite_swaps and name and part.variant(name) and name != previous:
            track.set_sprite_key(frame, name)
            previous = name
        pose = source_track.evaluate(frame, interpolation)
        openness = 0.0 if volume < low else max(0.0, min(1.0, (volume-low)/max(.001, high-low)))
        pose.scale_y = max(.05, pose.scale_y*(1.0+.24*openness))
        pose.y += 1.6*openness
        track.set_key(frame, pose)
    if has_sprite_swaps and end+1 not in track.sprite_keys:
        track.set_sprite_key(end+1, source_track.evaluate(end+1, interpolation).variant or part.active_variant)
    return {"agiz"}
