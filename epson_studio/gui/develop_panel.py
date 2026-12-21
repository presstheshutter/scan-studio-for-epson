# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 2 real-time non-destructive develop, Noritsu CMY+D, fine rotation & IR panel."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import numpy as np
from PyQt5.QtCore import QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ..frame_geometry import compute_effective_rotation_deg
from ..models import ScanResult
from ..processing import RenderParams
from .develop_controls import (
    build_develop_group,
    build_orient_group,
    contrast_param_to_slider,
    contrast_slider_to_param,
)
from .histogram_widget import HistogramWidget
from .noritsu_pad import COLOR_LOCK_BTN_STYLE, NoritsuKeypadWidget, apply_cmyd_delta, format_color_lock_label
from .preview_view import DevelopPreviewCanvas, PreviewZoomBar
from .workers import DevelopPreviewWorker

_PLACEHOLDER_TEXT = "Tab 1에서 프레임을 스캔하면 여기에 현상 결과가 표시됩니다."


class DevelopPanel(QWidget):
    """Tab 2 panel for non-destructive C-41/B&W/Slide develop, Noritsu CMY+D, rotation & IR."""

    paramsChanged = pyqtSignal(int)
    exportFrameRequested = pyqtSignal(int)
    exportAllRequested = pyqtSignal()
    colorLockToggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._frames: dict[int, ScanResult] = {}
        self._params: dict[int, RenderParams] = {}
        self._default_params = RenderParams()
        self._preview_gen = 0
        self._updating = False
        self._preview_landscape: bool = True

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

    def set_frame_result(self, frame_idx: int, res: ScanResult) -> None:
        self._frames[frame_idx] = res
        pre_rot = float((res.stitch_info or {}).get("pre_rotated_deg", 0.0) or 0.0)
        if frame_idx not in self._params:
            self._params[frame_idx] = replace(self._default_params, fine_rotation_deg=0.0)
        elif abs(pre_rot) > 1e-4 and abs(float(self._params[frame_idx].fine_rotation_deg)) > 1e-4:
            self._params[frame_idx] = replace(self._params[frame_idx], fine_rotation_deg=0.0)
        self._refresh_combo(select_idx=frame_idx)
        self.refresh_preview()

    def get_params(self, frame_idx: int) -> RenderParams:
        return self._params.get(frame_idx, self._default_params)

    def set_params(self, frame_idx: int, params: RenderParams) -> None:
        self._params[frame_idx] = replace(params)
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames:
                self.refresh_preview()
        self.paramsChanged.emit(frame_idx)

    def all_params(self) -> dict[int, RenderParams]:
        return {k: replace(v) for k, v in self._params.items()}

    def adjust_cmyd(self, frame_idx: int, axis: str, delta: int) -> RenderParams:
        cur = self._params.get(frame_idx, replace(self._default_params))
        updated = apply_cmyd_delta(cur, axis, delta)
        self._params[frame_idx] = updated
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames:
                self._debounce.start()
        self.paramsChanged.emit(frame_idx)
        return updated

    def reset_cmyd(self, frame_idx: int) -> RenderParams:
        return self.adjust_cmyd(frame_idx, "reset", 0)

    def rotate_frame(self, frame_idx: int, delta_deg: int) -> RenderParams:
        cur = self._params.get(frame_idx, replace(self._default_params))
        updated = replace(cur, rotation_deg=(int(cur.rotation_deg) + int(delta_deg)) % 360)
        self._params[frame_idx] = updated
        if self.current_frame_idx() == frame_idx:
            self._sync_controls_from_current()
            if frame_idx in self._frames:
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

    def clear(self) -> None:
        self._frames.clear()
        self._params.clear()
        self._exit_straighten_mode()
        self._refresh_combo()
        self._preview.set_pixmap(None)
        self._preview.set_placeholder_text(_PLACEHOLDER_TEXT)
        self._lbl_meta.setText("스캔 대기 중")
        self._lbl_meta.setToolTip("")
        self._histogram.set_image(None)

    def _build_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(QLabel("프레임:"))
        self._combo_frame = QComboBox()
        self._combo_frame.setMinimumWidth(72)
        self._combo_frame.currentIndexChanged.connect(self._on_frame_selected)
        top.addWidget(self._combo_frame)

        top.addWidget(QLabel("채널:"))
        self._combo_view = QComboBox()
        self._combo_view.addItem("결과 (현상 + IR)", "result")
        self._combo_view.addItem("원본 네거티브", "negative")
        self._combo_view.addItem("IR 먼지 마스크", "ir_mask")
        self._combo_view.currentIndexChanged.connect(lambda _: self.refresh_preview())
        top.addWidget(self._combo_view)

        self._btn_straighten = QPushButton("직선 수평 보정")
        self._btn_straighten.setCheckable(True)
        self._btn_straighten.setToolTip("프리뷰 위에서 수평/수직 기준선을 드래그해 미세 기울기를 자동 보정합니다.")
        self._btn_straighten.setStyleSheet(
            "QPushButton:checked { background-color: #d97706; border-color: #fbbf24; color: #0f172a; font-weight: bold; }"
        )
        self._btn_straighten.toggled.connect(self._on_straighten_toggled)
        top.addWidget(self._btn_straighten)
        self._btn_color_lock = QPushButton(format_color_lock_label(False))
        self._btn_color_lock.setCheckable(True)
        self._btn_color_lock.setStyleSheet(COLOR_LOCK_BTN_STYLE)
        self._btn_color_lock.setToolTip("홀더 전체 기준 필름 베이스·농도·화이트밸런스를 모든 컷에 동일 적용합니다.")
        self._btn_color_lock.toggled.connect(self.colorLockToggled.emit)
        top.addWidget(self._btn_color_lock)
        top.addStretch(1)
        self._zoom_bar = PreviewZoomBar()
        top.addWidget(self._zoom_bar)
        left.addLayout(top)

        self._lbl_meta = QLabel("스캔 대기 중")
        self._lbl_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._lbl_meta.setStyleSheet("color: #94a3b8; padding: 0 2px;")
        left.addWidget(self._lbl_meta)

        self._preview = DevelopPreviewCanvas(_PLACEHOLDER_TEXT)
        self._preview.straightenAngleChosen.connect(self._on_straighten_angle_chosen)
        self._preview.zoomChanged.connect(self._zoom_bar.set_zoom_label)
        self._zoom_bar.btn_fit.clicked.connect(self._preview.set_zoom_fit)
        self._zoom_bar.btn_out.clicked.connect(lambda: self._preview.zoom_by(1.0 / 1.2))
        self._zoom_bar.btn_in.clicked.connect(lambda: self._preview.zoom_by(1.2))
        self._zoom_bar.btn_1to1.clicked.connect(self._preview.set_zoom_one_to_one)
        left.addWidget(self._preview, stretch=1)
        lay.addLayout(left, stretch=3)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(308)

        right_inner = QWidget()
        right = QVBoxLayout(right_inner)
        right.setContentsMargins(2, 0, 6, 4)
        right.setSpacing(6)

        self._histogram = HistogramWidget()
        self._histogram.setMinimumHeight(105)
        right.addWidget(self._histogram)

        self._noritsu_pad = NoritsuKeypadWidget()
        self._noritsu_pad.adjusted.connect(self._on_noritsu_adjusted)
        self._noritsu_pad.resetRequested.connect(self._on_noritsu_reset)
        right.addWidget(self._noritsu_pad)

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
        right.addWidget(grp_orient)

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
        self._chk_ir = dw["chk_ir"]
        right.addWidget(grp_dev)

        btn_save_cur = QPushButton("현재 프레임 저장")
        btn_save_cur.setObjectName("primaryBtn")
        btn_save_cur.clicked.connect(self._on_export_current)
        right.addWidget(btn_save_cur)

        btn_save_all = QPushButton("스캔된 전체 저장")
        btn_save_all.clicked.connect(self._on_export_all)
        right.addWidget(btn_save_all)

        right.addStretch(1)
        scroll.setWidget(right_inner)
        lay.addWidget(scroll)

    def _refresh_combo(self, select_idx: Optional[int] = None) -> None:
        self._combo_frame.blockSignals(True)
        prev = select_idx if select_idx is not None else self.current_frame_idx()
        self._combo_frame.clear()
        for fidx in sorted(self._frames.keys()):
            self._combo_frame.addItem(f"F{fidx}", fidx)
        if prev is not None:
            pos = self._combo_frame.findData(prev)
            if pos >= 0:
                self._combo_frame.setCurrentIndex(pos)
        self._combo_frame.blockSignals(False)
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
        self._sync_controls_from_current()
        self.refresh_preview()

    def _on_straighten_toggled(self, checked: bool) -> None:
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
        self._params[fidx] = replace(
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
        self._sync_controls_from_current()
        self.paramsChanged.emit(fidx)
        self.refresh_preview()

    def _on_export_current(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is not None and fidx in self._frames:
            self.exportFrameRequested.emit(fidx)

    def _on_export_all(self) -> None:
        if self._frames:
            self.exportAllRequested.emit()

    def set_preview_landscape(self, landscape: bool) -> None:
        val = bool(landscape)
        if val == self._preview_landscape:
            return
        self._preview_landscape = val
        self.refresh_preview()

    def effective_params(self, frame_idx: int) -> RenderParams:
        """Return RenderParams with Tab 1 preview orientation folded into rotation_deg."""
        p = self.get_params(frame_idx)
        eff_rot = compute_effective_rotation_deg(p.rotation_deg, self._preview_landscape)
        return replace(p, rotation_deg=eff_rot)

    def refresh_preview(self) -> None:
        fidx = self.current_frame_idx()
        if fidx is None or fidx not in self._frames:
            return
        res = self._frames[fidx]
        p = self.effective_params(fidx)
        view_mode = str(self._combo_view.currentData() or "result")
        lens = str(getattr(res, "active_lens", "") or "TPU1 6400 DPI")
        focus_mm = float(getattr(res, "focus_plane_mm", 3.0))
        lock_tag = " · 컬러잠금" if p.locked_calibration is not None else ""
        meta_txt = f"F{fidx} · {res.width_px}×{res.height_px}px · {res.dpi} DPI · {lens} ({focus_mm:.1f}mm){lock_tag}"
        self._lbl_meta.setText(meta_txt)
        self._lbl_meta.setToolTip(meta_txt)
        self._preview_gen += 1
        self._preview_worker.enqueue(self._preview_gen, fidx, res.rgb, res.ir, res.dpi, p, view_mode)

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
            self._preview.set_pixmap(None)
            self._preview.set_placeholder_text(f"프리뷰 오류: {err}")
            return
        ir_label = (info or {}).get("ir_label")
        if ir_label and fidx in self._frames:
            res = self._frames[fidx]
            p = self.get_params(fidx)
            lens = str(getattr(res, "active_lens", "") or "TPU1 6400 DPI")
            focus_mm = float(getattr(res, "focus_plane_mm", 3.0))
            lock_tag = " · 컬러잠금" if p.locked_calibration is not None else ""
            meta_txt = f"F{fidx} · {res.width_px}×{res.height_px}px · {res.dpi} DPI · {lens} ({focus_mm:.1f}mm){lock_tag} · {ir_label}"
            self._lbl_meta.setText(meta_txt)
            self._lbl_meta.setToolTip(meta_txt)
            color = "#f59e0b" if ">22%" in str(ir_label) else "#94a3b8"
            self._lbl_meta.setStyleSheet(f"color: {color}; padding: 0 2px;")
        else:
            self._lbl_meta.setStyleSheet("color: #94a3b8; padding: 0 2px;")
        arr = np.ascontiguousarray(disp, dtype=np.uint8)
        h, w, c = arr.shape
        qimg = QImage(arr.data, w, h, w * c, QImage.Format_RGB888).copy()
        self._preview.set_pixmap(QPixmap.fromImage(qimg))
        is_gray = self.get_params(fidx).film_type == "bw_negative" or str(self._combo_view.currentData()) == "ir_mask"
        self._histogram.set_image(arr, is_grayscale=is_gray)
