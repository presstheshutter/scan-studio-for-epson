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
    QProgressBar,
    QPushButton,
    QSizePolicy,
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
from ..i18n import tr
from .focus_tutorial import FocusTutorialBannerWidget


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
        p.fillRect(self.rect(), QColor("#181818"))

        plot = QRectF(52, 20, max(60, self.width() - 72), max(60, self.height() - 52))
        p.setPen(QPen(QColor("#333333"), 1.0))
        p.drawRect(plot)

        if not self._points:
            p.setPen(QColor("#9a9a9a"))
            p.drawText(plot, Qt.AlignCenter, tr("focus_cal.chart_empty"))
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
            p.setPen(QPen(QColor("#292929"), 1.0))
            p.drawLine(QPointF(plot.left(), gy), QPointF(plot.right(), gy))
            p.setPen(QColor("#9a9a9a"))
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
            p.setPen(QPen(QColor("#d0d0d0"), 2.0))
            p.drawPath(path)

        best = find_best_focus_measurement(self._points)
        for pt, px in zip(self._points, pts_px):
            is_best = best is not None and pt is best
            p.setBrush(QColor("#78c68a") if is_best else QColor("#e0e0e0"))
            p.setPen(QPen(QColor("#1e1e1e"), 1.2))
            r = 6.0 if is_best else 4.5
            p.drawEllipse(px, r, r)
            p.setPen(QColor("#e0e0e0"))
            p.drawText(QRectF(px.x() - 24, plot.bottom() + 4, 48, 16), Qt.AlignCenter, f"{pt.height_mm:.2f}")
            if is_best:
                p.setPen(QColor("#78c68a"))
                p.drawText(
                    QRectF(px.x() - 40, max(2.0, px.y() - 20), 80, 16),
                    Qt.AlignCenter,
                    tr("focus_cal.chart_best", height=pt.height_mm),
                )

        p.setPen(QColor("#9a9a9a"))
        p.drawText(QRectF(plot.left(), self.height() - 18, plot.width(), 16), Qt.AlignCenter, tr("focus_cal.chart_xaxis"))


