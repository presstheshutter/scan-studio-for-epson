# SPDX-License-Identifier: GPL-3.0-or-later
"""Main PyQt5 studio window for Scan Studio for Epson (Perfection V700 / V750 / V800 / V850)."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Optional

import numpy as np
from PyQt5.QtCore import QSettings, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication, QFrame, QMainWindow, QMessageBox, QScrollArea,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from .. import __app_name__, __version__
from ..esci2 import resolve_option_unit_optics
from ..models import EpsonDiagnostic, FrameBox, ScanResult
from ..processing import _is_positive_film
from ..scanner import EpsonScanner
from ..simulator import SimulatedEpsonScanner
from ..transport import discover_epson_scanners
from .develop_panel import DevelopPanel
from .flatbed_canvas import FlatbedCanvasWidget, build_epson_holder_preset
from .frame_list_widget import FrameListPanelWidget
from .holder_presets import build_next_frame_box
from .noritsu_pad import FlatbedGradeBarWidget, _TEXT_INPUT_TYPES, parse_noritsu_key_event
from .overview_grading import render_graded_overview
from .scan_controls_panel import (
    FlatbedActionBarWidget, ScanControlsPanel, ScannerToolbarWidget,
    bind_scanner_from_summary, build_export_job, extract_holder_calibration,
    open_focus_calibration_dialog, populate_scanner_combo,
    render_base_overview_u8, show_about_dialog, teardown_window_workers,
)
from .theme import DARK_STYLESHEET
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
        self.resize(1340, 840)
        self.setStyleSheet(DARK_STYLESHEET)

        self.real_scanner = EpsonScanner()
        self.sim_scanner = SimulatedEpsonScanner()
        self._simulation_mode = initial_simulation
        self._auto_connect = auto_connect
        self._settings = settings if settings is not None else QSettings("ScanStudioForEpson", "ScanStudioForEpson")
        self._usb_lock = threading.Lock()
        self._frame_export_enqueued = threading.Event()
        self._worker: Optional[FlatbedScanWorker] = None
        self._export_worker = ExportWorker(parent=self)
        self._export_worker.frameExported.connect(lambda idx, p: self._log(f"[저장 완료] F{idx} → {p}"))
        self._export_worker.exportFailed.connect(lambda idx, err: self._log(f"[저장 실패] F{idx}: {err}"))
        self._export_worker.start()

        self._output_dir = str(Path.cwd() / "scans")
        self._scanned_frames: dict[int, ScanResult] = {}
        self._last_overview: Optional[ScanResult] = None
        self._base_overview_u8: Optional[np.ndarray] = None
        self._locked_calibration: Optional[dict[str, Any]] = None
        self._is_busy = False
        self._close_pending = False
        self._force_close_ready = False
        self._startup_timer = QTimer(self, singleShot=True)
        self._startup_timer.timeout.connect(self._on_connect_clicked)
        self._close_timer = QTimer(self, singleShot=True)
        self._close_timer.timeout.connect(self._on_close_timeout)

        self._build_ui()
        self._apply_preset("v700_35mm_12")
        self._on_source_changed()
        self._refresh_scanner_list(bind=not initial_simulation)

        if initial_simulation:
            self._chk_sim.setChecked(True)
        elif self._auto_connect:
            self._startup_timer.start(250)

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

        self._toolbar = ScannerToolbarWidget(__app_name__, parent=self)
        self._lbl_status = self._toolbar.lbl_status
        self._combo_scanner = self._toolbar.combo_scanner
        self._chk_sim = self._toolbar.chk_sim
        self._btn_connect = self._toolbar.btn_connect
        self._combo_scanner.currentIndexChanged.connect(lambda: None if self._is_busy else self._bind_selected_scanner())
        self._toolbar.btn_refresh.clicked.connect(lambda: self._refresh_scanner_list(bind=True))
        self._chk_sim.toggled.connect(self._on_sim_toggled)
        self._btn_connect.clicked.connect(self._on_connect_clicked)
        self._toolbar.btn_about.clicked.connect(lambda: show_about_dialog(self, __app_name__, __version__))
        outer.addWidget(self._toolbar)

        self._splitter = QSplitter(Qt.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        outer.addWidget(self._splitter, stretch=1)

        self._tabs = QTabWidget()
        self._tabs.setMinimumWidth(420)
        self._splitter.addWidget(self._tabs)
        self._splitter.addWidget(self._build_right_sidebar())
        self._splitter.setStretchFactor(0, 1)
        self._splitter.setStretchFactor(1, 0)
        self._splitter.setSizes([980, 340])

        self._develop_panel = DevelopPanel()
        self._develop_panel.paramsChanged.connect(self._on_params_changed)
        self._develop_panel.exportFrameRequested.connect(self._enqueue_frame_export)
        self._develop_panel.exportAllRequested.connect(self._on_export_all_requested)
        self._develop_panel.colorLockToggled.connect(self._on_color_lock_toggled)

        self._tabs.addTab(self._build_flatbed_tab(), "1. 평판 TPU 프리뷰 && 프레임 지정")
        self._tabs.addTab(self._develop_panel, "2. 프레임 현상 && IR 먼지 확인")
        self._develop_panel.set_preview_landscape(self._canvas.is_landscape())

    def _build_right_sidebar(self) -> QWidget:
        self._controls = ScanControlsPanel(self._output_dir, settings=self._settings, parent=self)
        c = self._controls
        self._combo_source, self._combo_film, self._combo_dpi = c.combo_source, c.combo_film, c.combo_dpi
        self._chk_ir, self._combo_fmt, self._edit_prefix = c.chk_ir, c.combo_fmt, c.edit_prefix
        self._spin_start, self._edit_dir = c.spin_start, c.edit_dir
        self._btn_scan_single, self._btn_scan_batch, self._btn_cancel = c.btn_scan_single, c.btn_scan_batch, c.btn_cancel
        self._progress, self._lbl_prog, self._log_box = c.progress, c.lbl_prog, c.log_box

        self._combo_source.currentIndexChanged.connect(self._on_source_changed)
        self._combo_film.currentIndexChanged.connect(self._on_film_type_changed)
        self._btn_scan_single.clicked.connect(self._on_scan_single_clicked)
        self._btn_scan_batch.clicked.connect(self._on_scan_batch_clicked)
        self._btn_cancel.clicked.connect(self._on_cancel_clicked)
        return self._controls

    def _build_flatbed_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self._action_bar = FlatbedActionBarWidget(self._apply_preset, parent=tab)
        a = self._action_bar
        self._btn_overview, self._btn_focus_cal, self._btn_landscape, self._chk_overview_dev = a.btn_overview, a.btn_focus_cal, a.btn_landscape, a.chk_overview_dev
        self._btn_overview.clicked.connect(lambda: self._start_worker("overview"))
        self._btn_focus_cal.clicked.connect(self._open_focus_calibration)
        a.btn_auto_fit.clicked.connect(self._on_auto_fit_clicked)
        self._btn_landscape.toggled.connect(self._on_landscape_toggled)
        self._chk_overview_dev.toggled.connect(lambda _: self._rebuild_base_overview())
        a.btn_zoom_out.clicked.connect(lambda: self._canvas.set_zoom(self._canvas.zoom_level() / 1.2))
        a.btn_zoom_reset.clicked.connect(lambda: self._canvas.set_zoom(1.0))
        a.btn_zoom_in.clicked.connect(lambda: self._canvas.set_zoom(self._canvas.zoom_level() * 1.2))
        lay.addWidget(self._action_bar)

        self._canvas = FlatbedCanvasWidget()
        self._canvas.framesChanged.connect(self._on_canvas_frames_changed)
        self._canvas.frameSelected.connect(lambda _idx: self._sync_grade_bar())
        self._canvas.selectionChanged.connect(self._on_canvas_selection_changed)
        self._canvas.frameDoubleClicked.connect(self._open_frame_in_develop)
        self._canvas.deleteRequested.connect(self._delete_selected_frame)
        self._canvas.zoomChanged.connect(lambda z: self._action_bar.btn_zoom_reset.setText(f"{int(round(z * 100))}%"))

        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        scroll.setWidget(self._canvas)
        lay.addWidget(scroll, stretch=3)

        self._grade_bar = FlatbedGradeBarWidget(parent=tab)
        self._grade_bar.adjusted.connect(lambda ax, dl: (f := self._selected_frame_index()) is not None and self._develop_panel.adjust_cmyd(f, ax, dl))
        self._grade_bar.resetRequested.connect(lambda: (f := self._selected_frame_index()) is not None and self._develop_panel.reset_cmyd(f))
        self._grade_bar.rotateDeltaRequested.connect(self._on_grade_bar_rotate_delta)
        self._grade_bar.lockToggled.connect(self._on_color_lock_toggled)
        lay.addWidget(self._grade_bar)

        self._frame_panel = FrameListPanelWidget(parent=tab)
        self._frame_list = self._frame_panel.frame_list
        self._btn_add_frame = self._frame_panel.btn_add_frame
        self._btn_remove_frame = self._frame_panel.btn_remove_frame
        self._frame_panel.addRequested.connect(self._add_frame)
        self._frame_panel.removeRequested.connect(self._delete_selected_frame)
        self._frame_panel.selectionIndicesChanged.connect(self._on_list_selection_changed)
        self._frame_panel.itemCheckToggled.connect(self._on_list_item_check_toggled)
        lay.addWidget(self._frame_panel, stretch=1)
        return tab

    def _selected_frame_index(self) -> Optional[int]:
        idx = self._canvas.selected_idx
        return self._canvas.frames[idx].index if 0 <= idx < len(self._canvas.frames) else None

    def _selected_frame_indices(self) -> list[int]:
        return [self._canvas.frames[i].index for i in self._canvas.get_selected_indices()]

    def _on_grade_bar_rotate_delta(self, delta_deg: int) -> None:
        for fidx in self._selected_frame_indices():
            self._develop_panel.rotate_frame(fidx, delta_deg)

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        self._action_bar.set_busy(busy)
        self._toolbar.set_busy(busy)
        self._controls.set_busy(busy)
        self._frame_panel.set_busy(busy)

    def _start_worker(self, action: str, frames: Optional[list[FrameBox]] = None) -> None:
        if self._close_pending or (self._worker and self._worker.isRunning()):
            return
        if action == "scan_frames":
            self._controls.export_group.begin_batch()
        self._set_busy(True)
        self._progress.setValue(0)
        cfg = {
            "overview_dpi": 150,
            "dpi": int(self._combo_dpi.currentData()),
            "include_ir": bool(self._chk_ir.isChecked()),
            "film_type": str(self._combo_film.currentData()),
            "option_unit": str(self._combo_source.currentData() or "tpu"),
        }
        self._worker = FlatbedScanWorker(
            self._active_scanner(),
            action,
            frames=frames,
            scan_cfg=cfg,
            usb_lock=self._usb_lock,
            export_worker=self._export_worker,
            export_sync_event=self._frame_export_enqueued,
            parent=self,
        )
        self._worker.progressChanged.connect(self._on_progress)
        self._worker.diagnosticsReady.connect(self._on_diagnostics_ready)
        self._worker.overviewReady.connect(self._on_overview_ready)
        self._worker.frameScanned.connect(self._on_frame_scanned)
        self._worker.finishedTask.connect(self._on_worker_finished)
        self._worker.start()

    def _refresh_scanner_list(self, bind: bool = True) -> None:
        populate_scanner_combo(self._combo_scanner, discover_epson_scanners())
        if bind:
            self._bind_selected_scanner()

    def _bind_selected_scanner(self) -> None:
        self.real_scanner = bind_scanner_from_summary(self._combo_scanner.currentData(), self.real_scanner, self._usb_lock)

    def _on_sim_toggled(self, checked: bool) -> None:
        self._simulation_mode = bool(checked)
        self._lbl_status.setText("● 시뮬레이션" if checked else "● 미연결")
        self._lbl_status.setStyleSheet(f"color: {'#22c55e' if checked else '#94a3b8'}; border: none; font-weight: bold;")
        self._log("[모드] Epson V700 시뮬레이터 활성화" if checked else "[모드] 실기기 USB 모드")
        self._on_source_changed()

    def _on_source_changed(self) -> None:
        opt = str(self._combo_source.currentData() or "tpu")
        optics = resolve_option_unit_optics(opt)
        w_mm, h_mm = self._active_scanner().area_bounds_mm(opt)
        if self._last_overview is not None and getattr(self._last_overview, "option_unit", "tpu") != opt:
            self._last_overview, self._base_overview_u8 = None, None
            self._canvas.set_bed_image(None, bed_width_mm=w_mm, bed_height_mm=h_mm)
            if self._locked_calibration is not None:
                self._locked_calibration = None
                self._develop_panel.set_locked_calibration(None)
                self._sync_grade_bar()
        self._canvas.set_bed_area(optics.active_lens, w_mm, h_mm, sub_rect_mm=(149.86, 246.38) if opt != "tpu" else None)
        self._canvas.set_optics_badge(
            f"{optics.active_lens} · 초점 {optics.focus_plane_mm:.1f}mm",
            accent="#38bdf8" if opt == "tpu" else "#f59e0b",
        )
        self._controls.apply_source_optics(optics)
        self._action_bar.apply_source_optics(optics)
        if optics.supports_ir and str(self._combo_film.currentData() or "") == "bw_negative":
            self._chk_ir.setChecked(False)

    def _on_connect_clicked(self) -> None:
        if not self._simulation_mode:
            self._refresh_scanner_list(bind=True)
        self._start_worker("diagnostics")

    def _on_scan_single_clicked(self) -> None:
        selected = self._canvas.get_selected_indices()
        if selected:
            self._start_worker("scan_frames", frames=[self._canvas.frames[i] for i in selected])
        else:
            QMessageBox.information(self, "프레임 선택", "스캔할 프레임을 선택하세요.")

    def _on_scan_batch_clicked(self) -> None:
        targets = [f for f in self._canvas.frames if f.enabled]
        if targets:
            self._start_worker("scan_frames", frames=targets)
        else:
            QMessageBox.information(self, "프레임 없음", "체크된 프레임이 없습니다.")

    def _on_cancel_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()

    def _on_progress(self, pct: int, msg: str) -> None:
        self._progress.setValue(pct)
        self._lbl_prog.setText(msg)

    def _on_diagnostics_ready(self, diag: EpsonDiagnostic) -> None:
        self._lbl_status.setText(f"● {diag.status_text}")
        self._lbl_status.setStyleSheet("color: #22c55e; border: none; font-weight: bold;")
        self._log(
            f"[진단] {diag.model_name} ({diag.device_path}) | 광학 {diag.optical_dpi} DPI | "
            f"{diag.active_lens} (초점 {diag.focus_plane_mm:.1f}mm) | {diag.status_text}"
        )

    def _on_film_type_changed(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        self._develop_panel.set_default_film_type(ft)
        if ft == "bw_negative" and self._chk_ir.isChecked():
            self._chk_ir.setChecked(False)
            self._log(
                "[IR 안내] 전통 은염 흑백 필름은 적외선을 차단하므로 IR을 자동 해제했습니다. "
                "(Ilford XP2 등 C-41 흑백은 수동 체크 가능)"
            )
        if self._locked_calibration is not None:
            self._locked_calibration = None
            self._develop_panel.set_locked_calibration(None)
        self._sync_grade_bar()
        self._rebuild_base_overview()

    def _on_landscape_toggled(self, checked: bool) -> None:
        self._canvas.set_landscape(checked)
        self._btn_landscape.setText("가로 보기" if checked else "세로 보기")
        self._develop_panel.set_preview_landscape(checked)

    def _rebuild_base_overview(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        self._base_overview_u8 = render_base_overview_u8(self._last_overview, ft, self._chk_overview_dev.isChecked())
        self._apply_overview_grading()

    def _apply_overview_grading(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        res = self._last_overview
        raw_ov = res.rgb if (res is not None and self._chk_overview_dev.isChecked()) else None
        w_mm = res.w_mm if res is not None else self._canvas.bed_width_mm
        h_mm = res.h_mm if res is not None else self._canvas.bed_height_mm
        graded, annotations = render_graded_overview(
            self._base_overview_u8, raw_ov, self._canvas.frames,
            self._develop_panel.all_params(), w_mm, h_mm, film_type=ft, locked_cal=self._locked_calibration,
        )
        if res is not None and graded.size > 0:
            self._canvas.set_bed_image(graded, bed_width_mm=res.w_mm, bed_height_mm=res.h_mm)
        self._canvas.set_frame_annotations(annotations)

    def _on_overview_ready(self, res: ScanResult) -> None:
        self._last_overview = res
        if self._locked_calibration is not None:
            ft = str(self._combo_film.currentData() or "color_negative")
            cal, count = extract_holder_calibration(self._last_overview, self._scanned_frames, self._canvas.frames, ft)
            if cal is not None:
                self._locked_calibration = cal
                self._develop_panel.set_locked_calibration(cal)
                self._log(f"[컬러 잠금] 새 프리뷰 기준 갱신됨 ({count}컷 기준)")
            else:
                self._locked_calibration = None
                self._develop_panel.set_locked_calibration(None)
                self._log("[컬러 잠금] 새 프리뷰에서 유효 필름을 찾지 못해 잠금을 해제했습니다.")
            self._sync_grade_bar()
        self._rebuild_base_overview()

    def _enqueue_frame_export(self, frame_idx: int) -> None:
        res = self._scanned_frames.get(frame_idx)
        if res is None:
            self._log(f"[저장 안내] F{frame_idx} 스캔 데이터가 없습니다.")
            return
        eg = self._controls.export_group
        self._export_worker.enqueue(build_export_job(
            frame_idx, eg.save_num_for(frame_idx), res, self._develop_panel.effective_params(frame_idx),
            self._edit_dir.text().strip() or self._output_dir,
            self._edit_prefix.text().strip() or "epson_scan",
            str(self._combo_fmt.currentData() or "tif"),
            jpeg_quality=int(eg.spin_jpg_quality.value()),
            prevent_overwrite=bool(eg.chk_prevent_overwrite.isChecked()),
            dump_raw_ir=bool(eg.chk_dump_raw_ir.isChecked()),
        ))

    def _on_frame_scanned(self, frame_idx: int, res: ScanResult) -> None:
        try:
            self._scanned_frames[frame_idx] = res
            self._controls.export_group.record_scanned(frame_idx)
            self._develop_panel.set_frame_result(frame_idx, res)
            self._refresh_frame_list()
            self._enqueue_frame_export(frame_idx)
        finally:
            self._frame_export_enqueued.set()

    def _on_export_all_requested(self) -> None:
        if not self._scanned_frames:
            self._log("[저장 안내] 저장할 스캔 프레임이 없습니다.")
            return
        for fidx in sorted(self._scanned_frames.keys()):
            self._enqueue_frame_export(fidx)

    def _on_worker_finished(self, action: str, _ok: bool, msg: str) -> None:
        if action == "scan_frames":
            if (counter_msg := self._controls.export_group.finish_batch()):
                self._log(counter_msg)
        if self._close_pending:
            self._finish_close_when_idle()
            return
        self._set_busy(False)
        self._lbl_prog.setText(msg)
        self._log(msg)

    def _apply_preset(self, key: str) -> None:
        boxes = build_epson_holder_preset(key, self._canvas.bed_width_mm, self._canvas.bed_height_mm)
        self._canvas.set_frames(boxes, select_idx=0 if boxes else -1)

    def _on_auto_fit_clicked(self) -> None:
        shift_held = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        self._auto_fit_frames(selected_only=shift_held)

    def _auto_fit_frames(self, selected_only: bool = False) -> list[Any]:
        if self._is_busy:
            return []
        if self._last_overview is None or self._last_overview.rgb is None or self._last_overview.rgb.size == 0:
            msg = "[자동 맞춤] 먼저 평판 전체 프리뷰 스캔을 실행하세요."
            self._lbl_prog.setText(msg)
            self._log(msg)
            return []
        if not self._canvas.frames:
            msg = "[자동 맞춤] 보정할 프레임이 없습니다."
            self._lbl_prog.setText(msg)
            self._log(msg)
            return []

        sel = self._canvas.get_selected_indices()
        if (selected_only or len(sel) > 1) and sel:
            target_indices: Optional[list[int]] = sel
            n_target = len(sel)
        else:
            target_indices = None
            n_target = len(self._canvas.frames)

        inset_mm = float(self._action_bar.spin_auto_fit_inset.value())
        ft = str(self._combo_film.currentData() or "color_negative")
        opt = str(getattr(self._last_overview, "option_unit", None) or self._combo_source.currentData() or "tpu")
        results = self._canvas.auto_fit_frames(
            self._last_overview.rgb,
            target_indices=target_indices,
            film_type=ft,
            inset_mm=inset_mm,
            option_unit=opt,
        )
        n_changed = sum(1 for r in results if r.changed)
        if n_changed > 0 and self._locked_calibration is not None:
            cal, count = extract_holder_calibration(self._last_overview, self._scanned_frames, self._canvas.frames, ft)
            if cal is not None:
                self._locked_calibration = cal
                self._develop_panel.set_locked_calibration(cal)
                self._log(f"[컬러 잠금] 자동 맞춤 후 기준 갱신됨 ({count}컷 기준)")
            self._sync_grade_bar()
            self._apply_overview_grading()

        summary = f"[자동 맞춤] {n_target}개 대상 중 {n_changed}개 프레임 경계 보정 (안쪽 여백 {inset_mm:.1f}mm)"
        self._lbl_prog.setText(summary)
        self._log(summary)
        return results

    def _add_frame(self) -> None:
        if self._is_busy:
            return
        frames = list(self._canvas.frames)
        new_box = build_next_frame_box(
            frames, self._canvas.selected_idx, self._canvas.bed_width_mm, self._canvas.bed_height_mm
        )
        frames.append(new_box)
        self._canvas.set_frames(frames, select_idx=len(frames) - 1)

    def _delete_selected_frame(self) -> None:
        if self._is_busy:
            return
        selected = self._canvas.get_selected_indices()
        if not selected:
            return
        frames = list(self._canvas.frames)
        for idx in reversed(selected):
            frames.pop(idx)
        next_sel = min(selected[0], len(frames) - 1) if frames else -1
        self._canvas.set_frames(frames, select_idx=next_sel)

    def _on_canvas_selection_changed(self, indices: list[int]) -> None:
        self._frame_panel.sync_selection(indices, self._canvas.selected_idx)
        self._sync_grade_bar()

    def _on_list_selection_changed(self, rows: list[int], primary_row: int) -> None:
        self._canvas.set_selected_indices(rows, primary_idx=primary_row)

    def _on_canvas_frames_changed(self) -> None:
        self._refresh_frame_list()
        self._sync_grade_bar()
        self._apply_overview_grading()

    def _on_params_changed(self, _fidx: int) -> None:
        self._sync_grade_bar()
        self._apply_overview_grading()
        self._refresh_frame_list()

    def _sync_grade_bar(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        fidx = self._selected_frame_index()
        sel_indices = self._canvas.get_selected_indices()
        params = self._develop_panel.get_params(fidx) if fidx is not None else None
        lbl = f"F{fidx} (+{len(sel_indices) - 1})" if (fidx is not None and len(sel_indices) > 1) else (f"F{fidx}" if fidx is not None else None)
        self._grade_bar.set_frame_state(
            lbl,
            params,
            locked=self._locked_calibration is not None,
            is_slide=_is_positive_film(ft),
        )

    def _on_color_lock_toggled(self, checked: bool) -> None:
        if not checked:
            self._locked_calibration = None
            self._develop_panel.set_locked_calibration(None)
            self._lbl_prog.setText("홀더 컬러·노출 잠금 OFF (개별 컷 자동 보정)")
            self._log("[컬러 잠금] 해제됨")
        else:
            ft = str(self._combo_film.currentData() or "color_negative")
            cal, count = extract_holder_calibration(self._last_overview, self._scanned_frames, self._canvas.frames, ft)
            if cal is None:
                self._locked_calibration = None
                self._develop_panel.set_color_lock_checked(False)
                self._lbl_prog.setText("컬러 잠금 안내: 먼저 평판 프리뷰 또는 프레임 스캔을 실행하세요.")
                self._log("[컬러 잠금] 먼저 평판 프리뷰 또는 프레임 스캔을 수행하세요.")
            else:
                self._locked_calibration = cal
                self._develop_panel.set_locked_calibration(cal)
                self._lbl_prog.setText(f"홀더 컬러·노출 잠금 ON ({count}컷 기준)")
                self._log(f"[컬러 잠금] {count}개 프레임 기준 컬러·노출 잠금 적용")
        self._sync_grade_bar()
        self._apply_overview_grading()

    def keyPressEvent(self, event) -> None:
        focus = QApplication.focusWidget()
        if (
            self._tabs.currentIndex() == 0
            and not isinstance(focus, _TEXT_INPUT_TYPES)
            and (
                event.key() == Qt.Key_Delete
                or (event.key() == Qt.Key_Backspace and focus in (self._canvas, self._frame_list))
            )
        ):
            if self._canvas.get_selected_indices():
                self._delete_selected_frame()
                event.accept()
                return
        parsed = parse_noritsu_key_event(event)
        if parsed is not None:
            axis, delta = parsed
            target_fidx = self._develop_panel.current_frame_idx() if self._tabs.currentIndex() == 1 else self._selected_frame_index()
            if target_fidx is not None:
                self._develop_panel.reset_cmyd(target_fidx) if axis == "reset" else self._develop_panel.adjust_cmyd(target_fidx, axis, delta)
                event.accept()
                return
        super().keyPressEvent(event)

    def _refresh_frame_list(self) -> None:
        self._frame_panel.refresh(
            self._canvas.frames,
            set(self._scanned_frames.keys()),
            self._develop_panel.all_params(),
            self._canvas.get_selected_indices(),
            self._canvas.selected_idx,
        )

    def _on_list_item_check_toggled(self, row: int, checked: bool) -> None:
        if 0 <= row < len(self._canvas.frames):
            self._canvas.frames[row].enabled = bool(checked)
            self._canvas.update()

    def _open_frame_in_develop(self, idx: int) -> None:
        if 0 <= idx < len(self._canvas.frames):
            fidx = self._canvas.frames[idx].index
            if fidx in self._scanned_frames:
                self._develop_panel._refresh_combo(select_idx=fidx)
                self._tabs.setCurrentIndex(1)

    def _open_focus_calibration(self) -> None:
        open_focus_calibration_dialog(
            self._active_scanner(), self._usb_lock, self._canvas.frames,
            self._canvas.selected_idx, str(self._combo_film.currentData()),
            parent=self, settings=self._settings,
            option_unit=str(self._combo_source.currentData() or "tpu"),
        )

    def _finish_close_when_idle(self) -> None:
        if self._close_pending and not (self._worker is not None and self._worker.isRunning()):
            self._close_timer.stop()
            self._close_pending, self._force_close_ready = False, True
            QTimer.singleShot(0, self.close)

    def _on_close_timeout(self) -> None:
        if self._close_pending:
            self._close_pending, self._force_close_ready = False, True
            QTimer.singleShot(0, self.close)

    def closeEvent(self, event) -> None:
        self._startup_timer.stop()
        if self._close_pending:
            event.ignore()
            return
        if not self._force_close_ready and self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            if not self._worker.wait(250):
                self._close_pending = True
                self._set_busy(True)
                self._lbl_prog.setText("안전 종료 중: 진행 중인 USB 작업을 중단하고 있습니다...")
                try:
                    self._worker.finished.connect(self._finish_close_when_idle, Qt.UniqueConnection)
                except TypeError:
                    pass
                self._close_timer.start(6000)
                event.ignore()
                return
        self._close_timer.stop()
        self._controls.export_group.save_settings()
        teardown_window_workers(self._worker, self._develop_panel, self._export_worker, self.real_scanner, self._usb_lock)
        super().closeEvent(event)
