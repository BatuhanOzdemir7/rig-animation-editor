"""Parameter dialog for keyframe-based animation generation."""
from __future__ import annotations

from i18n import tr

from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QFormLayout, QLabel, QSpinBox, QVBoxLayout)

from models import CharacterDefinition


class AnimationBakerDialog(QDialog):
    def __init__(self, character: CharacterDefinition, start: int, end: int,
                 fps: int, audio_path: str = "", parent=None,
                 audio_range: tuple[int, int] | None = None):
        super().__init__(parent)
        self.character = character
        self.audio_range = audio_range
        self.setWindowTitle(tr("ui.baker_dialog.8cb0cdc44cef"))
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.mode = QComboBox()
        for title_key, mode in (("baker.mode_walk", "walk"), ("baker.mode_run", "run"),
                                ("baker.mode_waddle", "waddle"), ("baker.mode_idle", "idle"),
                                ("baker.mode_nod_yes", "nod_yes"), ("baker.mode_nod_no", "nod_no"),
                                ("baker.mode_angry", "angry"), ("baker.mode_blink", "blink"),
                                ("baker.mode_lipsync", "lipsync")):
            self.mode.addItem(tr(title_key), mode)
        form.addRow(tr("ui.baker_dialog.54e55461cc50"), self.mode)
        self.start = QSpinBox(); self.start.setRange(0, 35999); self.start.setValue(max(0, start))
        self.end = QSpinBox(); self.end.setRange(1, 36000); self.end.setValue(max(start+1, end))
        self.mode.currentIndexChanged.connect(self._update_mode_range)
        form.addRow(tr("ui.baker_dialog.6549ea545d27"), self.start); form.addRow(tr("ui.baker_dialog.7f0959990027"), self.end)
        self.period = QSpinBox(); self.period.setRange(2, 240); self.period.setValue(max(2, fps*2))
        form.addRow(tr("ui.baker_dialog.b8d32d3010e0"), self.period)
        self.step_width = QDoubleSpinBox(); self.step_width.setRange(0, 5000); self.step_width.setValue(48); self.step_width.setSuffix(tr("ui.baker_dialog.68fbcb59b8e1"))
        form.addRow(tr("ui.baker_dialog.197f7361ab72"), self.step_width)
        self.knee_ratio = QDoubleSpinBox(); self.knee_ratio.setRange(.1,2.0); self.knee_ratio.setSingleStep(.1)
        self.knee_ratio.setValue(1.0); self.knee_ratio.setSuffix(tr("ui.baker_dialog.f86fadc763d3"))
        form.addRow(tr("ui.baker_dialog.6a46984593cc"), self.knee_ratio)
        self.depth_scale = QDoubleSpinBox(); self.depth_scale.setRange(0,.02); self.depth_scale.setDecimals(4)
        self.depth_scale.setSingleStep(.0005); self.depth_scale.setValue(.0008)
        form.addRow(tr("ui.baker_dialog.5a87286f2ab7"), self.depth_scale)
        self.in_place = QCheckBox(tr("ui.baker_dialog.02d38697bad0")); self.in_place.setChecked(True); form.addRow(tr("ui.baker_dialog.94418b973d19"), self.in_place)
        self.amplitude = QDoubleSpinBox(); self.amplitude.setRange(0, 30); self.amplitude.setValue(8); self.amplitude.setSuffix(tr("ui.baker_dialog.1fdb9cd9f82e"))
        form.addRow(tr("ui.baker_dialog.3b280944c096"), self.amplitude)
        self.bounce_height = QDoubleSpinBox(); self.bounce_height.setRange(0, 100)
        self.bounce_height.setValue(7); self.bounce_height.setSuffix(tr("ui.baker_dialog.647308ef426e"))
        form.addRow(tr("ui.baker_dialog.7b592c9b46cd"), self.bounce_height)
        self.shake_frequency = QDoubleSpinBox(); self.shake_frequency.setRange(.01, 5.0)
        self.shake_frequency.setDecimals(2); self.shake_frequency.setSingleStep(.05)
        self.shake_frequency.setValue(.43); self.shake_frequency.setSuffix(tr("ui.baker_dialog.0055c661844f"))
        form.addRow(tr("ui.baker_dialog.6a2f14b77875"), self.shake_frequency)
        form.addRow(QLabel(tr("ui.baker_dialog.f775ea99477b")))
        self.silent_mouth = self._variants("agiz", "kapali", "closed")
        self.middle_mouth = self._variants("agiz", "yarim", "normal")
        self.loud_mouth = self._variants("agiz", "acik", "a_sesi", "o_sesi")
        form.addRow(tr("ui.baker_dialog.c4320b5cd309"), self.silent_mouth)
        form.addRow(tr("ui.baker_dialog.da7752148664"), self.middle_mouth)
        form.addRow(tr("ui.baker_dialog.c48456a2cca0"), self.loud_mouth)
        self.left_closed = self._variants("sol_goz", "kapali", "closed", "blink")
        self.right_closed = self._variants("sag_goz", "kapali", "closed", "blink")
        form.addRow(tr("ui.baker_dialog.a9a382528352"), self.left_closed)
        form.addRow(tr("ui.baker_dialog.1cd74ac31a4d"), self.right_closed)
        self.angry_eye = self._variants("sol_goz", "kizgin", "sinirli", "angry")
        self.angry_right_eye = self._variants("sag_goz", "kizgin", "sinirli", "angry")
        self.angry_mouth = self._variants("agiz", "kizgin", "sinirli", "angry")
        form.addRow(tr("ui.baker_dialog.d22cc54400a1"), self.angry_eye)
        form.addRow(tr("ui.baker_dialog.7d1d5c86ae62"), self.angry_right_eye)
        form.addRow(tr("ui.baker_dialog.5d88349d8e87"), self.angry_mouth)
        self.low = QDoubleSpinBox(); self.low.setRange(0, 1); self.low.setDecimals(3); self.low.setSingleStep(.01); self.low.setValue(.035)
        self.high = QDoubleSpinBox(); self.high.setRange(0, 1); self.high.setDecimals(3); self.high.setSingleStep(.01); self.high.setValue(.11)
        form.addRow(tr("ui.baker_dialog.ba88bded42ea"), self.low); form.addRow(tr("ui.baker_dialog.ed874a5e2926"), self.high)
        self.audio_label = QLabel(audio_path or tr("baker.no_attached_audio"))
        self.audio_label.setWordWrap(True)
        form.addRow(tr("ui.baker_dialog.c94721565759"), self.audio_label)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        lipsync_index = self.mode.findData("lipsync")
        if not audio_path and lipsync_index >= 0:
            self.mode.model().item(lipsync_index).setEnabled(False)
        self._update_mode_range()

    def _update_mode_range(self, *_args) -> None:
        lipsync = self.mode.currentData() == "lipsync"
        if lipsync and self.audio_range:
            start, end = self.audio_range
            self.start.setValue(max(0, start)); self.end.setValue(max(start+1, end))
        self.start.setEnabled(not lipsync)
        self.end.setEnabled(not lipsync)

    def _variants(self, slot: str, *keywords: str) -> QComboBox:
        combo = QComboBox(); combo.addItem(tr("ui.baker_dialog.f6da0e30646c"), "")
        part = self.character.parts.get(slot)
        if part:
            for variant in part.variants: combo.addItem(variant.name, variant.name)
            for keyword in keywords:
                match = next((v.name for v in part.variants if keyword.casefold() in v.name.casefold()), None)
                if match:
                    combo.setCurrentIndex(combo.findData(match)); break
        return combo

    def values(self) -> dict:
        return {"mode": self.mode.currentData(), "start": self.start.value(), "end": self.end.value(),
                "period": self.period.value(), "step_width": self.step_width.value(),
                "knee_ratio": self.knee_ratio.value(), "depth_scale": self.depth_scale.value(),
                "in_place": self.in_place.isChecked(), "amplitude": self.amplitude.value(),
                "bounce_height": self.bounce_height.value(), "shake_frequency": self.shake_frequency.value(),
                "silent": self.silent_mouth.currentData(), "middle": self.middle_mouth.currentData(),
                "loud": self.loud_mouth.currentData(), "left_closed": self.left_closed.currentData(),
                "right_closed": self.right_closed.currentData(), "angry_eye": self.angry_eye.currentData(),
                "angry_right_eye": self.angry_right_eye.currentData(),
                "angry_mouth": self.angry_mouth.currentData(), "low": self.low.value(), "high": self.high.value()}
