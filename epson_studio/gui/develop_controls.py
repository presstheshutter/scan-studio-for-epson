# SPDX-License-Identifier: GPL-3.0-or-later
"""Extracted orientation and develop slider group builders for Tab 2 DevelopPanel."""
from __future__ import annotations

from typing import Any, Callable

from PyQt5.QtCore import Qt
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
    sld_fine = QSlider(Qt.Horizontal)
    sld_fine.setRange(-150, 150)
    sld_fine.valueChanged.connect(on_fine_slider)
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

    def _make_slider(lo: int, hi: int, val: int) -> QSlider:
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        s.valueChanged.connect(lambda _: on_edited_debounced())
        return s

    sld_exp = _make_slider(-250, 250, 0)
    sld_con = _make_slider(50, 180, 100)
    sld_temp = _make_slider(-50, 50, 0)
    sld_tint = _make_slider(-50, 50, 0)
    sld_sat = _make_slider(0, 200, 100)
    sld_sharp = _make_slider(0, 150, 0)
    sld_ir = _make_slider(10, 100, 55)
    chk_ir = QCheckBox("IR v3 먼지·스크래치 복원")
    chk_ir.setChecked(True)
    chk_ir.toggled.connect(lambda _: on_edited_immediate())

    for lbl, w in (
        ("노출 (EV):", sld_exp),
        ("대비:", sld_con),
        ("색온도:", sld_temp),
        ("틴트:", sld_tint),
        ("채도:", sld_sat),
        ("선명도:", sld_sharp),
    ):
        form.addRow(lbl, w)
    form.addRow(chk_ir)
    form.addRow("IR 민감도:", sld_ir)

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
        "chk_ir": chk_ir,
    }
