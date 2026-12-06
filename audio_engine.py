"""Audio facade shared by recording, preview, lip-sync, and file processing."""
from __future__ import annotations

from PyQt6.QtMultimedia import (QAudio, QAudioFormat, QAudioOutput, QAudioSource,
                                QMediaDevices, QMediaPlayer)

from audio_processing import SAMPLE_RATE, load_audio_mono, process_audio_file

__all__ = ["QAudio", "QAudioFormat", "QAudioOutput", "QAudioSource", "QMediaDevices",
           "QMediaPlayer", "SAMPLE_RATE", "load_audio_mono", "process_audio_file"]
