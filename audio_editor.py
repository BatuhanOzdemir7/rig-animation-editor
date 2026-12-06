"""Audio trim, gain, speed, and duration-preserving pitch controls."""
from __future__ import annotations

from i18n import tr

import math
import wave
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton,
                             QSlider, QSpinBox, QVBoxLayout, QWidget)

from audio_processing import load_audio_mono


def audio_duration_ms(path: str | Path) -> int:
    source = Path(path)
    if source.suffix.casefold() == ".wav":
        try:
            with wave.open(str(source), "rb") as wav:
                return round(1000*wav.getnframes()/max(1, wav.getframerate()))
        except (OSError, EOFError, wave.Error):
            pass
    samples, rate = load_audio_mono(source)
    return round(1000*len(samples)/max(1, rate))


class AudioEditorDialog(QDialog):
    def __init__(self, source_path: str, parent=None):
        super().__init__(parent)
        self.source_path = source_path
        self.reset_requested = False
        self.setWindowTitle(tr("ui.audio_editor.146bbdbb1311"))
        self.setMinimumWidth(430)
        duration = max(1, audio_duration_ms(source_path))
        layout = QVBoxLayout(self)
        source_label = QLabel(Path(source_path).name); source_label.setWordWrap(True)
        layout.addWidget(source_label)
        form = QFormLayout()
        self.pitch = QSlider(Qt.Orientation.Horizontal)
        self.pitch.setRange(-12, 12); self.pitch.setValue(0)
        self.pitch_label = QLabel(tr("ui.audio_editor.0995afca2740"))
        pitch_row = _widget_row(self.pitch, self.pitch_label)
        form.addRow(tr("ui.audio_editor.c3f3571256ac"), pitch_row)
        self.pitch.valueChanged.connect(self._update_pitch)

        self.speed = QSlider(Qt.Orientation.Horizontal)
        self.speed.setRange(50, 200); self.speed.setValue(100)
        self.speed_label = QLabel(tr("ui.audio_editor.a4159466e6fe"))
        form.addRow(tr("ui.audio_editor.7bb28027b0c8"), _widget_row(self.speed, self.speed_label))
        self.speed.valueChanged.connect(lambda value: self.speed_label.setText(tr("ui.audio_editor.702ae8738077", value0=value/100)))

        self.gain = QSlider(Qt.Orientation.Horizontal)
        self.gain.setRange(0, 200); self.gain.setValue(100)
        self.gain_label = QLabel(tr("ui.audio_editor.21f76805e0cf"))
        form.addRow(tr("ui.audio_editor.91cfb3edc83f"), _widget_row(self.gain, self.gain_label))
        self.gain.valueChanged.connect(lambda value: self.gain_label.setText(tr("ui.audio_editor.be31b04c53d5", value=value)))

        self.trim_start = QSpinBox(); self.trim_start.setRange(0, max(0, duration-1)); self.trim_start.setSuffix(tr("ui.audio_editor.00a8515cd741"))
        self.trim_end = QSpinBox(); self.trim_end.setRange(0, max(0, duration-1)); self.trim_end.setSuffix(tr("ui.audio_editor.00a8515cd741"))
        form.addRow(tr("ui.audio_editor.9b0056c1d7f9"), self.trim_start); form.addRow(tr("ui.audio_editor.edd277bb8182"), self.trim_end)
        layout.addLayout(form)
        note = QLabel(tr("ui.audio_editor.dc4c0c5326e8"))
        note.setWordWrap(True); note.setStyleSheet("color:#9099a8;font-size:10px")
        layout.addWidget(note)
        buttons = QHBoxLayout()
        self.reset_button = QPushButton(tr("ui.audio_editor.be458fef89d9"))
        self.cancel_button = QPushButton(tr("ui.audio_editor.e22e812824bf"))
        self.apply_button = QPushButton(tr("ui.audio_editor.9389045191d0"))
        buttons.addWidget(self.reset_button); buttons.addStretch(1); buttons.addWidget(self.cancel_button); buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)
        self.reset_button.clicked.connect(self._accept_reset)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button.clicked.connect(self.accept)

    def _update_pitch(self, semitones: int) -> None:
        percent = 100*math.pow(2.0, semitones/12.0)
        self.pitch_label.setText(tr("ui.audio_editor.df42f80e91c3", semitones=semitones, percent=percent))

    def _accept_reset(self) -> None:
        self.reset_requested = True
        self.accept()

    def values(self) -> dict:
        return {"pitch_semitones": self.pitch.value(), "speed": self.speed.value()/100.0,
                "gain": self.gain.value()/100.0, "trim_start_ms": self.trim_start.value(),
                "trim_end_ms": self.trim_end.value()}


def _widget_row(control, value_label: QLabel):
    row = QWidget()
    layout = QHBoxLayout(row); layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(control, 1); layout.addWidget(value_label)
    return row
