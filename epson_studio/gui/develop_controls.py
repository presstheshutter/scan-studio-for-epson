# SPDX-License-Identifier: GPL-3.0-or-later
"""Extracted orientation and develop slider group builders for Tab 2 DevelopPanel."""
from __future__ import annotations

from typing import Any, Callable

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from .theme import MONO_FONT

CONTRAST_UI_MIN = -80    # internal RenderParams.contrast = 1.80 (lower contrast)
CONTRAST_UI_MAX = 50     # internal RenderParams.contrast = 0.50 (higher contrast)
CONTRAST_UI_DEFAULT = 0  # internal RenderParams.contrast = 1.00 (neutral)


class ResettableSlider(QSlider):
    """Horizontal/vertical QSlider that resets to its default value on left double-click."""

    resetTriggered = pyqtSignal()

    def __init__(self, orientation: Qt.Orientation, default_value: int = 0, parent=None) -> None:
        super().__init__(orientation, parent)
        self._default_value = int(default_value)
        self.setToolTip("더블클릭: 기본값으로 초기화")

    def default_value(self) -> int:
        return self._default_value

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.setSliderDown(False)
            target = max(self.minimum(), min(self.maximum(), self._default_value))
            self.setValue(target)
            self.resetTriggered.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def contrast_slider_to_param(slider_val: int) -> float:
    """Map UI contrast slider (-80..+50, left=less, right=more) to RenderParams.contrast (1.80..0.50)."""
    clamped = max(CONTRAST_UI_MIN, min(CONTRAST_UI_MAX, int(slider_val)))
    return round((100 - clamped) / 100.0, 2)


def contrast_param_to_slider(contrast: float) -> int:
    """Map internal RenderParams.contrast (0.50..1.80) to UI contrast slider (-80..+50)."""
    raw = int(round((1.0 - float(contrast)) * 100.0))
    return max(CONTRAST_UI_MIN, min(CONTRAST_UI_MAX, raw))


def build_orient_group(
    on_rotate: Callable[[int], Any],
    on_edited_immediate: Callable[[], Any],
    on_fine_slider: Callable[[int], Any],
    on_fine_spin: Callable[[float], Any],
    on_fine_reset: Callable[[], Any],
) -> tuple[QGroupBox, dict[str, Any]]:
    """Build the rotation & flip QGroupBox and return (group_box, widget_refs)."""
    grp = QGroupBox("회전 && 반전")
    v = QVBoxLayout(grp)
    v.setContentsMargins(6, 6, 6, 6)
    v.setSpacing(5)

    row_90 = QHBoxLayout()
    row_90.setSpacing(4)
    for txt, deg in (("↺ 90°", -90), ("↻ 90°", 90), ("180°", 180)):
        b = QPushButton(txt)
        b.setStyleSheet("padding: 4px 6px;")
        b.clicked.connect(lambda _=False, d=deg: on_rotate(d))
        row_90.addWidget(b)
    chk_flip = QCheckBox("좌우 반전")
    chk_flip.toggled.connect(lambda _: on_edited_immediate())
    row_90.addWidget(chk_flip)
    v.addLayout(row_90)

    row_fine = QHBoxLayout()
    row_fine.setSpacing(4)
    sld_fine = ResettableSlider(Qt.Horizontal, default_value=0)
    sld_fine.setRange(-150, 150)
    sld_fine.valueChanged.connect(on_fine_slider)
    sld_fine.resetTriggered.connect(on_fine_reset)
    spin_fine = QDoubleSpinBox()
    spin_fine.setRange(-15.0, 15.0)
    spin_fine.setSingleStep(0.1)
    spin_fine.setDecimals(1)
    spin_fine.setSuffix("°")
    spin_fine.setFixedWidth(68)
    spin_fine.valueChanged.connect(on_fine_spin)
    btn_fine_rst = QPushButton("0°")
    btn_fine_rst.setFixedWidth(34)
    btn_fine_rst.setStyleSheet("padding: 3px 4px;")
    btn_fine_rst.clicked.connect(on_fine_reset)
    row_fine.addWidget(sld_fine, stretch=1)
    row_fine.addWidget(spin_fine)
    row_fine.addWidget(btn_fine_rst)
    v.addLayout(row_fine)

    row_border = QHBoxLayout()
    row_border.setSpacing(6)
    row_border.addWidget(QLabel("회전 여백:"))
    combo_border = QComboBox()
    combo_border.addItem("검은 여백 채우기", "black_fill")
    combo_border.addItem("자동 크롭", "auto_crop")
    combo_border.currentIndexChanged.connect(lambda _: on_edited_immediate())
    row_border.addWidget(combo_border, stretch=1)
    v.addLayout(row_border)

    return grp, {
        "chk_flip": chk_flip,
        "sld_fine": sld_fine,
        "spin_fine": spin_fine,
        "combo_border": combo_border,
    }


