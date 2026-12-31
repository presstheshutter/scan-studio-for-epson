# SPDX-License-Identifier: GPL-3.0-or-later
"""Compact modal dialog for film-type + cols x rows custom grid frame generation."""
from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..custom_grid import (
    FILM_GRID_PRESETS,
    CustomGridPlan,
    build_custom_grid_boxes,
    get_film_grid_preset,
    get_film_grid_preset_label,
)
from ..frame_geometry import MIN_FRAME_SIZE_MM
from ..i18n import tr
from ..view_transform import format_view_orientation_summary
from .session_settings import load_custom_grid_settings, save_custom_grid_settings
from .theme import DARK_STYLESHEET, STATUS_WARN, TEXT_SECONDARY


class CustomGridDialog(QDialog):
    """Modal dialog generating a centered custom frame grid aligned to the active D4 view."""

    def __init__(
        self,
        *,
        bed_w_mm: float,
        bed_h_mm: float,
        view_rotation_deg: int = 270,
        flip_horizontal: bool = False,
        option_unit: str = "tpu",
        settings: Optional[Any] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("grid.title"))
        self.setModal(True)
        self.resize(390, 340)
        self.setStyleSheet(DARK_STYLESHEET)

        self._bed_w_mm = float(bed_w_mm)
        self._bed_h_mm = float(bed_h_mm)
        self._view_rotation_deg = int(view_rotation_deg)
        self._flip_horizontal = bool(flip_horizontal)
        self._option_unit = str(option_unit or "tpu").strip().lower()
        self._settings = settings
        self.generated_plan: Optional[CustomGridPlan] = None

        self._build_ui()
        self._load_initial_state()
        self._refresh_preview_status()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        orient_txt = format_view_orientation_summary(self._view_rotation_deg, self._flip_horizontal)
        lbl_ctx = QLabel(
            tr("grid.context", unit=self._option_unit.upper(), w=self._bed_w_mm, h=self._bed_h_mm, orient=orient_txt)
        )
        lbl_ctx.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        root.addWidget(lbl_ctx)

        # 1. Film format preset & frame/gap dimensions
        grp_fmt = QGroupBox(tr("grid.grp_fmt"))
        f_fmt = QFormLayout(grp_fmt)
        self.combo_preset = QComboBox()
        for p in FILM_GRID_PRESETS:
            self.combo_preset.addItem(get_film_grid_preset_label(p), p.key)
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)
        f_fmt.addRow(tr("grid.lbl_film_type"), self.combo_preset)

        wh_row = QHBoxLayout()
        self.spin_w_mm = QDoubleSpinBox()
        self.spin_w_mm.setRange(MIN_FRAME_SIZE_MM, 295.0)
        self.spin_w_mm.setSingleStep(0.5)
        self.spin_w_mm.setDecimals(1)
        self.spin_w_mm.setSuffix(" mm")
        self.spin_h_mm = QDoubleSpinBox()
        self.spin_h_mm.setRange(MIN_FRAME_SIZE_MM, 295.0)
        self.spin_h_mm.setSingleStep(0.5)
        self.spin_h_mm.setDecimals(1)
        self.spin_h_mm.setSuffix(" mm")
        self.btn_swap_wh = QPushButton(tr("grid.btn_swap"))
        self.btn_swap_wh.setToolTip(tr("grid.btn_swap_tip"))
        self.btn_swap_wh.clicked.connect(self._swap_frame_wh)
        wh_row.addWidget(self.spin_w_mm, stretch=1)
        wh_row.addWidget(QLabel("×"))
        wh_row.addWidget(self.spin_h_mm, stretch=1)
        wh_row.addWidget(self.btn_swap_wh)
        f_fmt.addRow(tr("grid.lbl_frame_size"), wh_row)

        gap_row = QHBoxLayout()
        self.spin_gap_x = QDoubleSpinBox()
        self.spin_gap_x.setRange(0.0, 50.0)
        self.spin_gap_x.setSingleStep(0.5)
        self.spin_gap_x.setDecimals(1)
        self.spin_gap_x.setSuffix(" mm")
        self.spin_gap_y = QDoubleSpinBox()
        self.spin_gap_y.setRange(0.0, 50.0)
        self.spin_gap_y.setSingleStep(0.5)
        self.spin_gap_y.setDecimals(1)
        self.spin_gap_y.setSuffix(" mm")
        gap_row.addWidget(QLabel(tr("grid.lbl_gap_x")))
        gap_row.addWidget(self.spin_gap_x, stretch=1)
        gap_row.addWidget(QLabel(tr("grid.lbl_gap_y")))
        gap_row.addWidget(self.spin_gap_y, stretch=1)
        f_fmt.addRow(tr("grid.lbl_gap"), gap_row)
        root.addWidget(grp_fmt)

        # 2. Grid counts & live bounds status
        grp_grid = QGroupBox(tr("grid.grp_count"))
        g_lay = QVBoxLayout(grp_grid)
        cnt_row = QHBoxLayout()
        cnt_row.addWidget(QLabel(tr("grid.lbl_cols")))
        self.spin_cols = QSpinBox()
        self.spin_cols.setRange(1, 12)
        cnt_row.addWidget(self.spin_cols)
        cnt_row.addWidget(QLabel(tr("grid.lbl_rows")))
        self.spin_rows = QSpinBox()
        self.spin_rows.setRange(1, 12)
        cnt_row.addWidget(self.spin_rows)
        cnt_row.addStretch(1)
        self.lbl_total = QLabel(tr("grid.total_cuts", count=12))
        self.lbl_total.setStyleSheet("font-weight: bold;")
        cnt_row.addWidget(self.lbl_total)
        g_lay.addLayout(cnt_row)

        self.lbl_fit_status = QLabel("")
        self.lbl_fit_status.setWordWrap(True)
        self.lbl_fit_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        g_lay.addWidget(self.lbl_fit_status)
        root.addWidget(grp_grid)

        # 3. Options & action buttons
        grp_opt = QGroupBox(tr("grid.grp_opt"))
        f_opt = QFormLayout(grp_opt)
        self.chk_order_by_view = QCheckBox(tr("grid.chk_order_by_view"))
        self.chk_order_by_view.setChecked(True)
        f_opt.addRow(self.chk_order_by_view)

        self.combo_overflow = QComboBox()
        self.combo_overflow.addItem(tr("grid.overflow_auto_fit"), "auto_fit")
        self.combo_overflow.addItem(tr("grid.overflow_clip"), "clip_outside")
        f_opt.addRow(tr("grid.lbl_overflow"), self.combo_overflow)
        root.addWidget(grp_opt)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_generate = QPushButton(tr("grid.btn_generate"))
        self.btn_generate.setObjectName("primaryBtn")
        self.btn_generate.setDefault(True)
        self.btn_generate.clicked.connect(self._on_generate_clicked)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_generate)
        root.addLayout(btn_row)

        for sp in (self.spin_w_mm, self.spin_h_mm, self.spin_gap_x, self.spin_gap_y, self.spin_cols, self.spin_rows):
            sp.valueChanged.connect(lambda _: self._refresh_preview_status())
        self.chk_order_by_view.toggled.connect(lambda _: self._refresh_preview_status())
        self.combo_overflow.currentIndexChanged.connect(lambda _: self._refresh_preview_status())

    def _load_initial_state(self) -> None:
        cfg = load_custom_grid_settings(self._settings)
        with QSignalBlocker(self.combo_preset):
            idx = self.combo_preset.findData(cfg["preset_key"])
            if idx >= 0:
                self.combo_preset.setCurrentIndex(idx)
        for widget, key in (
            (self.spin_w_mm, "frame_w_mm"),
            (self.spin_h_mm, "frame_h_mm"),
            (self.spin_gap_x, "gap_x_mm"),
            (self.spin_gap_y, "gap_y_mm"),
            (self.spin_cols, "cols"),
            (self.spin_rows, "rows"),
        ):
            with QSignalBlocker(widget):
                widget.setValue(cfg[key])
        with QSignalBlocker(self.chk_order_by_view):
            self.chk_order_by_view.setChecked(bool(cfg["order_by_view"]))
        with QSignalBlocker(self.combo_overflow):
            ov_idx = self.combo_overflow.findData(cfg["overflow_mode"])
            if ov_idx >= 0:
                self.combo_overflow.setCurrentIndex(ov_idx)

    def _on_preset_changed(self) -> None:
        key = str(self.combo_preset.currentData() or "35mm")
        if key == "custom":
            self._refresh_preview_status()
            return
        preset = get_film_grid_preset(key)
        for widget, val in (
            (self.spin_w_mm, preset.frame_w_mm),
            (self.spin_h_mm, preset.frame_h_mm),
            (self.spin_gap_x, preset.gap_x_mm),
            (self.spin_gap_y, preset.gap_y_mm),
            (self.spin_cols, preset.default_cols),
            (self.spin_rows, preset.default_rows),
        ):
            with QSignalBlocker(widget):
                widget.setValue(val)
        self._refresh_preview_status()

    def _swap_frame_wh(self) -> None:
        w = self.spin_w_mm.value()
        h = self.spin_h_mm.value()
        gx = self.spin_gap_x.value()
        gy = self.spin_gap_y.value()
        with QSignalBlocker(self.spin_w_mm):
            self.spin_w_mm.setValue(h)
        with QSignalBlocker(self.spin_h_mm):
            self.spin_h_mm.setValue(w)
        with QSignalBlocker(self.spin_gap_x):
            self.spin_gap_x.setValue(gy)
        with QSignalBlocker(self.spin_gap_y):
            self.spin_gap_y.setValue(gx)
        self._refresh_preview_status()

    def current_plan(self) -> CustomGridPlan:
        return build_custom_grid_boxes(
            cols=int(self.spin_cols.value()),
            rows=int(self.spin_rows.value()),
            frame_w_mm=float(self.spin_w_mm.value()),
            frame_h_mm=float(self.spin_h_mm.value()),
            gap_x_mm=float(self.spin_gap_x.value()),
            gap_y_mm=float(self.spin_gap_y.value()),
            bed_w_mm=self._bed_w_mm,
            bed_h_mm=self._bed_h_mm,
            view_rotation_deg=self._view_rotation_deg,
            flip_horizontal=self._flip_horizontal,
            option_unit=self._option_unit,
            overflow_mode=str(self.combo_overflow.currentData() or "auto_fit"),
            order_by_view=bool(self.chk_order_by_view.isChecked()),
        )

    def _refresh_preview_status(self) -> None:
        plan = self.current_plan()
        req_total = plan.requested_cols * plan.requested_rows
        self.lbl_total.setText(tr("grid.total_cuts", count=len(plan.boxes) if plan.overflowed else req_total))
        if not plan.overflowed:
            self.lbl_fit_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
            self.lbl_fit_status.setText(
                tr("grid.fit_ok", rw=plan.requested_w_mm, rh=plan.requested_h_mm, aw=plan.avail_w_mm, ah=plan.avail_h_mm)
            )
        elif plan.overflow_mode == "auto_fit":
            self.lbl_fit_status.setStyleSheet(f"color: {STATUS_WARN}; font-size: 11px;")
            self.lbl_fit_status.setText(
                tr(
                    "grid.fit_auto",
                    aw=plan.avail_w_mm,
                    ah=plan.avail_h_mm,
                    cols=plan.generated_cols,
                    rows=plan.generated_rows,
                    fw=plan.effective_frame_w_mm,
                    fh=plan.effective_frame_h_mm,
                    gx=plan.effective_gap_x_mm,
                    gy=plan.effective_gap_y_mm,
                )
            )
        else:
            self.lbl_fit_status.setStyleSheet(f"color: {STATUS_WARN}; font-size: 11px;")
            self.lbl_fit_status.setText(
                tr("grid.fit_clip", aw=plan.avail_w_mm, ah=plan.avail_h_mm, dropped=plan.dropped_count, kept=len(plan.boxes))
            )
        self.btn_generate.setEnabled(len(plan.boxes) > 0)

    def _on_generate_clicked(self) -> None:
        plan = self.current_plan()
        if not plan.boxes:
            return
        save_custom_grid_settings(
            self._settings,
            {
                "preset_key": str(self.combo_preset.currentData() or "35mm"),
                "frame_w_mm": float(self.spin_w_mm.value()),
                "frame_h_mm": float(self.spin_h_mm.value()),
                "gap_x_mm": float(self.spin_gap_x.value()),
                "gap_y_mm": float(self.spin_gap_y.value()),
                "cols": int(self.spin_cols.value()),
                "rows": int(self.spin_rows.value()),
                "order_by_view": bool(self.chk_order_by_view.isChecked()),
                "overflow_mode": str(self.combo_overflow.currentData() or "auto_fit"),
            },
        )
        self.generated_plan = plan
        self.accept()
