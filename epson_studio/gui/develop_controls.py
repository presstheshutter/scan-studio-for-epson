# SPDX-License-Identifier: GPL-3.0-or-later
"""Extracted orientation and develop slider group builders for Tab 2 DevelopPanel."""
from __future__ import annotations

from typing import Any, Callable

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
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

from ..i18n import tr
from .theme import MONO_FONT, TEXT_DISABLED, TEXT_PRIMARY, TEXT_SECONDARY

CONTRAST_UI_MIN = -80    # internal RenderParams.contrast = 1.80 (lower contrast)
CONTRAST_UI_MAX = 50     # internal RenderParams.contrast = 0.50 (higher contrast)
CONTRAST_UI_DEFAULT = 0  # internal RenderParams.contrast = 1.00 (neutral)


class ResettableSlider(QSlider):
    """Flat Neutral Grey QSlider with zero-tick, neutral range indicator, and double-click reset."""

    resetTriggered = pyqtSignal()

    def __init__(self, orientation: Qt.Orientation, default_value: int = 0, parent=None) -> None:
        super().__init__(orientation, parent)
        self._default_value = int(default_value)
        self._hovered = False
        self.setMinimumHeight(18)
        self.setToolTip(tr("dev.slider_reset_tip"))

    def retranslate_ui(self) -> None:
        self.setToolTip(tr("dev.slider_reset_tip"))

    def default_value(self) -> int:
        return self._default_value

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        if self.orientation() != Qt.Horizontal:
            super().paintEvent(event)
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        w = float(self.width())
        cy = float(self.height()) * 0.5
        pad = 6.0
        track_l = pad
        track_r = max(track_l + 1.0, w - pad)
        span_px = track_r - track_l
        lo = self.minimum()
        hi = self.maximum()
        val_span = max(1, hi - lo)

        def _val_to_x(v: int) -> float:
            frac = max(0.0, min(1.0, float(v - lo) / float(val_span)))
            return track_l + frac * span_px

        enabled = self.isEnabled()
        # Base 2px neutral track
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#383838" if enabled else "#282828"))
        p.drawRoundedRect(QRectF(track_l, cy - 1.0, span_px, 2.0), 1.0, 1.0)

        # Default tick mark (subtle center-zero marker when default lies strictly inside range)
        def_clamped = max(lo, min(hi, self._default_value))
        def_x = _val_to_x(def_clamped)
        if lo < def_clamped < hi:
            p.setPen(QPen(QColor("#666666" if enabled else "#3c3c3c"), 1.0))
            p.drawLine(QPointF(def_x, cy - 4.0), QPointF(def_x, cy + 4.0))

        # Neutral grey range indicator between default tick and thumb (NO blue fill)
        val_x = _val_to_x(self.value())
        x0, x1 = (def_x, val_x) if def_x <= val_x else (val_x, def_x)
        if x1 - x0 >= 0.5:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#808080" if enabled else "#444444"))
            p.drawRoundedRect(QRectF(x0, cy - 1.0, x1 - x0, 2.0), 1.0, 1.0)

        # Minimal solid circular handle
        rad = 5.5 if (self._hovered or self.isSliderDown()) and enabled else 4.8
        if not enabled:
            handle_fill = QColor(TEXT_DISABLED)
        elif self._hovered or self.isSliderDown():
            handle_fill = QColor("#ffffff")
        else:
            handle_fill = QColor("#d0d0d0")
        p.setBrush(handle_fill)
        p.setPen(QPen(QColor("#1e1e1e"), 1.0))
        p.drawEllipse(QPointF(val_x, cy), rad, rad)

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


def _apply_readout_style(lbl: QLabel, is_modified: bool) -> None:
    color = "#f0f0f0" if is_modified else TEXT_SECONDARY
    weight = "bold" if is_modified else "normal"
    lbl.setStyleSheet(
        f"color: {color}; font-family: '{MONO_FONT}'; font-size: 11px; font-weight: {weight};"
    )