class _FocusScanWorker(QThread):
    progressChanged = pyqtSignal(int, str)
    finishedCrop = pyqtSignal(object, float, float, float, int)
    cancelledCrop = pyqtSignal(str)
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
        self.cancel_event = threading.Event()

    def cancel(self, force_abort_io: bool = False) -> None:
        self.cancel_event.set()
        if force_abort_io:
            try:
                self.scanner.cancel_pending_io()
            except Exception:
                pass

    def _emit_prog(self, frac: float, msg: str) -> None:
        self.progressChanged.emit(max(0, min(100, int(round(frac * 100)))), msg)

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
                    cancel_event=self.cancel_event,
                    progress_cb=self._emit_prog,
                )
            lap = compute_laplacian_variance(res.rgb)
            ten = compute_tenengrad_score(res.rgb)
            self.finishedCrop.emit(res.rgb, lap, ten, self.holder_height_mm, self.dpi)
        except InterruptedError as exc:
            self.cancelledCrop.emit(str(exc))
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
        tutorial_mode: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("focus_cal.title"))
        self.resize(840, 660)
        self._scanner = scanner
        self._usb_lock = usb_lock
        self._film_type = film_type
        self.measurements: list[FocusMeasurement] = []
        self._worker: Optional[_FocusScanWorker] = None
        self._tutorial_active = False
        self._is_scanning = False

        root = QVBoxLayout(self)
        info = QLabel(tr("focus_cal.info"))
        info.setWordWrap(True)
        root.addWidget(info)

        self._tutorial_banner = FocusTutorialBannerWidget(parent=self)
        self._tutorial_banner.closeRequested.connect(lambda: self.set_tutorial_mode(False))
        self._tutorial_banner.completeRequested.connect(self._on_tutorial_completed)
        root.addWidget(self._tutorial_banner)

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel(tr("focus_cal.lbl_height")))
        self._spin_height = QDoubleSpinBox()
        self._spin_height.setRange(0.0, 6.0)
        self._spin_height.setSingleStep(0.25)
        self._spin_height.setValue(2.50)
        self._spin_height.valueChanged.connect(self._sync_tutorial_banner)
        ctrl_row.addWidget(self._spin_height)

        ctrl_row.addWidget(QLabel(tr("focus_cal.lbl_cx")))
        self._spin_cx = QDoubleSpinBox()
        max_x = max(10.0, float(getattr(scanner, "bed_width_mm", 149.0)) - 5.0)
        self._spin_cx.setRange(5.0, max_x)
        self._spin_cx.setValue(min(max_x, max(5.0, float(initial_center_mm[0]))))
        ctrl_row.addWidget(self._spin_cx)

        ctrl_row.addWidget(QLabel(tr("focus_cal.lbl_cy")))
        self._spin_cy = QDoubleSpinBox()
        max_y = max(10.0, float(getattr(scanner, "bed_height_mm", 246.0)) - 5.0)
        self._spin_cy.setRange(5.0, max_y)
        self._spin_cy.setValue(min(max_y, max(5.0, float(initial_center_mm[1]))))
        ctrl_row.addWidget(self._spin_cy)

        ctrl_row.addWidget(QLabel("DPI:"))
        self._combo_dpi = QComboBox()
        for d in (2400, 3200, 4800):
            self._combo_dpi.addItem(f"{d} DPI", d)
        self._combo_dpi.setCurrentIndex(0)
        ctrl_row.addWidget(self._combo_dpi)

        self._btn_scan = QPushButton(tr("focus_cal.btn_scan"))
        self._btn_scan.clicked.connect(self._on_scan_clicked)
        ctrl_row.addWidget(self._btn_scan)

        self._btn_cancel = QPushButton(tr("focus_cal.btn_cancel"))
        self._btn_cancel.setEnabled(False)
        self._btn_cancel.clicked.connect(self._on_cancel_clicked)
        ctrl_row.addWidget(self._btn_cancel)
        root.addLayout(ctrl_row)

        prog_row = QHBoxLayout()
        self._progress = QProgressBar()
        self._progress.setMaximumHeight(14)
        self._progress.setValue(0)
        self._lbl_status = QLabel(tr("common.idle"))
        self._lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._lbl_status.setMinimumWidth(0)
        prog_row.addWidget(self._progress, stretch=1)
        prog_row.addWidget(self._lbl_status, stretch=2)
        root.addLayout(prog_row)

        mid_row = QHBoxLayout()
        crop_grp = QGroupBox(tr("focus_cal.grp_crop"))
        crop_lay = QVBoxLayout(crop_grp)
        self._lbl_crop = QLabel(tr("focus_cal.crop_waiting"))
        self._lbl_crop.setMinimumSize(240, 240)
        self._lbl_crop.setAlignment(Qt.AlignCenter)
        crop_lay.addWidget(self._lbl_crop)
        mid_row.addWidget(crop_grp, stretch=1)

        chart_grp = QGroupBox(tr("focus_cal.grp_chart"))
        chart_lay = QVBoxLayout(chart_grp)
        self._chart = SharpnessChartWidget()
        chart_lay.addWidget(self._chart)
        mid_row.addWidget(chart_grp, stretch=2)
        root.addLayout(mid_row, stretch=2)

        self._table = QTableWidget(0, 4)
        self._table.setMinimumHeight(120)
        self._table.setHorizontalHeaderLabels([
            tr("focus_cal.col_height"),
            tr("focus_cal.col_lap"),
            tr("focus_cal.col_ten"),
            tr("focus_cal.col_note"),
        ])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setSelectionBehavior(QTableWidget.SelectRows)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.cellClicked.connect(self._on_table_row_selected)
        self._table.currentCellChanged.connect(self._on_current_cell_changed)
        root.addWidget(self._table, stretch=1)

        btn_row = QHBoxLayout()
        self._lbl_best = QLabel(tr("focus_cal.best_none"))
        btn_row.addWidget(self._lbl_best)
        btn_row.addStretch(1)
        self._btn_tutorial = QPushButton(tr("focus_cal.btn_tutorial_start"))
        self._btn_tutorial.clicked.connect(lambda: self.set_tutorial_mode(not self._tutorial_active))
        btn_row.addWidget(self._btn_tutorial)
        self._btn_clear = QPushButton(tr("focus_cal.btn_clear"))
        self._btn_clear.clicked.connect(self.clear_measurements)
        btn_row.addWidget(self._btn_clear)
        btn_close = QPushButton(tr("common.close"))
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        for btn in (self._btn_scan, self._btn_cancel, self._btn_tutorial, self._btn_clear, btn_close):
            btn.setAutoDefault(False)
            btn.setDefault(False)

        self.set_tutorial_mode(tutorial_mode)
        self._update_input_locks()

    def _set_status_text(self, text: str) -> None:
        self._lbl_status.setText(text)
        self._lbl_status.setToolTip(text)

    def _update_input_locks(self) -> None:
        busy = self._is_scanning
        has_records = len(self.measurements) > 0
        self._spin_height.setEnabled(not busy)
        lock_tip = tr("focus_cal.lock_tip") if has_records else ""
        for w in (self._spin_cx, self._spin_cy, self._combo_dpi):
            w.setEnabled((not busy) and (not has_records))
            w.setToolTip(lock_tip)
        self._btn_clear.setEnabled(not busy)
        self._btn_tutorial.setEnabled(not busy)
        self._tutorial_banner.set_busy(busy)

    def _set_scanning_ui(self, busy: bool, status_text: Optional[str] = None) -> None:
        self._is_scanning = bool(busy)
        self._btn_scan.setEnabled(not busy)
        self._btn_scan.setText(tr("focus_cal.btn_scanning") if busy else tr("focus_cal.btn_scan"))
        self._btn_cancel.setEnabled(busy)
        self._update_input_locks()
        if status_text is not None:
            self._set_status_text(status_text)

    def _on_scan_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._progress.setValue(0)
        self._set_scanning_ui(True, tr("focus_cal.status_start"))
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
        self._worker.progressChanged.connect(self._on_crop_progress)
        self._worker.finishedCrop.connect(self._on_crop_finished)
        self._worker.cancelledCrop.connect(self._on_crop_cancelled)
        self._worker.failedCrop.connect(self._on_crop_failed)
        self._worker.start()

    def _on_cancel_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            self._set_status_text(tr("focus_cal.status_cancel_req"))
            self._worker.cancel()

    def _on_crop_progress(self, pct: int, msg: str) -> None:
        self._progress.setValue(pct)
        self._set_status_text(msg)

    def _display_crop_u8(self, u8: Optional[np.ndarray]) -> None:
        if u8 is None or u8.size == 0:
            return
        arr = (u8 >> 8).astype(np.uint8) if u8.dtype == np.uint16 else u8.astype(np.uint8, copy=False)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        elif arr.ndim == 3 and arr.shape[2] >= 4:
            arr = arr[:, :, :3]
        elif arr.ndim != 3 or arr.shape[2] < 3:
            return
        arr = np.ascontiguousarray(arr)
        h, w, c = arr.shape
        qimg = QImage(arr.data, w, h, w * c, QImage.Format_RGB888).copy()
        self._lbl_crop.setPixmap(QPixmap.fromImage(qimg).scaled(240, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _on_current_cell_changed(self, row: int, col: int, _prev_row: int, _prev_col: int) -> None:
        if row >= 0:
            self._on_table_row_selected(row, max(0, col))

    def _on_table_row_selected(self, row: int, _col: int) -> None:
        if 0 <= row < len(self.measurements):
            m = self.measurements[row]
            if m.crop_rgb_u8 is not None:
                self._display_crop_u8(m.crop_rgb_u8)
                self._set_status_text(tr("focus_cal.status_preview", height=m.height_mm, score=m.laplacian_score))

    def set_tutorial_mode(self, enabled: bool) -> None:
        self._tutorial_active = bool(enabled)
        self._tutorial_banner.setVisible(self._tutorial_active)
        self._btn_tutorial.setText(tr("focus_cal.btn_tutorial_stop") if self._tutorial_active else tr("focus_cal.btn_tutorial_start"))
        self._sync_tutorial_banner()

    def _sync_tutorial_banner(self, *_args) -> None:
        self._tutorial_banner.update_state(self.measurements, current_height_mm=self._spin_height.value())

    def _on_tutorial_completed(self) -> None:
        best = find_best_focus_measurement(self.measurements)
        if best is not None:
            self._set_status_text(tr("focus_cal.status_tut_done", height=best.height_mm))
        self.set_tutorial_mode(False)

    def _on_crop_finished(self, rgb: np.ndarray, lap: float, ten: float, height_mm: float, dpi: int) -> None:
        self._progress.setValue(100)
        self._set_scanning_ui(False, tr("focus_cal.status_done", height=height_mm, score=lap))
        u8 = (rgb >> 8).astype(np.uint8) if rgb.dtype == np.uint16 else rgb.astype(np.uint8)
        u8 = np.ascontiguousarray(u8)
        self._display_crop_u8(u8)

        m = FocusMeasurement(
            height_mm=float(height_mm),
            laplacian_score=float(lap),
            tenengrad_score=float(ten),
            dpi=int(dpi),
            crop_rgb_u8=u8,
            timestamp=datetime.now().strftime("%H:%M:%S"),
        )
        self.record_measurement(m)

    def _on_crop_cancelled(self, msg: str) -> None:
        self._set_scanning_ui(False, msg or tr("focus_cal.status_cancelled"))

    def _on_crop_failed(self, err: str) -> None:
        self._set_scanning_ui(False, tr("common.error_prefix", err=err))
        QMessageBox.warning(self, tr("focus_cal.err_title"), tr("focus_cal.err_body", err=err))

    def _stop_worker_safely(self) -> None:
        w = self._worker
        if w is not None and w.isRunning():
            w.cancel(force_abort_io=False)
            if not w.wait(3000):
                w.cancel(force_abort_io=True)
                if not w.wait(2000):
                    # Detach from dialog so Qt never aborts with 'QThread: Destroyed while thread is still running'
                    w.setParent(None)
                    w.finished.connect(w.deleteLater)
            self._worker = None

    def accept(self) -> None:
        self._stop_worker_safely()
        super().accept()

    def reject(self) -> None:
        self._stop_worker_safely()
        super().reject()

    def closeEvent(self, event) -> None:
        self._stop_worker_safely()
        super().closeEvent(event)

    def record_measurement(self, m: FocusMeasurement) -> None:
        self.measurements.append(m)
        self._chart.set_measurements(self.measurements)
        self._refresh_table()

    def clear_measurements(self) -> None:
        self.measurements.clear()
        self._chart.set_measurements([])
        self._lbl_crop.clear()
        self._lbl_crop.setText(tr("focus_cal.crop_waiting"))
        self._refresh_table()

    def _refresh_table(self) -> None:
        best = find_best_focus_measurement(self.measurements)
        was_blocked = self._table.blockSignals(True)
        try:
            self._table.setRowCount(len(self.measurements))
            for r, m in enumerate(self.measurements):
                is_best = best is not None and m is best
                self._table.setItem(r, 0, QTableWidgetItem(f"{m.height_mm:.2f}"))
                self._table.setItem(r, 1, QTableWidgetItem(f"{m.laplacian_score:.2f}"))
                self._table.setItem(r, 2, QTableWidgetItem(f"{m.tenengrad_score:.2f}"))
                note = tr("focus_cal.note_best") if is_best else m.timestamp
                self._table.setItem(r, 3, QTableWidgetItem(note))
            if self.measurements:
                self._table.selectRow(len(self.measurements) - 1)
        finally:
            self._table.blockSignals(was_blocked)
        if best is not None:
            self._lbl_best.setText(tr("focus_cal.best_fmt", height=best.height_mm, score=best.laplacian_score))
        else:
            self._lbl_best.setText(tr("focus_cal.best_none"))
        self._update_input_locks()
        self._sync_tutorial_banner()
