# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 2 real-time non-destructive develop & IR dust inspection panel."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import numpy as np
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..models import ScanResult
from ..processing import RenderParams
from .histogram_widget import HistogramWidget
from .workers import DevelopPreviewWorker


class DevelopPanel(QWidget):
    """Tab 2 panel for non-destructive C-41/B&W/Slide develop, IR preview, and histogram."""

    paramsChanged = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._frames: dict[int, ScanResult] = {}
        self._params: dict[int, RenderParams] = {}
        self._default_params = RenderParams()
        self._preview_gen = 0
        self._updating = False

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
        self._preview_worker.stop()
        self._preview_worker.wait(5000)

    def set_default_film_type(self, film_type: str) -> None:
        self._default_params = replace(self._default_params, film_type=film_type)
        for k, p in list(self._params.items()):
            self._params[k] = replace(p, film_type=film_type)
        self.refresh_preview()

    def set_frame_result(self, frame_idx: int, res: ScanResult) -> None:
        self._frames[frame_idx] = res
        if frame_idx not in self._params:
            self._params[frame_idx] = replace(self._default_params)
        self._refresh_combo(select_idx=frame_idx)
        self.refresh_preview()

    def get_params(self, frame_idx: int) -> RenderParams:
        return self._params.get(frame_idx, self._default_params)

    def clear(self) -> None:
        self._frames.clear()
        self._params.clear()
        self._refresh_combo()
        self._lbl_img.setPixmap(QPixmap())
        self._lbl_img.setText("Tab 1에서 프레임을 스캔하면 여기에 현상 결과가 표시됩니다.")
        self._histogram.set_image(None)

    def _build_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        # Left: Preview
        left = QVBoxLayout()
        top = QHBoxLayout()
        top.addWidget(QLabel("프레임:"))
        self._combo_frame = QComboBox()
        self._combo_frame.currentIndexChanged.connect(self._on_frame_selected)
        top.addWidget(self._combo_frame)

        top.addWidget(QLabel("채널:"))
        self._combo_view = QComboBox()
        self._combo_view.addItem("결과 (현상 + IR)", "result")
        self._combo_view.addItem("원본 네거티브", "negative")
        self._combo_view.addItem("IR 먼지 마스크", "ir_mask")
        self._combo_view.currentIndexChanged.connect(lambda _: self.refresh_preview())
        top.addWidget(self._combo_view)
        top.addStretch(1)

        self._lbl_meta = QLabel("스캔 대기 중")
        top.addWidget(self._lbl_meta)
        left.addLayout(top)

        self._lbl_img = QLabel("Tab 1에서 프레임을 스캔하면 여기에 현상 결과가 표시됩니다.")
        self._lbl_img.setAlignment(Qt.AlignCenter)
        self._lbl_img.setMinimumSize(420, 360)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._lbl_img)
        left.addWidget(scroll, stretch=1)
        lay.addLayout(left, stretch=3)

        # Right: Controls & Histogram
        right = QVBoxLayout()
        self._histogram = HistogramWidget()
        self._histogram.setMinimumHeight(110)
        right.addWidget(self._histogram)

        grp = QGroupBox("현상 & IR 보정")
        form = QFormLayout(grp)
        self._sld_exp = self._make_slider(-250, 250, 0)
        self._sld_con = self._make_slider(50, 180, 100)
        self._sld_temp = self._make_slider(-50, 50, 0)
        self._sld_tint = self._make_slider(-50, 50, 0)
        self._sld_sat = self._make_slider(0, 200, 100)
        self._sld_sharp = self._make_slider(0, 150, 0)
        self._sld_ir = self._make_slider(10, 100, 55)
        self._chk_ir = QCheckBox("IR v3 먼지·스크래치 복원")
        self._chk_ir.setChecked(True)
        self._chk_ir.toggled.connect(lambda _: self._on_controls_edited())

        form.addRow("노출 (EV):", self._sld_exp)
        form.addRow("대비:", self._sld_con)
        form.addRow("색온도:", self._sld_temp)
        form.addRow("틴트:", self._sld_tint)
        form.addRow("채도:", self._sld_sat)
        form.addRow("선명도:", self._sld_sharp)
        form.addRow(self._chk_ir)
        form.addRow("IR 민감도:", self._sld_ir)

        rot_row = QHBoxLayout()
        btn_rot_l = QPushButton("↺ 90°")
        btn_rot_l.clicked.connect(lambda: self._rotate(-90))
        btn_rot_r = QPushButton("↻ 90°")
        btn_rot_r.clicked.connect(lambda: self._rotate(90))
        btn_reset = QPushButton("초기화")
        btn_reset.clicked.connect(self._reset_current)
        rot_row.addWidget(btn_rot_l)
        rot_row.addWidget(btn_rot_r)
        rot_row.addWidget(btn_reset)
        form.addRow(rot_row)

        right.addWidget(grp)
        right.addStretch(1)
        lay.addLayout(right, stretch=1)

    def _make_slider(self, lo: int, hi: int, val: int) -> QSlider:
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        s.valueChanged.connect(lambda _: self._on_controls_edited())
        return s

    def _refresh_combo(self, select_idx: Optional[int] = None) -> None:
        self._combo_frame.blockSignals(True)
        self._combo_frame.clear()
        for fidx in sorted(self._frames.keys()):
            self._combo_frame.addItem(f"F{fidx}", fidx)
        if select_idx is not None:
            pos = self._combo_frame.findData(select_idx)
            if pos >= 0:
                self._combo_frame.setCurrentIndex(pos)
        self._combo_frame.blockSignals(False)
        self._sync_controls_from_current()

    def _current_frame_idx(self) -> Optional[int]:
        val = self._combo_frame.currentData()
        return int(val) if val is not None else None

    def _sync_controls_from_current(self) -> None:
        fidx = self._current_frame_idx()
        p = self._params.get(fidx, self._default_params) if fidx is not None else self._default_params
        self._updating = True
        self._sld_exp.setValue(int(round(p.exposure_ev * 100)))
        self._sld_con.setValue(int(round(p.contrast * 100)))
        self._sld_temp.setValue(int(round(p.temperature)))
        self._sld_tint.setValue(int(round(p.tint)))
        self._sld_sat.setValue(int(round(p.saturation * 100)))
        self._sld_sharp.setValue(int(round(p.sharpness * 100)))
        self._sld_ir.setValue(int(round(p.ir_sensitivity * 100)))
        self._chk_ir.setChecked(bool(p.ir_dust_removal))
        self._updating = False

    def _on_frame_selected(self) -> None:
        self._sync_controls_from_current()
        self.refresh_preview()

    def _on_controls_edited(self) -> None:
        if self._updating:
            return
        fidx = self._current_frame_idx()
        if fidx is None:
            return
        cur = self._params.get(fidx, self._default_params)
        self._params[fidx] = replace(
            cur,
            exposure_ev=self._sld_exp.value() / 100.0,
            contrast=self._sld_con.value() / 100.0,
            temperature=float(self._sld_temp.value()),
            tint=float(self._sld_tint.value()),
            saturation=self._sld_sat.value() / 100.0,
            sharpness=self._sld_sharp.value() / 100.0,
            ir_dust_removal=self._chk_ir.isChecked(),
            ir_sensitivity=self._sld_ir.value() / 100.0,
        )
        self.paramsChanged.emit(fidx)
        self._debounce.start()

    def _rotate(self, delta: int) -> None:
        fidx = self._current_frame_idx()
        if fidx is None:
            return
        cur = self._params.get(fidx, self._default_params)
        self._params[fidx] = replace(cur, rotation_deg=(cur.rotation_deg + delta) % 360)
        self.refresh_preview()

    def _reset_current(self) -> None:
        fidx = self._current_frame_idx()
        if fidx is None:
            return
        self._params[fidx] = replace(self._default_params)
        self._sync_controls_from_current()
        self.refresh_preview()

    def refresh_preview(self) -> None:
        fidx = self._current_frame_idx()
        if fidx is None or fidx not in self._frames:
            return
        res = self._frames[fidx]
        p = self.get_params(fidx)
        view_mode = str(self._combo_view.currentData() or "result")
        self._lbl_meta.setText(f"F{fidx} · {res.width_px}×{res.height_px}px · {res.dpi} DPI · {res.bit_depth}-bit")
        self._preview_gen += 1
        self._preview_worker.enqueue(self._preview_gen, fidx, res.rgb, res.ir, res.dpi, p, view_mode)

    def _on_preview_ready(self, gen: int, fidx: int, disp: Optional[np.ndarray], err: Optional[str]) -> None:
        if gen != self._preview_gen:
            return
        if err or disp is None:
            self._lbl_img.setText(f"프리뷰 오류: {err}")
            return
        arr = np.ascontiguousarray(disp, dtype=np.uint8)
        h, w, c = arr.shape
        qimg = QImage(arr.data, w, h, w * c, QImage.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg)
        self._lbl_img.setPixmap(pix.scaled(self._lbl_img.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._histogram.set_image(arr)
