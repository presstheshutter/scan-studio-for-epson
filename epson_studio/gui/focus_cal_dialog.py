# SPDX-License-Identifier: GPL-3.0-or-later
"""Software focus calibration helper dialog for fixed-focus Epson Perfection V700/V850 scanners."""
from __future__ import annotations

from datetime import datetime
import threading
from typing import Optional

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..focus import (
    FocusMeasurement,
    compute_laplacian_variance,
    compute_tenengrad_score,
    find_best_focus_measurement,
)


class SharpnessChartWidget(QWidget):
    """Pure QPainter line+dot chart plotting Holder Height (mm) vs Laplacian Sharpness Score."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumSize(340, 200)
        self._points: list[FocusMeasurement] = []

    def set_measurements(self, points: list[FocusMeasurement]) -> None:
        self._points = sorted(points, key=lambda p: p.height_mm)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#111622"))

        plot = QRectF(52, 20, max(60, self.width() - 72), max(60, self.height() - 52))
        p.setPen(QPen(QColor("#334155"), 1.0))
        p.drawRect(plot)

        if not self._points:
            p.setPen(QColor("#94a3b8"))
            p.drawText(plot, Qt.AlignCenter, "홀더 높이를 변경하며 100% 크롭 스캔을 실행하면\n선예도 곡선이 여기에 표시됩니다.")
            return

        xs = [pt.height_mm for pt in self._points]
        ys = [pt.laplacian_score for pt in self._points]
        x_min, x_max = min(xs), max(xs)
        if abs(x_max - x_min) < 0.2:
            x_min -= 0.5
            x_max += 0.5
        y_min = 0.0
        y_max = max(ys) * 1.15 if max(ys) > 0 else 1.0

        p.setFont(QFont("Consolas", 8))
        for i in range(5):
            frac = i / 4.0
            gy = plot.bottom() - frac * plot.height()
            p.setPen(QPen(QColor("#1e293b"), 1.0))
            p.drawLine(QPointF(plot.left(), gy), QPointF(plot.right(), gy))
            p.setPen(QColor("#94a3b8"))
            val = y_min + frac * (y_max - y_min)
            p.drawText(QRectF(2, gy - 8, 46, 16), Qt.AlignRight | Qt.AlignVCenter, f"{val:.1f}")

        pts_px: list[QPointF] = []
        for pt in self._points:
            nx = (pt.height_mm - x_min) / max(1e-6, x_max - x_min)
            ny = (pt.laplacian_score - y_min) / max(1e-6, y_max - y_min)
            pts_px.append(QPointF(plot.left() + nx * plot.width(), plot.bottom() - ny * plot.height()))

        if len(pts_px) >= 2:
            path = QPainterPath(pts_px[0])
            for q in pts_px[1:]:
                path.lineTo(q)
            p.setPen(QPen(QColor("#38bdf8"), 2.0))
            p.drawPath(path)

        best = find_best_focus_measurement(self._points)
        for pt, px in zip(self._points, pts_px):
            is_best = best is not None and pt is best
            p.setBrush(QColor("#22c55e") if is_best else QColor("#38bdf8"))
            p.setPen(QPen(QColor("#0f172a"), 1.2))
            r = 6.0 if is_best else 4.5
            p.drawEllipse(px, r, r)
            p.setPen(QColor("#e2e8f0"))
            p.drawText(QRectF(px.x() - 24, plot.bottom() + 4, 48, 16), Qt.AlignCenter, f"{pt.height_mm:.2f}")
            if is_best:
                p.setPen(QColor("#4ade80"))
                p.drawText(
                    QRectF(px.x() - 40, max(2.0, px.y() - 20), 80, 16),
                    Qt.AlignCenter,
                    f"최적 {pt.height_mm:.2f}mm",
                )

        p.setPen(QColor("#94a3b8"))
        p.drawText(QRectF(plot.left(), self.height() - 18, plot.width(), 16), Qt.AlignCenter, "홀더 높이 (mm)")


class _FocusScanWorker(QThread):
    finishedCrop = pyqtSignal(object, float, float, float, int)
    failedCrop = pyqtSignal(str)

    def __init__(
        self,
        scanner,
        usb_lock: threading.Lock,
        center_x_mm: float,
        center_y_mm: float,
        dpi: int,
        holder_height_mm: float,
        film_type: str,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.scanner = scanner
        self.usb_lock = usb_lock
        self.center_x_mm = center_x_mm
        self.center_y_mm = center_y_mm
        self.dpi = dpi
        self.holder_height_mm = holder_height_mm
        self.film_type = film_type

    def run(self) -> None:
        try:
            with self.usb_lock:
                res = self.scanner.scan_focus_crop(
                    center_x_mm=self.center_x_mm,
                    center_y_mm=self.center_y_mm,
                    crop_mm=8.0,
                    dpi=self.dpi,
                    film_type=self.film_type,
                    holder_height_mm=self.holder_height_mm,
                )
            lap = compute_laplacian_variance(res.rgb)
            ten = compute_tenengrad_score(res.rgb)
            self.finishedCrop.emit(res.rgb, lap, ten, self.holder_height_mm, self.dpi)
        except Exception as exc:
            self.failedCrop.emit(str(exc))


class FocusCalibrationDialog(QDialog):
    """Interactive holder-height sharpness calibration helper for Epson V700/V850."""

    def __init__(
        self,
        scanner,
        usb_lock: threading.Lock,
        initial_center_mm: tuple[float, float] = (36.0, 28.0),
        film_type: str = "color_negative",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Epson 포커스 캘리브레이션 도우미 (홀더 높이 최적화)")
        self.resize(820, 560)
        self._scanner = scanner
        self._usb_lock = usb_lock
        self._film_type = film_type
        self.measurements: list[FocusMeasurement] = []
        self._worker: Optional[_FocusScanWorker] = None

        root = QVBoxLayout(self)
        info = QLabel(
            "Epson V700/V800/V850은 고정 초점 렌즈이므로 필름 홀더 높이 조절기(또는 심)를 바꿔가며 "
            "중앙 100% 등배 크롭의 라플라시안 분산 선예도 점수를 비교해 최적 높이를 찾습니다."
        )
        info.setWordWrap(True)
        root.addWidget(info)

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel("현재 홀더 높이(mm):"))
        self._spin_height = QDoubleSpinBox()
        self._spin_height.setRange(0.0, 6.0)
        self._spin_height.setSingleStep(0.25)
        self._spin_height.setValue(2.50)
        ctrl_row.addWidget(self._spin_height)

        ctrl_row.addWidget(QLabel("중심 X(mm):"))
        self._spin_cx = QDoubleSpinBox()
        self._spin_cx.setRange(5.0, 144.0)
        self._spin_cx.setValue(float(initial_center_mm[0]))
        ctrl_row.addWidget(self._spin_cx)

        ctrl_row.addWidget(QLabel("중심 Y(mm):"))
        self._spin_cy = QDoubleSpinBox()
        self._spin_cy.setRange(5.0, 242.0)
        self._spin_cy.setValue(float(initial_center_mm[1]))
        ctrl_row.addWidget(self._spin_cy)

        ctrl_row.addWidget(QLabel("DPI:"))
        self._combo_dpi = QComboBox()
        for d in (2400, 3200, 4800):
            self._combo_dpi.addItem(f"{d} DPI", d)
        self._combo_dpi.setCurrentIndex(1)
        ctrl_row.addWidget(self._combo_dpi)

        self._btn_scan = QPushButton("100% 크롭 스캔 & 선예도 측정")
        self._btn_scan.clicked.connect(self._on_scan_clicked)
        ctrl_row.addWidget(self._btn_scan)
        root.addLayout(ctrl_row)

        mid_row = QHBoxLayout()
        crop_grp = QGroupBox("100% 등배 크롭 미리보기")
        crop_lay = QVBoxLayout(crop_grp)
        self._lbl_crop = QLabel("측정 대기 중")
        self._lbl_crop.setMinimumSize(240, 240)
        self._lbl_crop.setAlignment(Qt.AlignCenter)
        crop_lay.addWidget(self._lbl_crop)
        mid_row.addWidget(crop_grp, stretch=1)

        chart_grp = QGroupBox("홀더 높이별 선예도 그래프 (Laplacian Variance)")
        chart_lay = QVBoxLayout(chart_grp)
        self._chart = SharpnessChartWidget()
        chart_lay.addWidget(self._chart)
        mid_row.addWidget(chart_grp, stretch=2)
        root.addLayout(mid_row, stretch=2)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["홀더 높이 (mm)", "라플라시안 선예도", "Tenengrad", "비고"])
        self._table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self._table, stretch=1)

        btn_row = QHBoxLayout()
        self._lbl_best = QLabel("최적 높이: 아직 측정 없음")
        btn_row.addWidget(self._lbl_best)
        btn_row.addStretch(1)
        self._btn_clear = QPushButton("기록 초기화")
        self._btn_clear.clicked.connect(self.clear_measurements)
        btn_row.addWidget(self._btn_clear)
        btn_close = QPushButton("닫기")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

    def _on_scan_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._btn_scan.setEnabled(False)
        self._btn_scan.setText("측정 스캔 중...")
        self._worker = _FocusScanWorker(
            scanner=self._scanner,
            usb_lock=self._usb_lock,
            center_x_mm=self._spin_cx.value(),
            center_y_mm=self._spin_cy.value(),
            dpi=int(self._combo_dpi.currentData()),
            holder_height_mm=self._spin_height.value(),
            film_type=self._film_type,
            parent=self,
        )
        self._worker.finishedCrop.connect(self._on_crop_finished)
        self._worker.failedCrop.connect(self._on_crop_failed)
        self._worker.start()

    def _on_crop_finished(self, rgb: np.ndarray, lap: float, ten: float, height_mm: float, dpi: int) -> None:
        self._btn_scan.setEnabled(True)
        self._btn_scan.setText("100% 크롭 스캔 & 선예도 측정")
        u8 = (rgb >> 8).astype(np.uint8) if rgb.dtype == np.uint16 else rgb.astype(np.uint8)
        u8 = np.ascontiguousarray(u8)
        h, w, c = u8.shape
        qimg = QImage(u8.data, w, h, w * c, QImage.Format_RGB888).copy()
        self._lbl_crop.setPixmap(QPixmap.fromImage(qimg).scaled(240, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation))

        m = FocusMeasurement(
            height_mm=float(height_mm),
            laplacian_score=float(lap),
            tenengrad_score=float(ten),
            dpi=int(dpi),
            crop_rgb_u8=u8,
            timestamp=datetime.now().strftime("%H:%M:%S"),
        )
        self.record_measurement(m)

    def _on_crop_failed(self, err: str) -> None:
        self._btn_scan.setEnabled(True)
        self._btn_scan.setText("100% 크롭 스캔 & 선예도 측정")
        QMessageBox.warning(self, "포커스 캘리브레이션 오류", f"크롭 스캔 실패:\n{err}")

    def record_measurement(self, m: FocusMeasurement) -> None:
        self.measurements.append(m)
        self._chart.set_measurements(self.measurements)
        self._refresh_table()

    def clear_measurements(self) -> None:
        self.measurements.clear()
        self._chart.set_measurements([])
        self._refresh_table()

    def _refresh_table(self) -> None:
        best = find_best_focus_measurement(self.measurements)
        self._table.setRowCount(len(self.measurements))
        for r, m in enumerate(self.measurements):
            is_best = best is not None and m is best
            self._table.setItem(r, 0, QTableWidgetItem(f"{m.height_mm:.2f}"))
            self._table.setItem(r, 1, QTableWidgetItem(f"{m.laplacian_score:.2f}"))
            self._table.setItem(r, 2, QTableWidgetItem(f"{m.tenengrad_score:.2f}"))
            note = "★ 최적 선예도" if is_best else m.timestamp
            self._table.setItem(r, 3, QTableWidgetItem(note))
        if best is not None:
            self._lbl_best.setText(
                f"최적 홀더 높이: {best.height_mm:.2f} mm (선예도 {best.laplacian_score:.2f})"
            )
        else:
            self._lbl_best.setText("최적 높이: 아직 측정 없음")
