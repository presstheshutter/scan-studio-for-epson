# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 2 Proposal C (Zero-Scroll Pro Lab) non-destructive develop, Noritsu CMY+D & IR panel."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import numpy as np
from PyQt5.QtCore import QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QImage, QPixmap
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from ..frame_geometry import compute_effective_flip_horizontal, compute_effective_rotation_deg
from ..i18n import tr
from ..models import ScanResult
from ..processing import RenderParams
from ..view_transform import normalize_view_rotation_deg
from .develop_controls import (
    build_develop_group,
    build_orient_group,
    contrast_param_to_slider,
    contrast_slider_to_param,
)
from .histogram_widget import HistogramWidget
from .noritsu_pad import (
    COLOR_LOCK_BTN_STYLE,
    NoritsuKeypadWidget,
    apply_cmyd_delta,
    format_cmyd_compact,
    format_color_lock_label,
    has_slider_adjustments,
)
from .preview_view import DevelopPreviewCanvas, PreviewZoomBar
from .studio_widgets import CompactLogMirrorWidget, FilmstripBarWidget, SegmentedButtonBar
from .theme import (
    BG_PANEL,
    BORDER_HAIRLINE,
    MONO_FONT,
    STATUS_WARN,
    TEXT_SECONDARY,
)
from .workers import DevelopPreviewWorker


def _is_frame_modified(params: RenderParams) -> bool:
    return bool(
        format_cmyd_compact(params)
        or has_slider_adjustments(params)
        or int(params.rotation_deg) % 360 != 0
        or abs(float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)) >= 0.05
    )


