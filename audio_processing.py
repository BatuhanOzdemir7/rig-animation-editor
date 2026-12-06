"""Non-destructive mono PCM loading, phase-vocoder pitch shift, and WAV rendering."""
from __future__ import annotations

from i18n import tr

import subprocess
import wave
from pathlib import Path

import numpy as np


SAMPLE_RATE = 44100


def _ffmpeg_decode(path: str | Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    import imageio_ffmpeg
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-f", "s16le",
               "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(sample_rate), "pipe:1"]
    result = subprocess.run(command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(tr("errors.audio_decode", error=detail or result.returncode))
    return np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0


def load_audio_mono(path: str | Path, sample_rate: int = SAMPLE_RATE) -> tuple[np.ndarray, int]:
    source = Path(path)
    if source.suffix.casefold() != ".wav":
        return _ffmpeg_decode(source, sample_rate), sample_rate
    try:
        with wave.open(str(source), "rb") as wav:
            channels, width, native_rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
            raw = wav.readframes(wav.getnframes())
        if width != 2:
            return _ffmpeg_decode(source, sample_rate), sample_rate
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        if native_rate != sample_rate and len(samples):
            from scipy.signal import resample_poly
            import math
            divisor = math.gcd(native_rate, sample_rate)
            samples = resample_poly(samples, sample_rate // divisor, native_rate // divisor).astype(np.float32)
        return samples, sample_rate
    except (OSError, EOFError, wave.Error, ValueError):
        return _ffmpeg_decode(source, sample_rate), sample_rate


def _fit_length(samples: np.ndarray, length: int) -> np.ndarray:
    if length <= 0: return np.empty(0, dtype=np.float32)
    if len(samples) >= length: return samples[:length].astype(np.float32, copy=False)
    return np.pad(samples, (0, length-len(samples))).astype(np.float32, copy=False)


def _phase_vocoder_stretch(samples: np.ndarray, rate: float) -> np.ndarray:
    """Stretch time by 1/rate while approximately preserving the input pitch."""
    if len(samples) < 128 or abs(rate-1.0) < 1e-6:
        return samples.astype(np.float32, copy=True)
    from scipy import signal
    n_fft = min(2048, 2 ** int(np.floor(np.log2(len(samples)))))
    n_fft = max(128, n_fft)
    hop = max(1, n_fft // 4)
    _, _, spectrum = signal.stft(samples, nperseg=n_fft, noverlap=n_fft-hop,
                                 boundary="zeros", padded=True)
    if spectrum.shape[1] < 2:
        return samples.astype(np.float32, copy=True)
    time_steps = np.arange(0, spectrum.shape[1]-1, rate, dtype=np.float64)
    phase_advance = 2*np.pi*hop*np.arange(spectrum.shape[0], dtype=np.float64)/n_fft
    output = np.zeros((spectrum.shape[0], len(time_steps)), dtype=np.complex128)
    phase = np.angle(spectrum[:, 0])
    for column, step in enumerate(time_steps):
        left = int(step)
        fraction = step-left
        first = spectrum[:, left]
        second = spectrum[:, min(left+1, spectrum.shape[1]-1)]
        magnitude = (1.0-fraction)*np.abs(first) + fraction*np.abs(second)
        output[:, column] = magnitude*np.exp(1j*phase)
        delta = np.angle(second)-np.angle(first)-phase_advance
        delta -= 2*np.pi*np.round(delta/(2*np.pi))
        phase += phase_advance+delta
    _, stretched = signal.istft(output, nperseg=n_fft, noverlap=n_fft-hop,
                                input_onesided=True, boundary=True)
    target = max(1, round(len(samples)/rate))
    return _fit_length(stretched, target)


def process_audio_file(source: str | Path, destination: str | Path, *, pitch_semitones: int = 0,
                       speed: float = 1.0, gain: float = 1.0,
                       trim_start_ms: int = 0, trim_end_ms: int = 0) -> Path:
    """Render a fresh 16-bit WAV; the source file is never modified."""
    samples, sample_rate = load_audio_mono(source, SAMPLE_RATE)
    if not len(samples): raise ValueError(tr("ui.audio_processing.8ca36a49d1d0"))
    trim_first = max(0, round(trim_start_ms*sample_rate/1000))
    trim_last = max(0, round(trim_end_ms*sample_rate/1000))
    if trim_first+trim_last >= len(samples): raise ValueError(tr("ui.audio_processing.e0afed86f32f"))
    first = trim_first
    last = len(samples)-trim_last
    samples = samples[first:last]
    if not len(samples): raise ValueError(tr("ui.audio_processing.e0afed86f32f"))
    trimmed_length = len(samples)

    pitch_factor = 2.0 ** (max(-12, min(12, int(pitch_semitones))) / 12.0)
    if abs(pitch_factor-1.0) > 1e-6:
        from scipy.signal import resample
        shifted = resample(samples, max(1, round(len(samples)/pitch_factor))).astype(np.float32)
        samples = _phase_vocoder_stretch(shifted, 1.0/pitch_factor)
        # Restore the exact trimmed duration after the phase-vocoder boundary padding.
        samples = _fit_length(samples, trimmed_length)

    speed = max(.5, min(2.0, float(speed)))
    if abs(speed-1.0) > 1e-6:
        from scipy.signal import resample
        samples = resample(samples, max(1, round(len(samples)/speed))).astype(np.float32)
    samples = np.clip(samples*max(0.0, min(2.0, float(gain))), -1.0, 1.0)
    pcm = np.round(samples*32767.0).astype("<i2")
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return target