def build_orient_group(
    on_rotate: Callable[[int], Any],
    on_edited_immediate: Callable[[], Any],
    on_fine_slider: Callable[[int], Any],
    on_fine_spin: Callable[[float], Any],
    on_fine_reset: Callable[[], Any],
) -> tuple[QGroupBox, dict[str, Any]]:
    """Build the rotation & flip QGroupBox and return (group_box, widget_refs)."""
    grp = QGroupBox(tr("dev.orient_group"))
    v = QVBoxLayout(grp)
    v.setContentsMargins(6, 6, 6, 6)
    v.setSpacing(5)

    row_90 = QHBoxLayout()
    row_90.setSpacing(3)
    for txt, deg in (("↺ 90°", -90), ("↻ 90°", 90), ("180°", 180)):
        b = QPushButton(txt)
        b.setStyleSheet("padding: 3px 5px; font-size: 11px;")
        b.clicked.connect(lambda _=False, d=deg: on_rotate(d))
        row_90.addWidget(b)
    v.addLayout(row_90)

    chk_flip = QCheckBox(tr("dev.flip_h"))
    chk_flip.toggled.connect(lambda _: on_edited_immediate())
    v.addWidget(chk_flip)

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
    spin_fine.setFixedWidth(60)
    spin_fine.setStyleSheet(f"font-family: '{MONO_FONT}'; font-size: 11px;")
    spin_fine.valueChanged.connect(on_fine_spin)
    btn_fine_rst = QPushButton("0°")
    btn_fine_rst.setFixedWidth(30)
    btn_fine_rst.setStyleSheet("padding: 2px 3px; font-size: 11px;")
    btn_fine_rst.clicked.connect(on_fine_reset)
    row_fine.addWidget(sld_fine, stretch=1)
    row_fine.addWidget(spin_fine)
    row_fine.addWidget(btn_fine_rst)
    v.addLayout(row_fine)

    row_border = QHBoxLayout()
    row_border.setSpacing(6)
    lbl_border = QLabel(tr("dev.border_label"))
    lbl_border.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
    row_border.addWidget(lbl_border)
    combo_border = QComboBox()
    combo_border.addItem(tr("dev.border_black_fill"), "black_fill")
    combo_border.addItem(tr("dev.border_auto_crop"), "auto_crop")
    combo_border.currentIndexChanged.connect(lambda _: on_edited_immediate())
    row_border.addWidget(combo_border, stretch=1)
    v.addLayout(row_border)

    def retranslate() -> None:
        grp.setTitle(tr("dev.orient_group"))
        chk_flip.setText(tr("dev.flip_h"))
        sld_fine.retranslate_ui()
        lbl_border.setText(tr("dev.border_label"))
        for i in range(combo_border.count()):
            data = str(combo_border.itemData(i) or "")
            if data == "black_fill":
                combo_border.setItemText(i, tr("dev.border_black_fill"))
            elif data == "auto_crop":
                combo_border.setItemText(i, tr("dev.border_auto_crop"))

    return grp, {
        "chk_flip": chk_flip,
        "sld_fine": sld_fine,
        "spin_fine": spin_fine,
        "combo_border": combo_border,
        "retranslate": retranslate,
    }


def build_develop_group(
    on_edited_debounced: Callable[[], Any],
    on_edited_immediate: Callable[[], Any],
    on_reset: Callable[[], Any],
) -> tuple[QGroupBox, dict[str, Any]]:
    """Build the develop & IR sliders QGroupBox and return (group_box, widget_refs)."""
    grp = QGroupBox(tr("dev.group_title"))
    form = QFormLayout(grp)
    form.setContentsMargins(6, 6, 6, 6)
    form.setHorizontalSpacing(6)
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
        _apply_readout_style(lbl_val, is_modified=False)

        def _on_val(v: int) -> None:
            lbl_val.setText(formatter(v))
            _apply_readout_style(lbl_val, is_modified=(v != val))
            on_edited_debounced()

        def _on_reset() -> None:
            cur = s.value()
            lbl_val.setText(formatter(cur))
            _apply_readout_style(lbl_val, is_modified=(cur != val))
            on_edited_immediate()

        s.valueChanged.connect(_on_val)
        s.resetTriggered.connect(_on_reset)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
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
    chk_ir = QCheckBox(tr("dev.chk_ir"))
    chk_ir.setChecked(True)
    chk_ir.toggled.connect(lambda _: on_edited_immediate())

    slider_specs = (
        (sld_exp, lbl_exp, fmt_ev, 0),
        (sld_con, lbl_con, fmt_signed, CONTRAST_UI_DEFAULT),
        (sld_temp, lbl_temp, fmt_signed, 0),
        (sld_tint, lbl_tint, fmt_signed, 0),
        (sld_sat, lbl_sat, fmt_ratio, 100),
        (sld_sharp, lbl_sharp, fmt_ratio, 0),
        (sld_ir, lbl_ir, fmt_ratio, 55),
    )

    def refresh_labels() -> None:
        for sld, lbl_w, fmt, def_v in slider_specs:
            cur = sld.value()
            lbl_w.setText(fmt(cur))
            _apply_readout_style(lbl_w, is_modified=(cur != def_v))

    row_labels: list[tuple[QLabel, str]] = []
    for key, row in (
        ("dev.exp", row_exp),
        ("dev.con", row_con),
        ("dev.temp", row_temp),
        ("dev.tint", row_tint),
        ("dev.sat", row_sat),
        ("dev.sharp", row_sharp),
    ):
        lbl_w = QLabel(tr(key))
        lbl_w.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 11px;")
        form.addRow(lbl_w, row)
        row_labels.append((lbl_w, key))
    form.addRow(chk_ir)
    lbl_ir_t = QLabel(tr("dev.ir_sens"))
    lbl_ir_t.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 11px;")
    form.addRow(lbl_ir_t, row_ir)
    row_labels.append((lbl_ir_t, "dev.ir_sens"))

    btn_reset = QPushButton(tr("dev.btn_reset"))
    btn_reset.clicked.connect(on_reset)
    form.addRow(btn_reset)

    def retranslate() -> None:
        grp.setTitle(tr("dev.group_title"))
        for lbl_w, key in row_labels:
            lbl_w.setText(tr(key))
        chk_ir.setText(tr("dev.chk_ir"))
        btn_reset.setText(tr("dev.btn_reset"))
        for sld, *_rest in slider_specs:
            sld.retranslate_ui()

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
        "retranslate": retranslate,
        "chk_ir": chk_ir,
    }