class DevelopPanel(QWidget):
    """Tab 2 Zero-Scroll Pro Lab: Left sliders | Center 4-mode canvas & filmstrip | Right console."""

    paramsChanged = pyqtSignal(int)
    exportFrameRequested = pyqtSignal(int)
    exportAllRequested = pyqtSignal()
    colorLockToggled = pyqtSignal(bool)
    clearQueueRequested = pyqtSignal()
    applyAllCompleted = pyqtSignal(int, int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._frames: dict[int, ScanResult] = {}
        self._queued_refs: dict[int, Any] = {}
        self._disk_queue: Optional[Any] = None
        self._active_proxy: Optional[tuple[str, np.ndarray, Optional[np.ndarray], int]] = None
        self._params: dict[int, RenderParams] = {}
        self._default_params = RenderParams()
        self._preview_gen = 0
        self._updating = False
        self._preview_rotation_deg: int = 270
        self._preview_flip_horizontal: bool = False
        self._zen_mode: bool = False
        self._last_view_mode: str = "result"
        self._has_preview_error: bool = False
        self._last_preview_error: str = ""
        self._last_ir_label: str = ""
        self._is_meta_idle: bool = True

        self._preview_worker = DevelopPreviewWorker(parent=self)
        self._preview_worker.previewReady.connect(self._on_preview_ready)
        self._preview_worker.start()

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(45)
        self._debounce.timeout.connect(self.refresh_preview)

        self._build_ui()

    def stop_worker(self) -> None:
        self._debounce.stop()
        if self._preview_worker.isRunning():
            self._preview_worker.stop()
            if not self._preview_worker.wait(3000):
                try:
                    self._preview_worker.disconnect()
                except Exception:
                    pass
                self._preview_worker.setParent(None)

    def set_default_film_type(self, film_type: str) -> None:
        self._default_params = replace(self._default_params, film_type=film_type)
        for k, p in list(self._params.items()):
            self._params[k] = replace(p, film_type=film_type)
        self.refresh_preview()

    def _all_frame_ids(self) -> list[int]:
        return sorted(set(self._frames.keys()) | set(self._queued_refs.keys()))

    def set_frame_result(self, frame_idx: int, res: ScanResult) -> None:
        self._queued_refs.pop(frame_idx, None)
        self._frames[frame_idx] = res
        pre_rot = float((res.stitch_info or {}).get("pre_rotated_deg", 0.0) or 0.0)
        if frame_idx not in self._params:
            self._params[frame_idx] = replace(self._default_params, fine_rotation_deg=0.0)
        elif abs(pre_rot) > 1e-4 and abs(float(self._params[frame_idx].fine_rotation_deg)) > 1e-4:
            self._params[frame_idx] = replace(self._params[frame_idx], fine_rotation_deg=0.0)
        self._refresh_combo(select_idx=frame_idx)
        self.refresh_preview()

    def set_queued_frame(self, frame_idx: int, ref: Any, disk_queue: Any) -> None:
        """Register a lightweight disk-backed frame handle without keeping full-res pixels in RAM."""
        fidx = int(frame_idx)
        self._disk_queue = disk_queue
        self._frames.pop(fidx, None)
        self._queued_refs[fidx] = ref
        pre_rot = float(((getattr(ref, "stitch_info", None) or {})).get("pre_rotated_deg", 0.0) or 0.0)
        if fidx not in self._params:
            self._params[fidx] = replace(
                self._default_params,
                film_type=str(getattr(ref, "film_type", self._default_params.film_type)),
                fine_rotation_deg=0.0,
            )
        elif abs(pre_rot) > 1e-4 and abs(float(self._params[fidx].fine_rotation_deg)) > 1e-4:
            self._params[fidx] = replace(self._params[fidx], fine_rotation_deg=0.0)
        had_sel = self.current_frame_idx() is not None
        self._refresh_combo(select_idx=None if had_sel else fidx)
        thumb_path = getattr(ref, "thumb_path", None)
        if thumb_path is not None:
            pix = QPixmap(str(thumb_path))
            if not pix.isNull():
                self._filmstrip.set_frame_thumbnail(fidx, pix)
        if self.current_frame_idx() == fidx:
            self.refresh_preview()

    def apply_current_params_to_all(self) -> int:
        """Copy current frame's develop/CMY+D/IR settings to all other queued/loaded frames."""
        src_fidx = self.current_frame_idx()
        if src_fidx is None:
            return 0
        src = self.get_params(src_fidx)
        others = [fid for fid in self._all_frame_ids() if fid != src_fidx]
        for fid in others:
            cur = self._params.get(fid, replace(self._default_params))
            updated = replace(
                cur,
                exposure_ev=src.exposure_ev,
                contrast=src.contrast,
                temperature=src.temperature,
                tint=src.tint,
                black_clip_pct=src.black_clip_pct,
                white_clip_pct=src.white_clip_pct,
                saturation=src.saturation,
                sharpness=src.sharpness,
                ir_dust_removal=src.ir_dust_removal,
                ir_sensitivity=src.ir_sensitivity,
                cmy_c=src.cmy_c,
                cmy_m=src.cmy_m,
                cmy_y=src.cmy_y,
                cmy_d=src.cmy_d,
                slide_auto_levels=src.slide_auto_levels,
                rotation_crop_mode=src.rotation_crop_mode,
            )
            self._params[fid] = updated
            self._filmstrip.set_frame_modified(fid, _is_frame_modified(updated))
            self.paramsChanged.emit(fid)
        if others:
            self.applyAllCompleted.emit(src_fidx, len(others))
        return len(others)

    def get_params(self, frame_idx: int) -> RenderParams:
        return self._params.get(frame_idx, self._default_params)

    def set_params(self, frame_idx: int, params: RenderParams) -> None:
        self._params[frame_idx] = replace(params)
        self._filmstrip.set_frame_modified(frame_idx, _is_frame_modified(self._params[frame_idx]))
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames or frame_idx in self._queued_refs:
                self.refresh_preview()
        self.paramsChanged.emit(frame_idx)

    def all_params(self) -> dict[int, RenderParams]:
        return {k: replace(v) for k, v in self._params.items()}

    def adjust_cmyd(self, frame_idx: int, axis: str, delta: int) -> RenderParams:
        cur = self._params.get(frame_idx, replace(self._default_params))
        updated = apply_cmyd_delta(cur, axis, delta)
        self._params[frame_idx] = updated
        self._filmstrip.set_frame_modified(frame_idx, _is_frame_modified(updated))
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames or frame_idx in self._queued_refs:
                self._debounce.start()
        self.paramsChanged.emit(frame_idx)
        return updated

    def reset_cmyd(self, frame_idx: int) -> RenderParams:
        return self.adjust_cmyd(frame_idx, "reset", 0)

    def rotate_frame(self, frame_idx: int, delta_deg: int) -> RenderParams:
        cur = self._params.get(frame_idx, replace(self._default_params))
        updated = replace(cur, rotation_deg=(int(cur.rotation_deg) + int(delta_deg)) % 360)
        self._params[frame_idx] = updated
        self._filmstrip.set_frame_modified(frame_idx, _is_frame_modified(updated))
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames or frame_idx in self._queued_refs:
                self.refresh_preview()
        self.paramsChanged.emit(frame_idx)
        return updated

    def set_color_lock_checked(self, locked: bool) -> None:
        with QSignalBlocker(self._btn_color_lock):
            self._btn_color_lock.setChecked(bool(locked))
            self._btn_color_lock.setText(format_color_lock_label(bool(locked)))

    def set_locked_calibration(self, cal: Optional[dict]) -> None:
        self._default_params = replace(self._default_params, locked_calibration=cal)
        for k, p in list(self._params.items()):
            self._params[k] = replace(p, locked_calibration=cal)
        self.set_color_lock_checked(cal is not None)
        self.refresh_preview()

    def current_frame_idx(self) -> Optional[int]:
        val = self._combo_frame.currentData()
        return int(val) if val is not None else None

    def _current_frame_idx(self) -> Optional[int]:
        return self.current_frame_idx()

    def set_zen_mode(self, enabled: bool) -> None:
        self._zen_mode = bool(enabled)
        self._left_rail.setVisible(not self._zen_mode)
        self._right_rail.setVisible(not self._zen_mode)
        self._filmstrip.setVisible(not self._zen_mode)

    def toggle_clipping(self) -> None:
        self._btn_clipping.setChecked(not self._btn_clipping.isChecked())

    def set_hold_before(self, active: bool) -> None:
        self._preview.set_hold_before(bool(active))

    def cancel_straighten_if_active(self) -> bool:
        """Cancel straighten mode and uncheck its toggle button if currently active."""
        if getattr(self._preview, "_straighten_mode", False) or self._btn_straighten.isChecked():
            self._exit_straighten_mode()
            return True
        return False

    def append_log_mirror(self, msg: str) -> None:
        self._log_mirror.append_log(msg)

    def set_log_mirror_lines(self, lines: list[str]) -> None:
        self._log_mirror.set_log_lines(lines)

    def set_status_mirror(self, msg: str) -> None:
        self._log_mirror.set_status(msg)

    def clear(self) -> None:
        self._frames.clear()
        self._queued_refs.clear()
        self._active_proxy = None
        self._params.clear()
        self._exit_straighten_mode()
        self._filmstrip.clear()
        self._refresh_combo()
        self._preview.set_pixmap(None)
        self._preview.set_before_pixmap(None)
        self._has_preview_error = False
        self._last_ir_label = ""
        self._is_meta_idle = True
        self._preview.set_placeholder_text(tr("dev.placeholder"))
        self._lbl_meta.setText(tr("dev.meta_idle"))
        self._lbl_meta.setToolTip("")
        self._histogram.set_image(None)

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._dev_splitter = QSplitter(Qt.Horizontal)
        self._dev_splitter.setChildrenCollapsible(False)
        outer.addWidget(self._dev_splitter)

        # ---- Left Rail: Orientation + Develop & IR Sliders ----
        self._left_rail = QScrollArea()
        self._left_rail.setWidgetResizable(True)
        self._left_rail.setFrameShape(QFrame.NoFrame)
        self._left_rail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._left_rail.setMinimumWidth(232)
        self._left_rail.setStyleSheet(
            f"QScrollArea {{ background-color: {BG_PANEL}; border-right: 1px solid {BORDER_HAIRLINE}; }}"
        )
        left_inner = QWidget()
        left_inner.setStyleSheet(f"background-color: {BG_PANEL};")
        left_lay = QVBoxLayout(left_inner)
        left_lay.setContentsMargins(8, 8, 8, 8)
        left_lay.setSpacing(8)

        grp_orient, ow = build_orient_group(
            self._rotate,
            lambda: self._on_controls_edited(debounced=False),
            self._on_fine_slider_changed,
            self._on_fine_spin_changed,
            self._reset_fine_rotation,
        )
        self._chk_flip = ow["chk_flip"]
        self._sld_fine = ow["sld_fine"]
        self._spin_fine = ow["spin_fine"]
        self._combo_border = ow["combo_border"]
        self._retranslate_orient = ow["retranslate"]
        left_lay.addWidget(grp_orient)

        grp_dev, dw = build_develop_group(
            lambda: self._on_controls_edited(debounced=True),
            lambda: self._on_controls_edited(debounced=False),
            self._reset_current,
        )
        self._sld_exp = dw["sld_exp"]
        self._sld_con = dw["sld_con"]
        self._sld_temp = dw["sld_temp"]
        self._sld_tint = dw["sld_tint"]
        self._sld_sat = dw["sld_sat"]
        self._sld_sharp = dw["sld_sharp"]
        self._sld_ir = dw["sld_ir"]
        self._lbl_exp = dw["lbl_exp"]
        self._lbl_con = dw["lbl_con"]
        self._lbl_temp = dw["lbl_temp"]
        self._lbl_tint = dw["lbl_tint"]
        self._lbl_sat = dw["lbl_sat"]
        self._lbl_sharp = dw["lbl_sharp"]
        self._lbl_ir = dw["lbl_ir"]
        self._refresh_dev_labels = dw["refresh_labels"]
        self._retranslate_dev = dw["retranslate"]
        self._chk_ir = dw["chk_ir"]
        left_lay.addWidget(grp_dev)
        left_lay.addStretch(1)
        self._left_rail.setWidget(left_inner)
        self._dev_splitter.addWidget(self._left_rail)

        # ---- Center Stage: Segmented Top Bar + Canvas + Filmstrip ----
        self._center_stage = QWidget()
        self._center_stage.setMinimumWidth(420)
        center = QVBoxLayout(self._center_stage)
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)

        top_bar = QFrame()
        top_bar.setStyleSheet(
            f"QFrame {{ background-color: {BG_PANEL}; border-bottom: 1px solid {BORDER_HAIRLINE}; }}"
        )
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(8, 5, 8, 5)
        top.setSpacing(6)

        self._combo_frame = QComboBox()
        self._combo_frame.setFixedWidth(64)
        self._combo_frame.setStyleSheet(f"font-family: '{MONO_FONT}'; font-size: 11px;")
        self._combo_frame.currentIndexChanged.connect(self._on_frame_selected)
        top.addWidget(self._combo_frame)

        # Hidden legacy-compatible combo synced bidirectionally with 4-mode segmented bar
        self._combo_view = QComboBox()
        self._combo_view.addItem(tr("dev.view_result"), "result")
        self._combo_view.addItem(tr("dev.view_before"), "before")
        self._combo_view.addItem(tr("dev.view_negative"), "negative")
        self._combo_view.addItem(tr("dev.view_ir_mask"), "ir_mask")
        self._combo_view.setVisible(False)
        self._combo_view.currentIndexChanged.connect(self._on_view_combo_changed)
        top.addWidget(self._combo_view)

        self._view_seg = SegmentedButtonBar(
            [
                ("AFTER", "result"),
                ("BEFORE", "before"),
                ("NEG", "negative"),
                ("IR MASK", "ir_mask"),
            ]
        )
        self._view_seg.valueChanged.connect(self._on_view_seg_changed)
        top.addWidget(self._view_seg)

        self._btn_split = QPushButton("SPLIT")
        self._btn_split.setCheckable(True)
        self._btn_split.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        self._btn_split.setToolTip(tr("dev.split_tip"))
        self._btn_split.toggled.connect(self._on_split_toggled)
        top.addWidget(self._btn_split)

        self._btn_clipping = QPushButton(tr("dev.clipping"))
        self._btn_clipping.setCheckable(True)
        self._btn_clipping.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self._btn_clipping.setToolTip(tr("dev.clipping_tip"))
        self._btn_clipping.toggled.connect(self._preview_clipping_toggled)
        top.addWidget(self._btn_clipping)

        self._btn_straighten = QPushButton(tr("dev.straighten"))
        self._btn_straighten.setCheckable(True)
        self._btn_straighten.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self._btn_straighten.setToolTip(tr("dev.straighten_tip"))
        self._btn_straighten.toggled.connect(self._on_straighten_toggled)
        top.addWidget(self._btn_straighten)

        self._btn_color_lock = QPushButton(format_color_lock_label(False))
        self._btn_color_lock.setCheckable(True)
        self._btn_color_lock.setStyleSheet(COLOR_LOCK_BTN_STYLE)
        self._btn_color_lock.setToolTip(tr("dev.color_lock_tip"))
        self._btn_color_lock.toggled.connect(self.colorLockToggled.emit)
        top.addWidget(self._btn_color_lock)

        top.addStretch(1)
        self._zoom_bar = PreviewZoomBar()
        top.addWidget(self._zoom_bar)
        center.addWidget(top_bar)

        self._lbl_meta = QLabel(tr("dev.meta_idle"))
        self._lbl_meta.setFont(QFont(MONO_FONT, 8))
        self._lbl_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._lbl_meta.setStyleSheet(f"color: {TEXT_SECONDARY}; background-color: #171717; padding: 3px 10px 0px 10px;")
        center.addWidget(self._lbl_meta)

        self._preview = DevelopPreviewCanvas(tr("dev.placeholder"))
        self._preview.straightenAngleChosen.connect(self._on_straighten_angle_chosen)
        self._preview.zoomChanged.connect(self._zoom_bar.set_zoom_label)
        self._zoom_bar.btn_fit.clicked.connect(self._preview.set_zoom_fit)
        self._zoom_bar.btn_out.clicked.connect(lambda: self._preview.zoom_by(1.0 / 1.2))
        self._zoom_bar.btn_in.clicked.connect(lambda: self._preview.zoom_by(1.2))
        self._zoom_bar.btn_1to1.clicked.connect(self._preview.set_zoom_one_to_one)
        center.addWidget(self._preview, stretch=1)

        self._filmstrip = FilmstripBarWidget()
        self._filmstrip.frameSelected.connect(self._on_filmstrip_selected)
        center.addWidget(self._filmstrip)
        self._dev_splitter.addWidget(self._center_stage)

        # ---- Right Rail: Histogram + Noritsu CMY+D + Export + Compact Log ----
        self._right_rail = QFrame()
        self._right_rail.setMinimumWidth(256)
        self._right_rail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._right_rail.setStyleSheet(
            f"QFrame#devRightRail {{ background-color: {BG_PANEL}; border-left: 1px solid {BORDER_HAIRLINE}; }}"
        )
        self._right_rail.setObjectName("devRightRail")
        right = QVBoxLayout(self._right_rail)
        right.setContentsMargins(8, 8, 8, 8)
        right.setSpacing(7)

        self._histogram = HistogramWidget()
        self._histogram.setMinimumHeight(98)
        self._histogram.setMaximumHeight(112)
        right.addWidget(self._histogram)

        self._noritsu_pad = NoritsuKeypadWidget()
        self._noritsu_pad.adjusted.connect(self._on_noritsu_adjusted)
        self._noritsu_pad.resetRequested.connect(self._on_noritsu_reset)
        right.addWidget(self._noritsu_pad)

        self._btn_save_cur = QPushButton(tr("dev.save_current"))
        self._btn_save_cur.setObjectName("primaryBtn")
        self._btn_save_cur.clicked.connect(self._on_export_current)
        right.addWidget(self._btn_save_cur)

        self._btn_save_all = QPushButton(tr("dev.save_all"))
        self._btn_save_all.clicked.connect(self._on_export_all)
        right.addWidget(self._btn_save_all)

        queue_row = QHBoxLayout()
        queue_row.setContentsMargins(0, 0, 0, 0)
        queue_row.setSpacing(5)
        self.btn_apply_all = QPushButton(tr("dev.apply_all"))
        self.btn_apply_all.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_apply_all.setToolTip(tr("dev.apply_all_tip"))
        self.btn_apply_all.clicked.connect(self.apply_current_params_to_all)
        self.btn_clear_queue = QPushButton(tr("dev.clear_queue"))
        self.btn_clear_queue.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_clear_queue.setToolTip(tr("dev.clear_queue_tip"))
        self.btn_clear_queue.clicked.connect(self.clearQueueRequested.emit)
        queue_row.addWidget(self.btn_apply_all, stretch=1)
        queue_row.addWidget(self.btn_clear_queue)
        right.addLayout(queue_row)

        self._log_mirror = CompactLogMirrorWidget()
        right.addWidget(self._log_mirror, stretch=1)
        self._dev_splitter.addWidget(self._right_rail)

        self._dev_splitter.setStretchFactor(0, 0)
        self._dev_splitter.setStretchFactor(1, 1)
        self._dev_splitter.setStretchFactor(2, 0)
        self._dev_splitter.setSizes([254, 800, 282])

    def retranslate_ui(self) -> None:
        self._retranslate_orient()
        self._retranslate_dev()
        view_keys = {
            "result": "dev.view_result",
            "before": "dev.view_before",
            "negative": "dev.view_negative",
            "ir_mask": "dev.view_ir_mask",
        }
        for i in range(self._combo_view.count()):
            k = view_keys.get(str(self._combo_view.itemData(i) or ""))
            if k:
                self._combo_view.setItemText(i, tr(k))
        self._btn_split.setToolTip(tr("dev.split_tip"))
        self._btn_clipping.setText(tr("dev.clipping"))
        self._btn_clipping.setToolTip(tr("dev.clipping_tip"))
        self._btn_straighten.setText(tr("dev.straighten"))
        self._btn_straighten.setToolTip(tr("dev.straighten_tip"))
        self._btn_color_lock.setText(format_color_lock_label(self._btn_color_lock.isChecked()))
        self._btn_color_lock.setToolTip(tr("dev.color_lock_tip"))
        self._zoom_bar.retranslate_ui()
        self._noritsu_pad.retranslate_ui()
        self._btn_save_cur.setText(tr("dev.save_current"))
        self._btn_save_all.setText(tr("dev.save_all"))
        self.btn_apply_all.setText(tr("dev.apply_all"))
        self.btn_apply_all.setToolTip(tr("dev.apply_all_tip"))
        self.btn_clear_queue.setText(tr("dev.clear_queue"))
        self.btn_clear_queue.setToolTip(tr("dev.clear_queue_tip"))
        self._log_mirror.retranslate_ui()
        self._histogram.update()
        if self._has_preview_error:
            self._preview.set_placeholder_text(tr("dev.preview_error", err=self._last_preview_error))
        else:
            self._preview.set_placeholder_text(tr("dev.placeholder"))
        self._preview.update()
        if self._is_meta_idle or self.current_frame_idx() is None:
            self._lbl_meta.setText(tr("dev.meta_idle"))
        else:
            self.refresh_preview()

    def _on_view_seg_changed(self, value: str) -> None:
        idx = self._combo_view.findData(value)
        if idx >= 0:
            with QSignalBlocker(self._combo_view):
                self._combo_view.setCurrentIndex(idx)
        if value != "result" and self._btn_split.isChecked():
            with QSignalBlocker(self._btn_split):
                self._btn_split.setChecked(False)
            self._preview.set_split_mode(False)
        self.refresh_preview()

    def _on_view_combo_changed(self) -> None:
        val = str(self._combo_view.currentData() or "result")
        self._view_seg.set_value(val, emit=False)
        if val != "result" and self._btn_split.isChecked():
            with QSignalBlocker(self._btn_split):
                self._btn_split.setChecked(False)
            self._preview.set_split_mode(False)
        self.refresh_preview()

    def _on_split_toggled(self, checked: bool) -> None:
        if checked:
            if str(self._combo_view.currentData() or "result") != "result":
                self._view_seg.set_value("result", emit=False)
                with QSignalBlocker(self._combo_view):
                    self._combo_view.setCurrentIndex(self._combo_view.findData("result"))
            with QSignalBlocker(self._btn_straighten):
                self._btn_straighten.setChecked(False)
            self._preview.set_straighten_mode(False)
            self._preview.set_split_mode(True)
            self.refresh_preview()
        else:
            self._preview.set_split_mode(False)

    def _preview_clipping_toggled(self, checked: bool) -> None:
        self._preview.set_clipping_overlay(bool(checked))

    def _on_filmstrip_selected(self, frame_idx: int) -> None:
        pos = self._combo_frame.findData(int(frame_idx))
        if pos >= 0:
            self._combo_frame.setCurrentIndex(pos)

    def _refresh_combo(self, select_idx: Optional[int] = None) -> None:
        self._combo_frame.blockSignals(True)
        prev = select_idx if select_idx is not None else self.current_frame_idx()
        self._combo_frame.clear()
        frame_ids = self._all_frame_ids()
        for fidx in frame_ids:
            self._combo_frame.addItem(f"F{fidx}", fidx)
        chosen: Optional[int] = None
        if prev is not None:
            pos = self._combo_frame.findData(prev)
            if pos >= 0:
                self._combo_frame.setCurrentIndex(pos)
                chosen = int(prev)
        elif frame_ids:
            self._combo_frame.setCurrentIndex(0)
            chosen = frame_ids[0]
        self._combo_frame.blockSignals(False)
        mods = {fid: _is_frame_modified(self.get_params(fid)) for fid in frame_ids}
        self._filmstrip.set_frames(frame_ids, chosen, modified_map=mods)
        self._sync_controls_from_current()

    def _sync_controls_from_current(self) -> None:
        fidx = self.current_frame_idx()
        p = self._params.get(fidx, self._default_params) if fidx is not None else self._default_params
        self._updating = True
        try:
            self._sld_exp.setValue(int(round(p.exposure_ev * 100)))
            self._sld_con.setValue(contrast_param_to_slider(p.contrast))
            self._sld_temp.setValue(int(round(p.temperature)))
            self._sld_tint.setValue(int(round(p.tint)))
            self._sld_sat.setValue(int(round(p.saturation * 100)))
            self._sld_sharp.setValue(int(round(p.sharpness * 100)))
            self._sld_ir.setValue(int(round(p.ir_sensitivity * 100)))
            self._refresh_dev_labels()
            self._chk_ir.setChecked(bool(p.ir_dust_removal))
            self._chk_flip.setChecked(bool(p.flip_horizontal))
            fine = float(getattr(p, "fine_rotation_deg", 0.0) or 0.0)
            self._sld_fine.setValue(int(round(fine * 10.0)))
            self._spin_fine.setValue(round(fine, 1))
            b_idx = self._combo_border.findData(str(getattr(p, "rotation_crop_mode", "black_fill") or "black_fill"))
            if b_idx >= 0:
                self._combo_border.setCurrentIndex(b_idx)
            self._noritsu_pad.set_values(p.cmy_c, p.cmy_m, p.cmy_y, p.cmy_d)
        finally:
            self._updating = False

    def _exit_straighten_mode(self) -> None:
        with QSignalBlocker(self._btn_straighten):
            self._btn_straighten.setChecked(False)
        self._preview.set_straighten_mode(False)

    def _on_frame_selected(self) -> None:
        self._exit_straighten_mode()
        self._filmstrip.set_selected(self.current_frame_idx())
        self._sync_controls_from_current()
        self.refresh_preview()

    def _on_straighten_toggled(self, checked: bool) -> None:
        if checked and self._btn_split.isChecked():
            with QSignalBlocker(self._btn_split):
                self._btn_split.setChecked(False)
            self._preview.set_split_mode(False)
        self._preview.set_straighten_mode(bool(checked))

    def _on_straighten_angle_chosen(self, delta: float) -> None:
        with QSignalBlocker(self._btn_straighten):
            self._btn_straighten.setChecked(False)
        fidx = self.current_frame_idx()
        if fidx is None:
            return
        cur = self._params.get(fidx, replace(self._default_params))
        new_fine = round(max(-15.0, min(15.0, float(cur.fine_rotation_deg) + float(delta))), 1)
        self._params[fidx] = replace(cur, fine_rotation_deg=new_fine)
        self._filmstrip.set_frame_modified(fidx, _is_frame_modified(self._params[fidx]))
        self._sync_controls_from_current()
        self.paramsChanged.emit(fidx)
        self.refresh_preview()

    def _on_fine_slider_changed(self, val: int) -> None:
        if self._updating:
            return
        with QSignalBlocker(self._spin_fine):
            self._spin_fine.setValue(round(val / 10.0, 1))
        self._on_controls_edited(debounced=True)

    def _on_fine_spin_changed(self, val: float) -> None:
        if self._updating:
            return
        with QSignalBlocker(self._sld_fine):
            self._sld_fine.setValue(int(round(val * 10.0)))
        self._on_controls_edited(debounced=True)

    def _reset_fine_rotation(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is None:
            return
        cur = self._params.get(fidx, replace(self._default_params))
        self._params[fidx] = replace(cur, fine_rotation_deg=0.0)
        self._filmstrip.set_frame_modified(fidx, _is_frame_modified(self._params[fidx]))
        self._sync_controls_from_current()
        self.paramsChanged.emit(fidx)
        self.refresh_preview()

    def _on_noritsu_adjusted(self, axis: str, delta: int) -> None:
        fidx = self.current_frame_idx()
        if fidx is not None:
            self.adjust_cmyd(fidx, axis, delta)

    def _on_noritsu_reset(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is not None:
            self.reset_cmyd(fidx)

    def _on_controls_edited(self, debounced: bool = True) -> None:
        if self._updating:
            return
        fidx = self.current_frame_idx()
        if fidx is None:
            return
        cur = self._params.get(fidx, self._default_params)
        updated = replace(
            cur,
            exposure_ev=self._sld_exp.value() / 100.0,
            contrast=contrast_slider_to_param(self._sld_con.value()),
            temperature=float(self._sld_temp.value()),
            tint=float(self._sld_tint.value()),
            saturation=self._sld_sat.value() / 100.0,
            sharpness=self._sld_sharp.value() / 100.0,
            ir_dust_removal=self._chk_ir.isChecked(),
            ir_sensitivity=self._sld_ir.value() / 100.0,
            flip_horizontal=self._chk_flip.isChecked(),
            fine_rotation_deg=round(float(self._spin_fine.value()), 1),
            rotation_crop_mode=str(self._combo_border.currentData() or "black_fill"),
        )
        self._params[fidx] = updated
        self._filmstrip.set_frame_modified(fidx, _is_frame_modified(updated))
        self.paramsChanged.emit(fidx)
        if debounced:
            self._debounce.start()
        else:
            self._debounce.stop()
            self.refresh_preview()

    def _rotate(self, delta: int) -> None:
        fidx = self.current_frame_idx()
        if fidx is not None:
            self.rotate_frame(fidx, delta)

    def _reset_current(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is None:
            self._sync_controls_from_current()
            return
        self._params[fidx] = replace(self._default_params)
        self._filmstrip.set_frame_modified(fidx, False)
        self._sync_controls_from_current()
        self.paramsChanged.emit(fidx)
        self.refresh_preview()

    def _on_export_current(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is not None and (fidx in self._frames or fidx in self._queued_refs):
            self.exportFrameRequested.emit(fidx)

    def _on_export_all(self) -> None:
        if self._frames or self._queued_refs:
            self.exportAllRequested.emit()

    def set_preview_rotation_deg(self, rot_deg: int) -> None:
        val = normalize_view_rotation_deg(rot_deg)
        if val == self._preview_rotation_deg:
            return
        self._preview_rotation_deg = val
        self.refresh_preview()

    def set_preview_orientation(self, rot_deg: int, flip_horizontal: bool) -> None:
        new_rot = normalize_view_rotation_deg(rot_deg)
        new_flip = bool(flip_horizontal)
        if new_rot == self._preview_rotation_deg and new_flip == self._preview_flip_horizontal:
            return
        self._preview_rotation_deg = new_rot
        self._preview_flip_horizontal = new_flip
        self.refresh_preview()

    def set_preview_landscape(self, landscape: bool) -> None:
        self.set_preview_rotation_deg(270 if landscape else 0)

    def set_preview_flip_horizontal(self, flip_horizontal: bool) -> None:
        val = bool(flip_horizontal)
        if val == self._preview_flip_horizontal:
            return
        self._preview_flip_horizontal = val
        self.refresh_preview()

    def remap_frame_indices(self, old_to_new: dict[int, int]) -> None:
        """Remap stored frames/params keys after explicit view-order renumbering."""
        if not old_to_new:
            return
        prev_cur = self.current_frame_idx()
        self._frames = {int(old_to_new.get(k, k)): v for k, v in self._frames.items()}
        self._queued_refs = {int(old_to_new.get(k, k)): v for k, v in self._queued_refs.items()}
        self._params = {int(old_to_new.get(k, k)): v for k, v in self._params.items()}
        new_sel = int(old_to_new.get(prev_cur, prev_cur)) if prev_cur is not None else None
        self._refresh_combo(select_idx=new_sel)
        self.refresh_preview()

    def effective_params(self, frame_idx: int) -> RenderParams:
        """Return RenderParams with Tab 1 preview orientation & mirror folded in."""
        p = self.get_params(frame_idx)
        eff_rot = compute_effective_rotation_deg(
            p.rotation_deg,
            self._preview_rotation_deg in (90, 270),
            self._preview_flip_horizontal,
            base_rotation_deg=self._preview_rotation_deg,
        )
        eff_flip = compute_effective_flip_horizontal(p.flip_horizontal, self._preview_flip_horizontal)
        return replace(p, rotation_deg=eff_rot, flip_horizontal=eff_flip)

    def refresh_preview(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is None:
            return
        p = self.effective_params(fidx)
        view_mode = str(self._combo_view.currentData() or "result")
        self._last_view_mode = view_mode
        self._is_meta_idle = False
        lock_tag = tr("dev.lock_tag") if p.locked_calibration is not None else ""
        if fidx in self._frames:
            res = self._frames[fidx]
            lens = str(getattr(res, "active_lens", "") or "TPU1 6400 DPI")
            focus_mm = float(getattr(res, "focus_plane_mm", 3.0))
            meta_txt = f"F{fidx} · {res.width_px}×{res.height_px}px · {res.dpi} DPI · {lens} ({focus_mm:.1f}mm){lock_tag}"
            self._lbl_meta.setText(meta_txt)
            self._lbl_meta.setToolTip(meta_txt)
            self._preview_gen += 1
            self._preview_worker.enqueue(self._preview_gen, fidx, res.rgb, res.ir, res.dpi, p, view_mode)
            return
        qref = self._queued_refs.get(fidx)
        if qref is None or self._disk_queue is None:
            return
        if self._active_proxy is None or self._active_proxy[0] != qref.cache_key:
            p_rgb, p_ir, p_dpi = self._disk_queue.load_proxy(qref)
            self._active_proxy = (qref.cache_key, p_rgb, p_ir, p_dpi)
        else:
            _, p_rgb, p_ir, p_dpi = self._active_proxy
        lens = str(getattr(qref, "active_lens", "") or "TPU1 6400 DPI")
        focus_mm = float(getattr(qref, "focus_plane_mm", 3.0))
        q_tag = tr("dev.queue_tag")
        meta_txt = f"F{fidx} · {qref.width_px}×{qref.height_px}px · {qref.dpi} DPI · {lens} ({focus_mm:.1f}mm){lock_tag}{q_tag}"
        self._lbl_meta.setText(meta_txt)
        self._lbl_meta.setToolTip(meta_txt)
        self._preview_gen += 1
        self._preview_worker.enqueue(
            self._preview_gen,
            fidx,
            p_rgb,
            p_ir,
            p_dpi,
            p,
            view_mode,
            cache_key=qref.cache_key,
            is_proxy=True,
        )

    @staticmethod
    def _array_to_qimage(arr: np.ndarray) -> QImage:
        contig = np.ascontiguousarray(arr, dtype=np.uint8)
        if contig.ndim == 2:
            contig = np.ascontiguousarray(np.stack([contig, contig, contig], axis=-1), dtype=np.uint8)
        h, w, c = contig.shape
        return QImage(contig.data, w, h, w * c, QImage.Format_RGB888).copy()

    def _on_preview_ready(
        self,
        gen: int,
        fidx: int,
        disp: Optional[np.ndarray],
        err: Optional[str],
        info: Optional[dict] = None,
    ) -> None:
        if gen != self._preview_gen:
            return
        if err or disp is None:
            self._has_preview_error = True
            self._last_preview_error = str(err or "")
            self._preview.set_pixmap(None)
            self._preview.set_placeholder_text(tr("dev.preview_error", err=err))
            return
        self._has_preview_error = False
        self._last_preview_error = ""
        info_d = info or {}
        ir_label = info_d.get("ir_label")
        self._last_ir_label = str(ir_label or "")
        src_meta = self._frames.get(fidx) or self._queued_refs.get(fidx)
        if ir_label and src_meta is not None:
            p = self.get_params(fidx)
            lens = str(getattr(src_meta, "active_lens", "") or "TPU1 6400 DPI")
            focus_mm = float(getattr(src_meta, "focus_plane_mm", 3.0))
            lock_tag = tr("dev.lock_tag") if p.locked_calibration is not None else ""
            q_tag = tr("dev.queue_tag") if (fidx in self._queued_refs and fidx not in self._frames) else ""
            meta_txt = f"F{fidx} · {src_meta.width_px}×{src_meta.height_px}px · {src_meta.dpi} DPI · {lens} ({focus_mm:.1f}mm){lock_tag}{q_tag} · {ir_label}"
            self._lbl_meta.setText(meta_txt)
            self._lbl_meta.setToolTip(meta_txt)
            color = STATUS_WARN if ">22%" in str(ir_label) else TEXT_SECONDARY
            self._lbl_meta.setStyleSheet(f"color: {color}; background-color: #171717; padding: 3px 10px 0px 10px;")
        else:
            self._lbl_meta.setStyleSheet(f"color: {TEXT_SECONDARY}; background-color: #171717; padding: 3px 10px 0px 10px;")

        qimg = self._array_to_qimage(disp)
        pix = QPixmap.fromImage(qimg)
        self._preview.set_pixmap(pix)
        self._preview.set_display_image(qimg)

        before_disp = info_d.get("before_disp")
        if before_disp is not None:
            b_qimg = self._array_to_qimage(before_disp)
            self._preview.set_before_pixmap(QPixmap.fromImage(b_qimg))

        view_mode = str(self._combo_view.currentData() or "result")
        if view_mode == "result":
            self._filmstrip.set_frame_thumbnail(fidx, pix)
        is_gray = self.get_params(fidx).film_type == "bw_negative" or view_mode == "ir_mask"
        self._histogram.set_image(np.ascontiguousarray(disp, dtype=np.uint8), is_grayscale=is_gray)