def build_develop_group(
    on_edited_debounced: Callable[[], Any],
    on_edited_immediate: Callable[[], Any],
    on_reset: Callable[[], Any],
) -> tuple[QGroupBox, dict[str, Any]]:
    """Build the develop & IR sliders QGroupBox and return (group_box, widget_refs)."""
    grp = QGroupBox("현상 && IR 보정")
    form = QFormLayout(grp)
    form.setContentsMargins(6, 6, 6, 6)
    form.setVerticalSpacing(4)

    def _make_slider(
        lo: int, hi: int, val: int, formatter: Callable[[int], str]
    ) -> tuple[QSlider, QLabel, QHBoxLayout]:
        s = ResettableSlider(Qt.Horizontal, default_value=val)
        s.setRange(lo, hi)
        s.setValue(val)
        lbl_val = QLabel(formatter(val))
        lbl_val.setFixedWidth(44)
        lbl_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_val.setStyleSheet(
            f"color: #cbd5e1; font-family: '{MONO_FONT}'; font-size: 11px;"
        )

        def _on_val(v: int) -> None:
            lbl_val.setText(formatter(v))
            on_edited_debounced()

        def _on_reset() -> None:
            lbl_val.setText(formatter(s.value()))
            on_edited_immediate()

        s.valueChanged.connect(_on_val)
        s.resetTriggered.connect(_on_reset)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(s, stretch=1)
        row.addWidget(lbl_val)
        return s, lbl_val, row

    fmt_ev: Callable[[int], str] = lambda v: f"{v / 100.0:+.2f}"
    fmt_signed: Callable[[int], str] = lambda v: f"{v:+d}" if v != 0 else "0"
    fmt_ratio: Callable[[int], str] = lambda v: f"{v / 100.0:.2f}"

    sld_exp, lbl_exp, row_exp = _make_slider(-250, 250, 0, fmt_ev)
    sld_con, lbl_con, row_con = _make_slider(CONTRAST_UI_MIN, CONTRAST_UI_MAX, CONTRAST_UI_DEFAULT, fmt_signed)
    sld_temp, lbl_temp, row_temp = _make_slider(-50, 50, 0, fmt_signed)
    sld_tint, lbl_tint, row_tint = _make_slider(-50, 50, 0, fmt_signed)
    sld_sat, lbl_sat, row_sat = _make_slider(0, 200, 100, fmt_ratio)
    sld_sharp, lbl_sharp, row_sharp = _make_slider(0, 150, 0, fmt_ratio)
    sld_ir, lbl_ir, row_ir = _make_slider(10, 100, 55, fmt_ratio)
    chk_ir = QCheckBox("IR v3 먼지·스크래치 복원")
    chk_ir.setChecked(True)
    chk_ir.toggled.connect(lambda _: on_edited_immediate())

    slider_specs = (
        (sld_exp, lbl_exp, fmt_ev),
        (sld_con, lbl_con, fmt_signed),
        (sld_temp, lbl_temp, fmt_signed),
        (sld_tint, lbl_tint, fmt_signed),
        (sld_sat, lbl_sat, fmt_ratio),
        (sld_sharp, lbl_sharp, fmt_ratio),
        (sld_ir, lbl_ir, fmt_ratio),
    )

    def refresh_labels() -> None:
        for sld, lbl_w, fmt in slider_specs:
            lbl_w.setText(fmt(sld.value()))

    for lbl, row in (
        ("노출 (EV):", row_exp),
        ("대비:", row_con),
        ("색온도:", row_temp),
        ("틴트:", row_tint),
        ("채도:", row_sat),
        ("선명도:", row_sharp),
    ):
        form.addRow(lbl, row)
    form.addRow(chk_ir)
    form.addRow("IR 민감도:", row_ir)

    btn_reset = QPushButton("보정값 초기화")
    btn_reset.clicked.connect(on_reset)
    form.addRow(btn_reset)

    return grp, {
        "sld_exp": sld_exp,
        "sld_con": sld_con,
        "sld_temp": sld_temp,
        "sld_tint": sld_tint,
        "sld_sat": sld_sat,
        "sld_sharp": sld_sharp,
        "sld_ir": sld_ir,
        "lbl_exp": lbl_exp,
        "lbl_con": lbl_con,
        "lbl_temp": lbl_temp,
        "lbl_tint": lbl_tint,
        "lbl_sat": lbl_sat,
        "lbl_sharp": lbl_sharp,
        "lbl_ir": lbl_ir,
        "refresh_labels": refresh_labels,
        "chk_ir": chk_ir,
    }
