# SPDX-License-Identifier: GPL-3.0-or-later
"""Main PyQt5 studio window for Scan Studio for Epson (Perfection V700 / V750 / V800 / V850)."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional

import numpy as np
from PyQt5.QtCore import QSettings, Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..models import EpsonDiagnostic, FrameBox, ScanResult
from ..scanner import EpsonScanner
from ..simulator import SimulatedEpsonScanner
from ..transport import EpsonDeviceSummary, create_epson_transport, discover_epson_scanners
from .develop_panel import DevelopPanel
from .flatbed_canvas import FlatbedCanvasWidget, build_epson_holder_preset
from .focus_cal_dialog import FocusCalibrationDialog
from .theme import DARK_STYLESHEET, UI_FONT
from .workers import ExportWorker, FlatbedScanWorker


class EpsonMainWindow(QMainWindow):
    """Standalone Scan Studio for Epson main window."""

    def __init__(
        self,
        initial_simulation: bool = False,
        auto_connect: bool = True,
        settings: Optional[QSettings] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"{__app_name__} v{__version__} (V700 · V750 · V800 · V850)")
        self.resize(1300, 820)
        self.setStyleSheet(DARK_STYLESHEET)

        self.real_scanner = EpsonScanner()
        self.sim_scanner = SimulatedEpsonScanner()
        self._simulation_mode = initial_simulation
        self._auto_connect = auto_connect
        self._settings = settings if settings is not None else QSettings("ScanStudioForEpson", "ScanStudioForEpson")
        self._usb_lock = threading.Lock()
        self._worker: Optional[FlatbedScanWorker] = None
        self._export_worker = ExportWorker(parent=self)
        self._export_worker.frameExported.connect(lambda idx, p: self._log(f"[저장 완료] F{idx} → {p}"))
        self._export_worker.exportFailed.connect(lambda idx, err: self._log(f"[저장 실패] F{idx}: {err}"))
        self._export_worker.start()

        self._output_dir = str(Path.cwd() / "scans")
        self._scanned_frames: dict[int, ScanResult] = {}
        self._is_busy = False

        self._build_ui()
        self._apply_preset("v700_35mm_12")
        self._refresh_scanner_list(bind=not initial_simulation)

        if initial_simulation:
            self._chk_sim.setChecked(True)
        elif self._auto_connect:
            QTimer.singleShot(250, self._on_connect_clicked)

    def _active_scanner(self):
        return self.sim_scanner if self._simulation_mode else self.real_scanner

    def _log(self, msg: str) -> None:
        self._log_box.appendPlainText(msg)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(8)

        # Toolbar
        toolbar = QFrame()
        toolbar.setStyleSheet("QFrame { background-color: #1c2029; border: 1px solid #2b3240; border-radius: 6px; }")
        tb = QHBoxLayout(toolbar)
        tb.setContentsMargins(8, 5, 8, 5)
        tb.setSpacing(6)

        title = QLabel(__app_name__)
        title.setFont(QFont(UI_FONT, 11, QFont.Bold))
        title.setStyleSheet("color: #f8fafc; border: none;")
        tb.addWidget(title)

        self._lbl_status = QLabel("● 미연결")
        self._lbl_status.setStyleSheet("color: #94a3b8; border: none; font-weight: bold;")
        tb.addWidget(self._lbl_status)

        self._combo_scanner = QComboBox()
        self._combo_scanner.setMinimumWidth(180)
        self._combo_scanner.currentIndexChanged.connect(self._on_scanner_selected)
        tb.addWidget(self._combo_scanner, stretch=1)

        btn_refresh = QPushButton("새로고침")
        btn_refresh.clicked.connect(lambda: self._refresh_scanner_list(bind=True))
        tb.addWidget(btn_refresh)

        self._chk_sim = QCheckBox("시뮬레이션")
        self._chk_sim.toggled.connect(self._on_sim_toggled)
        tb.addWidget(self._chk_sim)

        self._btn_connect = QPushButton("연결 / 진단")
        self._btn_connect.clicked.connect(self._on_connect_clicked)
        tb.addWidget(self._btn_connect)

        btn_about = QPushButton("정보 / 라이선스")
        btn_about.clicked.connect(self._on_about_clicked)
        tb.addWidget(btn_about)
        outer.addWidget(toolbar)

        # Main split
        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter, stretch=1)

        self._tabs = QTabWidget()
        splitter.addWidget(self._tabs)
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([950, 330])

        self._tabs.addTab(self._build_flatbed_tab(), "1. 평판 TPU 프리뷰 && 프레임 지정")
        self._develop_panel = DevelopPanel()
        self._tabs.addTab(self._develop_panel, "2. 프레임 현상 && IR 먼지 확인")

    def _build_flatbed_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        row1 = QHBoxLayout()
        self._btn_overview = QPushButton("평판 전체 프리뷰 스캔 (TPU 300 DPI)")
        self._btn_overview.setObjectName("primaryBtn")
        self._btn_overview.clicked.connect(self._on_overview_clicked)
        row1.addWidget(self._btn_overview)

        self._btn_focus_cal = QPushButton("포커스 캘리브레이션")
        self._btn_focus_cal.clicked.connect(self._open_focus_calibration)
        row1.addWidget(self._btn_focus_cal)

        row1.addStretch(1)
        for lbl, key in [
            ("35mm 12컷", "v700_35mm_12"),
            ("120 6×6", "v700_120_6x6"),
            ("120 6×7", "v700_120_6x7"),
            ("4×5 2매", "v700_4x5_2"),
            ("슬라이드 12컷", "v700_slide_12"),
        ]:
            b = QPushButton(lbl)
            b.clicked.connect(lambda _=False, k=key: self._apply_preset(k))
            row1.addWidget(b)
        lay.addLayout(row1)

        self._canvas = FlatbedCanvasWidget()
        self._canvas.framesChanged.connect(self._refresh_frame_list)
        self._canvas.frameDoubleClicked.connect(self._open_frame_in_develop)
        self._canvas.deleteRequested.connect(self._delete_selected_frame)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self._canvas)
        lay.addWidget(scroll, stretch=3)

        grp = QGroupBox("프레임 목록 (드래그로 새 박스 추가 · 우클릭 포함/제외 · Del 삭제)")
        g_lay = QVBoxLayout(grp)
        self._frame_list = QListWidget()
        self._frame_list.setMaximumHeight(140)
        self._frame_list.currentRowChanged.connect(self._canvas.select_frame)
        self._frame_list.itemChanged.connect(self._on_list_item_changed)
        g_lay.addWidget(self._frame_list)
        lay.addWidget(grp, stretch=1)
        return tab

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        grp_scan = QGroupBox("스캔 설정")
        f_scan = QFormLayout(grp_scan)
        self._combo_film = QComboBox()
        self._combo_film.addItem("컬러 네거티브 (C-41)", "color_negative")
        self._combo_film.addItem("흑백 네거티브 (B&W)", "bw_negative")
        self._combo_film.addItem("포지티브 슬라이드 (E-6)", "positive")
        self._combo_film.currentIndexChanged.connect(
            lambda: self._develop_panel.set_default_film_type(str(self._combo_film.currentData()))
        )
        f_scan.addRow("필름 종류:", self._combo_film)

        self._combo_dpi = QComboBox()
        for d in (300, 600, 1200, 2400, 3200, 4800, 6400):
            self._combo_dpi.addItem(f"{d} DPI" + (" (최대 광학)" if d == 6400 else ""), d)
        self._combo_dpi.setCurrentIndex(self._combo_dpi.findData(2400))
        f_scan.addRow("해상도:", self._combo_dpi)

        self._chk_ir = QCheckBox("IR 적외선 동시 스캔 (먼지·스크래치 복원)")
        self._chk_ir.setChecked(True)
        f_scan.addRow(self._chk_ir)
        lay.addWidget(grp_scan)

        grp_out = QGroupBox("저장 설정")
        f_out = QFormLayout(grp_out)
        self._combo_fmt = QComboBox()
        self._combo_fmt.addItem("16-bit TIFF (현상본)", "tif")
        self._combo_fmt.addItem("8-bit JPEG (현상본)", "jpg")
        self._combo_fmt.addItem("16-bit TIFF + JPEG", "both")
        self._combo_fmt.addItem("16-bit Linear Raw TIFF (무보정 선형)", "linear_tif")
        self._combo_fmt.addItem("16-bit Linear Raw + 현상 TIFF", "linear_both")
        f_out.addRow("출력 포맷:", self._combo_fmt)

        self._edit_prefix = QLineEdit("epson_scan")
        f_out.addRow("파일 접두어:", self._edit_prefix)

        self._spin_start = QSpinBox()
        self._spin_start.setRange(1, 999)
        self._spin_start.setValue(1)
        f_out.addRow("시작 번호:", self._spin_start)

        dir_row = QHBoxLayout()
        self._edit_dir = QLineEdit(self._output_dir)
        btn_dir = QPushButton("폴더")
        btn_dir.clicked.connect(self._choose_dir)
        dir_row.addWidget(self._edit_dir, stretch=1)
        dir_row.addWidget(btn_dir)
        f_out.addRow("저장 경로:", dir_row)
        lay.addWidget(grp_out)

        self._btn_scan_single = QPushButton("선택 프레임 스캔")
        self._btn_scan_single.clicked.connect(self._on_scan_single_clicked)
        lay.addWidget(self._btn_scan_single)

        self._btn_scan_batch = QPushButton("체크된 프레임 일괄 스캔")
        self._btn_scan_batch.setObjectName("primaryBtn")
        self._btn_scan_batch.clicked.connect(self._on_scan_batch_clicked)
        lay.addWidget(self._btn_scan_batch)

        self._btn_cancel = QPushButton("작업 중단")
        self._btn_cancel.setEnabled(False)
        self._btn_cancel.clicked.connect(self._on_cancel_clicked)
        lay.addWidget(self._btn_cancel)

        self._progress = QProgressBar()
        lay.addWidget(self._progress)
        self._lbl_prog = QLabel("대기 중")
        lay.addWidget(self._lbl_prog)

        self._log_box = QPlainTextEdit()
        self._log_box.setReadOnly(True)
        lay.addWidget(self._log_box, stretch=1)
        return panel

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        for w in (
            self._btn_overview,
            self._btn_focus_cal,
            self._btn_scan_single,
            self._btn_scan_batch,
            self._btn_connect,
            self._chk_sim,
            self._combo_scanner,
        ):
            w.setEnabled(not busy)
        self._btn_cancel.setEnabled(busy)

    def _start_worker(self, action: str, frames: Optional[list[FrameBox]] = None) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._set_busy(True)
        self._progress.setValue(0)
        cfg = {
            "overview_dpi": 300,
            "dpi": int(self._combo_dpi.currentData()),
            "include_ir": bool(self._chk_ir.isChecked()),
            "film_type": str(self._combo_film.currentData()),
        }
        self._worker = FlatbedScanWorker(
            self._active_scanner(),
            action,
            frames=frames,
            scan_cfg=cfg,
            usb_lock=self._usb_lock,
            parent=self,
        )
        self._worker.progressChanged.connect(self._on_progress)
        self._worker.diagnosticsReady.connect(self._on_diagnostics_ready)
        self._worker.overviewReady.connect(self._on_overview_ready)
        self._worker.frameScanned.connect(self._on_frame_scanned)
        self._worker.finishedTask.connect(self._on_worker_finished)
        self._worker.start()

    def _refresh_scanner_list(self, bind: bool = True) -> None:
        devices = discover_epson_scanners()
        self._combo_scanner.blockSignals(True)
        self._combo_scanner.clear()
        if devices:
            for d in devices:
                self._combo_scanner.addItem(d.display_label(), d)
        else:
            self._combo_scanner.addItem("연결된 Epson 스캐너 없음", None)
        self._combo_scanner.blockSignals(False)
        if bind:
            self._bind_selected_scanner()

    def _bind_selected_scanner(self) -> None:
        summary = self._combo_scanner.currentData()
        with self._usb_lock:
            try:
                self.real_scanner.close()
            except Exception:
                pass
            self.real_scanner = (
                EpsonScanner(create_epson_transport(summary))
                if isinstance(summary, EpsonDeviceSummary)
                else EpsonScanner()
            )

    def _on_scanner_selected(self) -> None:
        if not self._is_busy:
            self._bind_selected_scanner()

    def _on_sim_toggled(self, checked: bool) -> None:
        self._simulation_mode = bool(checked)
        self._lbl_status.setText("● 시뮬레이션" if checked else "● 미연결")
        self._lbl_status.setStyleSheet(f"color: {'#22c55e' if checked else '#94a3b8'}; border: none; font-weight: bold;")
        self._log("[모드] Epson V700 시뮬레이터 활성화" if checked else "[모드] 실기기 USB 모드")

    def _on_connect_clicked(self) -> None:
        if not self._simulation_mode:
            self._refresh_scanner_list(bind=True)
        self._start_worker("diagnostics")

    def _on_overview_clicked(self) -> None:
        self._start_worker("overview")

    def _on_scan_single_clicked(self) -> None:
        idx = self._canvas.selected_idx
        if not (0 <= idx < len(self._canvas.frames)):
            QMessageBox.information(self, "프레임 선택", "스캔할 프레임을 선택하세요.")
            return
        self._start_worker("scan_frames", frames=[self._canvas.frames[idx]])

    def _on_scan_batch_clicked(self) -> None:
        targets = [f for f in self._canvas.frames if f.enabled]
        if not targets:
            QMessageBox.information(self, "프레임 없음", "체크된 프레임이 없습니다.")
            return
        self._start_worker("scan_frames", frames=targets)

    def _on_cancel_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()

    def _on_progress(self, pct: int, msg: str) -> None:
        self._progress.setValue(pct)
        self._lbl_prog.setText(msg)

    def _on_diagnostics_ready(self, diag: EpsonDiagnostic) -> None:
        self._lbl_status.setText(f"● {diag.status_text}")
        self._lbl_status.setStyleSheet("color: #22c55e; border: none; font-weight: bold;")
        self._log(f"[진단] {diag.model_name} ({diag.device_path}) | 광학 {diag.optical_dpi} DPI | {diag.status_text}")

    def _on_overview_ready(self, res: ScanResult) -> None:
        u8 = (res.rgb >> 8).astype(np.uint8) if res.rgb.dtype == np.uint16 else res.rgb.astype(np.uint8)
        self._canvas.set_bed_image(u8, bed_width_mm=res.w_mm, bed_height_mm=res.h_mm)

    def _on_frame_scanned(self, frame_idx: int, res: ScanResult) -> None:
        self._scanned_frames[frame_idx] = res
        self._develop_panel.set_frame_result(frame_idx, res)
        self._refresh_frame_list()
        self._export_worker.enqueue(
            {
                "frame_index": frame_idx,
                "save_num": int(self._spin_start.value()) + frame_idx - 1,
                "result": res,
                "params": self._develop_panel.get_params(frame_idx),
                "out_dir": self._edit_dir.text().strip() or self._output_dir,
                "prefix": self._edit_prefix.text().strip() or "epson_scan",
                "fmt": str(self._combo_fmt.currentData() or "tif"),
            }
        )

    def _on_worker_finished(self, action: str, ok: bool, msg: str) -> None:
        self._set_busy(False)
        self._lbl_prog.setText(msg)
        self._log(msg)

    def _apply_preset(self, key: str) -> None:
        boxes = build_epson_holder_preset(key, self._canvas.bed_width_mm, self._canvas.bed_height_mm)
        self._canvas.set_frames(boxes, select_idx=0 if boxes else -1)

    def _delete_selected_frame(self) -> None:
        idx = self._canvas.selected_idx
        if 0 <= idx < len(self._canvas.frames):
            frames = list(self._canvas.frames)
            frames.pop(idx)
            self._canvas.set_frames(frames, select_idx=min(idx, len(frames) - 1))

    def _refresh_frame_list(self) -> None:
        self._frame_list.blockSignals(True)
        self._frame_list.clear()
        for box in self._canvas.frames:
            status = "스캔됨" if box.index in self._scanned_frames else "미스캔"
            it = QListWidgetItem(
                f"{box.label()} [{status}] ({box.x_mm:.1f}, {box.y_mm:.1f}) {box.w_mm:.1f}×{box.h_mm:.1f}mm"
            )
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if box.enabled else Qt.Unchecked)
            self._frame_list.addItem(it)
        self._frame_list.blockSignals(False)

    def _on_list_item_changed(self, item: QListWidgetItem) -> None:
        row = self._frame_list.row(item)
        if 0 <= row < len(self._canvas.frames):
            self._canvas.frames[row].enabled = item.checkState() == Qt.Checked
            self._canvas.update()

    def _open_frame_in_develop(self, idx: int) -> None:
        if 0 <= idx < len(self._canvas.frames):
            fidx = self._canvas.frames[idx].index
            if fidx in self._scanned_frames:
                self._develop_panel._refresh_combo(select_idx=fidx)
                self._tabs.setCurrentIndex(1)

    def _open_focus_calibration(self) -> None:
        idx = self._canvas.selected_idx
        if 0 <= idx < len(self._canvas.frames):
            b = self._canvas.frames[idx]
            cx, cy = b.x_mm + b.w_mm * 0.5, b.y_mm + b.h_mm * 0.5
        else:
            cx, cy = 36.0, 28.0
        dlg = FocusCalibrationDialog(
            scanner=self._active_scanner(),
            usb_lock=self._usb_lock,
            initial_center_mm=(cx, cy),
            film_type=str(self._combo_film.currentData()),
            parent=self,
        )
        dlg.exec_()

    def _choose_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "저장 폴더 선택", self._edit_dir.text())
        if chosen:
            self._edit_dir.setText(chosen)

    def _on_about_clicked(self) -> None:
        QMessageBox.information(
            self,
            f"정보 — {__app_name__}",
            f"{__app_name__} v{__version__}\n\n"
            "Epson Perfection V700 / V750 / V800 / V850 평판 필름 스캐너용 오픈소스 스캔·현상 프로그램입니다.\n"
            "라이선스: GPL-3.0-or-later\n\n"
            "※ 본 프로젝트는 독립 오픈소스 소프트웨어이며, 제조사명(Epson 등)은 하드웨어 호환성 식별 목적으로만 사용됩니다.",
        )

    def closeEvent(self, event) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        self._develop_panel.stop_worker()
        self._export_worker.stop()
        self._export_worker.wait(5000)
        super().closeEvent(event)
