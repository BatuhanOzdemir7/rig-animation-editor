
from i18n import tr
"""Shared small UI construction helpers."""
from PyQt6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QPushButton, QWidget

def spinbox(value: float = 0, minimum: float = -10000, maximum: float = 10000) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(minimum, maximum)
    box.setDecimals(2)
    box.setSingleStep(1.0)
    box.setValue(value)
    return box


def resettable_field(box: QWidget, reset_callback) -> QWidget:
    container = QWidget()
    row = QHBoxLayout(container); row.setContentsMargins(0, 0, 0, 0); row.setSpacing(4)
    row.addWidget(box, 1)
    button = QPushButton(tr("ui.ui_helpers.ebe44c9621a1"))
    button.setToolTip(tr("ui.ui_helpers.6b25f69feceb"))
    button.setFixedWidth(29)
    button.clicked.connect(reset_callback)
    row.addWidget(button)
    return container


