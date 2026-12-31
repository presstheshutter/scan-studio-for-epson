# SPDX-License-Identifier: GPL-3.0-or-later
"""Main PyQt5 Neutral Grey studio window: Tab 1 3-col flatbed + Tab 2 Proposal C Zero-Scroll Pro Lab."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Optional

import numpy as np
from PyQt5.QtCore import QEvent, QSettings, QSignalBlocker, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication, QDialog, QFrame, QMainWindow, QMessageBox, QScrollArea,
    QSizePolicy, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from .. import __app_name__, __version__
from ..disk_queue import (
    DiskBackedScanQueue,
    check_queue_disk_space,
    cleanup_stale_queue_sessions,
    estimate_queue_batch_bytes,
)
from ..esci2 import mm_to_epson_px, resolve_option_unit_optics
from ..i18n import get_language, get_language_notifier, init_language, retranslate_value, set_language, tr
from ..models import EpsonDiagnostic, FrameBox, ScanResult
from ..processing import _is_positive_film
from ..scanner import EpsonScanner
from ..simulator import SimulatedEpsonScanner
from ..transport import discover_epson_scanners
from .develop_panel import DevelopPanel
from .flatbed_canvas import FlatbedCanvasWidget, build_epson_holder_preset
from .frame_list_widget import FrameListPanelWidget
from .holder_presets import (
    boxes_fit_in_bed,
    build_next_frame_box,
    deserialize_frame_boxes,
    read_settings_bool,
    serialize_frame_boxes,
)
from .noritsu_pad import FlatbedGradeBarWidget, is_text_input_widget, parse_noritsu_key_event
from .shortcuts_dialog import show_shortcuts_dialog
from .overview_grading import render_graded_overview
from .scan_controls_panel import (
    FlatbedActionBarWidget, ScanControlsPanel, ScannerToolbarWidget,
    bind_scanner_from_summary, build_export_job, build_overview_display_raw,
    build_stage_job, extract_holder_calibration, open_focus_calibration_dialog,
    populate_scanner_combo, render_base_overview_u8, show_about_dialog, teardown_window_workers,
)
from .session_settings import (
    DEFAULT_TAB1_SPLITTER_SIZES,
    TAB1_CENTER_MIN_WIDTH,
    TAB1_RIGHT_MIN_WIDTH,
    default_output_dir,
    load_flatbed_session_settings,
    load_source_view_rotation,
    load_tab1_splitter_sizes,
    resolve_safe_output_dir,
    save_flatbed_session_settings,
    save_tab1_splitter_sizes,
)
from ..view_transform import (
    apply_view_action,
    normalize_view_rotation_deg,
    renumber_frames_by_view,
)
from .theme import (
    BG_PANEL,
    BORDER_HAIRLINE,
    DARK_STYLESHEET,
    STATUS_OK,
    STATUS_WARN,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)
from .workers import ExportWorker, FlatbedScanWorker


class EpsonMainWindow(QMainWindow):
    """Standalone Scan Studio for Epson main window (Neutral Grey Flat Studio)."""

    def __init__(
        self,
        initial_simulation: bool = False,
        auto_connect: bool = True,
        settings: Optional[QSettings] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"{__app_name__} v{__version__} (V700 · V750 · V800 · V850)")
        self.resize(1440, 880)
        self.setStyleSheet(DARK_STYLESHEET)

        self.real_scanner = EpsonScanner()
        self.sim_scanner = SimulatedEpsonScanner()
        self._simulation_mode = initial_simulation
        self._auto_connect = auto_connect
        self._settings = settings if settings is not None else QSettings("ScanStudioForEpson", "ScanStudioForEpson")
        init_language(self._settings)
        self._conn_status_kind: str = "disconnected"
        self._last_diag_status_key: str = ""
        self._last_diag_status_text: str = ""
        self._last_status_entry: Optional[str] = None
        self._log_entries: list[str] = []
        self._last_optics: Optional[Any] = None
        self._last_optics_accent: str = TEXT_PRIMARY
        self._usb_lock = threading.Lock()
        self._frame_export_enqueued = threading.Event()
        self._disk_queue = DiskBackedScanQueue()
        try:
            cleanup_stale_queue_sessions(current_session_dir=self._disk_queue.session_dir)
        except Exception:
            pass
        self._active_batch_workflow_mode = "immediate"
        self._worker: Optional[FlatbedScanWorker] = None
        self._export_worker = ExportWorker(parent=self)
        self._export_worker.frameExported.connect(lambda idx, p: self._log(tr("mw.export_ok", idx=idx, path=p)))
        self._export_worker.exportFailed.connect(lambda idx, err: self._log(tr("mw.export_fail", idx=idx, err=err)))
        self._export_worker.frameStaged.connect(self._on_frame_staged)
        self._export_worker.stagingFailed.connect(self._on_staging_failed)
        self._export_worker.start()

        self._output_dir = default_output_dir()
        self._scanned_frames: dict[int, ScanResult] = {}
        self._last_overview: Optional[ScanResult] = None
        self._display_overview_raw: Optional[np.ndarray] = None
        self._base_overview_u8: Optional[np.ndarray] = None
        self._locked_calibration: Optional[dict[str, Any]] = None
        self._is_busy = False
        self._zen_mode = False
        self._active_option_unit: Optional[str] = None
        self._restoring_source_state = False
        self._close_pending = False
        self._force_close_ready = False
        self._startup_timer = QTimer(self, singleShot=True)
        self._startup_timer.timeout.connect(self._on_connect_clicked)
        self._settings_save_timer = QTimer(self, singleShot=True)
        self._settings_save_timer.setInterval(300)
        self._settings_save_timer.timeout.connect(self._flush_flatbed_settings)
        self._close_timer = QTimer(self, singleShot=True)
        self._close_timer.timeout.connect(self._on_close_timeout)
        self._app_filter_installed = False

        self._build_ui()
        self._restore_global_flatbed_settings()
        self._on_source_changed()
        self._refresh_scanner_list(bind=not initial_simulation)

        self._lang_notifier = get_language_notifier()
        self._lang_notifier.languageChanged.connect(self._on_external_language_changed)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._app_filter_installed = True

        if initial_simulation:
            self._chk_sim.setChecked(True)
        elif self._auto_connect:
            self._startup_timer.start(250)

    def _active_scanner(self):
        return self.sim_scanner if self._simulation_mode else self.real_scanner

    def _log(self, msg: str) -> None:
        self._log_entries.append(msg)
        if len(self._log_entries) > 1000:
            self._log_entries = self._log_entries[-1000:]
        text = str(msg)
        self._log_box.appendPlainText(text)
        self._develop_panel.append_log_mirror(text)

    def _set_status_msg(self, msg: str) -> None:
        self._last_status_entry = msg
        text = str(msg)
        self._controls.set_status_text(text)
        self._develop_panel.set_status_mirror(text)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._toolbar = ScannerToolbarWidget(__app_name__, parent=self)
        self._lbl_status = self._toolbar.lbl_status
        self._combo_scanner = self._toolbar.combo_scanner
        self._chk_sim = self._toolbar.chk_sim
        self._btn_connect = self._toolbar.btn_connect
        self._combo_scanner.currentIndexChanged.connect(lambda: None if self._is_busy else self._bind_selected_scanner())
        self._toolbar.btn_refresh.clicked.connect(lambda: self._refresh_scanner_list(bind=True))
        self._chk_sim.toggled.connect(self._on_sim_toggled)
        self._btn_connect.clicked.connect(self._on_connect_clicked)
        self._toolbar.btn_zen.toggled.connect(self._on_zen_toggled)
        self._toolbar.btn_about.clicked.connect(lambda: show_about_dialog(self, __app_name__, __version__))
        self._toolbar.btn_help.clicked.connect(lambda: show_shortcuts_dialog(self))
        self._toolbar.set_language_value(get_language())
        self._toolbar.lang_toggle.valueChanged.connect(self._on_language_toggled)
        outer.addWidget(self._toolbar)

        self._tabs = QTabWidget()
        self._tabs.tabBar().hide()
        self._tabs.setMinimumWidth(420)
        outer.addWidget(self._tabs, stretch=1)

        self._develop_panel = DevelopPanel()
        self._develop_panel.paramsChanged.connect(self._on_params_changed)
        self._develop_panel.exportFrameRequested.connect(self._enqueue_frame_export)
        self._develop_panel.exportAllRequested.connect(self._on_export_all_requested)
        self._develop_panel.colorLockToggled.connect(self._on_color_lock_toggled)
        self._develop_panel.clearQueueRequested.connect(self._on_clear_queue_requested)
        self._develop_panel.applyAllCompleted.connect(
            lambda src, cnt: self._log(tr("mw.apply_all_log", src=src, cnt=cnt))
        )

        self._tabs.addTab(self._build_flatbed_tab(), tr("toolbar.tab1_full"))
        self._tabs.addTab(self._develop_panel, tr("toolbar.tab2_full"))
        self._develop_panel.set_preview_landscape(self._canvas.is_landscape())
        self._develop_panel.set_preview_flip_horizontal(self._canvas.is_flip_horizontal())

        self._toolbar.tab_switcher.valueChanged.connect(self._on_toolbar_tab_changed)
        self._tabs.currentChanged.connect(self._on_tab_index_changed)

    def _on_language_toggled(self, lang: str) -> None:
        prev = get_language()
        new_lang = set_language(lang, settings=self._settings, notify=True)
        self._toolbar.set_language_value(new_lang)
        if new_lang == prev:
            return
        lang_label = tr("lang.name_ko" if new_lang == "ko" else "lang.name_en")
        self._log(tr("mw.lang_switched", lang=lang_label))

    def _on_external_language_changed(self, lang: str) -> None:
        self._toolbar.set_language_value(lang)
        self.retranslate_ui()

    def _update_conn_status_label(self) -> None:
        if self._conn_status_kind == "simulation":
            self._lbl_status.setText(tr("toolbar.status_simulation"))
            self._lbl_status.setStyleSheet(
                f"color: {STATUS_OK}; border: none; font-weight: bold; font-size: 11px;"
            )
        elif self._conn_status_kind == "connected":
            st = (
                tr(self._last_diag_status_key)
                if self._last_diag_status_key
                else retranslate_value(self._last_diag_status_text)
            )
            self._lbl_status.setText(tr("toolbar.status_connected", status=st))
            self._lbl_status.setStyleSheet(
                f"color: {STATUS_OK}; border: none; font-weight: bold; font-size: 11px;"
            )
        else:
            self._lbl_status.setText(tr("toolbar.status_disconnected"))
            self._lbl_status.setStyleSheet(
                f"color: {TEXT_SECONDARY}; border: none; font-weight: bold; font-size: 11px;"
            )

    def retranslate_ui(self) -> None:
        self._toolbar.retranslate_ui()
        self._update_conn_status_label()
        if self._combo_scanner.count() == 1 and self._combo_scanner.itemData(0) is None:
            self._combo_scanner.setItemText(0, tr("toolbar.no_scanner"))
        self._tabs.setTabText(0, tr("toolbar.tab1_full"))
        self._tabs.setTabText(1, tr("toolbar.tab2_full"))
        self._controls.retranslate_ui()
        self._action_bar.retranslate_ui()
        self._grade_bar.retranslate_ui()
        self._frame_panel.retranslate_ui()
        self._develop_panel.retranslate_ui()
        if self._last_optics is not None:
            self._canvas.set_optics_badge(
                tr("common.ir_badge_focus", lens=self._last_optics.active_lens, focus_mm=self._last_optics.focus_plane_mm),
                accent=self._last_optics_accent,
            )
        self._canvas.retranslate_ui()
        self._refresh_frame_list()
        self._sync_grade_bar()
        if self._last_status_entry is not None:
            rendered_st = str(retranslate_value(self._last_status_entry))
            self._controls.set_status_text(rendered_st)
            self._develop_panel.set_status_mirror(rendered_st)
        if self._log_entries:
            rendered_logs = [str(retranslate_value(e)) for e in self._log_entries]
            self._log_box.setPlainText("\n".join(rendered_logs))
            sb = self._log_box.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())
            self._develop_panel.set_log_mirror_lines(rendered_logs)

    def _on_toolbar_tab_changed(self, value: str) -> None:
        idx = int(value) if value in ("0", "1") else 0
        if self._tabs.currentIndex() != idx:
            self._tabs.setCurrentIndex(idx)

    def _on_tab_index_changed(self, idx: int) -> None:
        self._toolbar.tab_switcher.set_value(str(idx), emit=False)
        if idx != 1:
            self._develop_panel.set_hold_before(False)

    def _on_zen_toggled(self, checked: bool) -> None:
        self._zen_mode = bool(checked)
        self._controls.setVisible(not self._zen_mode)
        self._tab1_right_rail.setVisible(not self._zen_mode)
        self._develop_panel.set_zen_mode(self._zen_mode)

    def _toggle_zen_mode(self) -> None:
        self._toolbar.btn_zen.setChecked(not self._toolbar.btn_zen.isChecked())

    def _build_scan_controls(self) -> ScanControlsPanel:
        self._controls = ScanControlsPanel(self._output_dir, settings=self._settings, parent=self)
        c = self._controls
        self._combo_source, self._combo_film, self._combo_dpi = c.combo_source, c.combo_film, c.combo_dpi
        self._chk_ir, self._combo_fmt, self._edit_prefix = c.chk_ir, c.combo_fmt, c.edit_prefix
        self._spin_start, self._edit_dir = c.spin_start, c.edit_dir
        self._btn_scan_single, self._btn_scan_batch, self._btn_cancel = c.btn_scan_single, c.btn_scan_batch, c.btn_cancel
        self._progress, self._lbl_prog, self._log_box = c.progress, c.lbl_prog, c.log_box

        self._combo_source.currentIndexChanged.connect(self._on_source_changed)
        self._combo_film.currentIndexChanged.connect(self._on_film_type_changed)
        self._combo_dpi.currentIndexChanged.connect(lambda _: self._schedule_settings_save())
        self._chk_ir.toggled.connect(lambda _: self._schedule_settings_save())
        c.workflow_mode_bar.valueChanged.connect(lambda _: self._schedule_settings_save())
        self._btn_scan_single.clicked.connect(self._on_scan_single_clicked)
        self._btn_scan_batch.clicked.connect(self._on_scan_batch_clicked)
        self._btn_cancel.clicked.connect(self._on_cancel_clicked)
        return self._controls

    def _build_flatbed_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._splitter = QSplitter(Qt.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        lay.addWidget(self._splitter, stretch=1)

        # Left full-height rail: Scan / Export / Progress / Word-Wrap Log
        self._splitter.addWidget(self._build_scan_controls())

        # Center full-height flatbed TPU preview stage
        center = QWidget()
        center.setMinimumWidth(TAB1_CENTER_MIN_WIDTH)
        center_lay = QVBoxLayout(center)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(0)

        action_wrap = QFrame()
        action_wrap.setObjectName("flatbedActionWrap")
        action_wrap.setStyleSheet(
            f"QFrame#flatbedActionWrap {{ background-color: {BG_PANEL}; border-bottom: 1px solid {BORDER_HAIRLINE}; }}"
        )
        action_lay = QVBoxLayout(action_wrap)
        action_lay.setContentsMargins(6, 5, 6, 5)
        action_lay.setSpacing(0)

        self._action_bar = FlatbedActionBarWidget(self._apply_preset, parent=action_wrap)
        a = self._action_bar
        self._btn_overview, self._btn_focus_cal, self._btn_landscape, self._chk_overview_dev = (
            a.btn_overview, a.btn_focus_cal, a.btn_landscape, a.chk_overview_dev,
        )
        self._combo_overview_dpi = a.combo_overview_dpi
        self._btn_flip_h = a.btn_flip_h
        self._chk_auto_fit_after_overview = a.chk_auto_fit_after_overview
        self._btn_overview.clicked.connect(lambda: self._start_worker("overview"))
        self._combo_overview_dpi.currentIndexChanged.connect(lambda _: self._schedule_settings_save())
        self._btn_focus_cal.clicked.connect(self._open_focus_calibration)
        a.btn_auto_fit.clicked.connect(self._on_auto_fit_clicked)
        a.btn_rot_ccw.clicked.connect(lambda: self._apply_view_action("rot_ccw"))
        a.btn_rot_cw.clicked.connect(lambda: self._apply_view_action("rot_cw"))
        a.btn_flip_v.clicked.connect(lambda: self._apply_view_action("flip_v"))
        a.btn_custom_grid.clicked.connect(self._open_custom_grid_dialog)
        self._btn_landscape.toggled.connect(self._on_landscape_toggled)
        self._btn_flip_h.toggled.connect(self._on_flip_h_toggled)
        self._chk_auto_fit_after_overview.toggled.connect(self._on_auto_fit_after_overview_toggled)
        a.spin_auto_fit_inset.valueChanged.connect(lambda _: self._schedule_settings_save())
        self._chk_overview_dev.toggled.connect(self._on_overview_dev_toggled)
        a.btn_zoom_out.clicked.connect(lambda: self._canvas.zoom_by(1.0 / 1.2))
        a.btn_zoom_reset.clicked.connect(lambda: self._canvas.zoom_at(1.0))
        a.btn_zoom_in.clicked.connect(lambda: self._canvas.zoom_by(1.2))
        action_lay.addWidget(self._action_bar)
        center_lay.addWidget(action_wrap)

        self._canvas = FlatbedCanvasWidget()
        self._canvas.framesChanged.connect(self._on_canvas_frames_changed)
        self._canvas.frameSelected.connect(lambda _idx: self._sync_grade_bar())
        self._canvas.selectionChanged.connect(self._on_canvas_selection_changed)
        self._canvas.deleteRequested.connect(self._delete_selected_frame)
        self._canvas.renumberRequested.connect(self._renumber_frames_by_view)
        self._canvas.zoomChanged.connect(lambda z: self._action_bar.btn_zoom_reset.setText(f"{int(round(z * 100))}%"))

        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        scroll.setWidget(self._canvas)
        center_lay.addWidget(scroll, stretch=1)
        self._splitter.addWidget(center)

        # Right full-height rail: Gray+Underline Noritsu Pad + Tall Frame List
        self._tab1_right_rail = QFrame()
        self._tab1_right_rail.setObjectName("tab1RightRail")
        self._tab1_right_rail.setMinimumWidth(TAB1_RIGHT_MIN_WIDTH)
        self._tab1_right_rail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._tab1_right_rail.setStyleSheet(
            f"QFrame#tab1RightRail {{ background-color: {BG_PANEL}; }}"
        )
        right_lay = QVBoxLayout(self._tab1_right_rail)
        right_lay.setContentsMargins(6, 6, 6, 6)
        right_lay.setSpacing(6)

        self._grade_bar = FlatbedGradeBarWidget(parent=self._tab1_right_rail)
        self._grade_bar.adjusted.connect(lambda ax, dl: (f := self._selected_frame_index()) is not None and self._develop_panel.adjust_cmyd(f, ax, dl))
        self._grade_bar.resetRequested.connect(lambda: (f := self._selected_frame_index()) is not None and self._develop_panel.reset_cmyd(f))
        self._grade_bar.rotateDeltaRequested.connect(self._on_grade_bar_rotate_delta)
        self._grade_bar.lockToggled.connect(self._on_color_lock_toggled)
        right_lay.addWidget(self._grade_bar)

        self._frame_panel = FrameListPanelWidget(parent=self._tab1_right_rail)
        self._frame_list = self._frame_panel.frame_list
        self._btn_add_frame = self._frame_panel.btn_add_frame
        self._btn_remove_frame = self._frame_panel.btn_remove_frame
        self._frame_panel.addRequested.connect(self._add_frame)
        self._frame_panel.removeRequested.connect(self._delete_selected_frame)
        self._frame_panel.checkUnscannedRequested.connect(self._check_unscanned_frames)
        self._frame_panel.renumberRequested.connect(self._renumber_frames_by_view)
        self._frame_panel.selectionIndicesChanged.connect(self._on_list_selection_changed)
        self._frame_panel.itemCheckToggled.connect(self._on_list_item_check_toggled)
        right_lay.addWidget(self._frame_panel, stretch=1)
        self._splitter.addWidget(self._tab1_right_rail)

        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setStretchFactor(2, 0)
        self._splitter.setSizes(list(DEFAULT_TAB1_SPLITTER_SIZES))
        self._splitter.splitterMoved.connect(lambda *_: self._schedule_settings_save())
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

    def _workflow_mode(self) -> str:
        val = self._controls.workflow_mode_bar.current_value()
        return "develop_first" if val == "develop_first" else "immediate"

    def _prepare_scan_frames(self, frames: list[FrameBox]) -> bool:
        if not frames:
            return False
        if self._disk_queue.has_unsaved():
            unsaved = self._disk_queue.unsaved_count()
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle(tr("mw.unsaved_title"))
            box.setText(tr("mw.unsaved_body", unsaved=unsaved))
            btn_append = box.addButton(tr("mw.unsaved_append"), QMessageBox.AcceptRole)
            btn_clear = box.addButton(tr("mw.unsaved_clear"), QMessageBox.DestructiveRole)
            btn_cancel = box.addButton(tr("common.cancel"), QMessageBox.RejectRole)
            box.setDefaultButton(btn_append)
            box.exec_()
            clicked = box.clickedButton()
            if clicked == btn_cancel:
                return False
            if clicked == btn_clear:
                self._clear_all_queue_and_results()
        if self._workflow_mode() == "develop_first":
            dpi = int(self._combo_dpi.currentData() or 2400)
            include_ir = bool(self._chk_ir.isChecked()) and resolve_option_unit_optics(
                str(self._combo_source.currentData() or "tpu")
            ).supports_ir
            req_bytes = estimate_queue_batch_bytes(
                frames, dpi, include_ir=include_ir, film_type=str(self._combo_film.currentData() or "color_negative")
            )
            ok, free_b, req_b = check_queue_disk_space(self._disk_queue.session_dir, req_bytes)
            if not ok:
                ans = QMessageBox.warning(
                    self,
                    tr("mw.low_space_title"),
                    tr("mw.low_space_body", req_gb=req_b / (1024**3), free_gb=free_b / (1024**3)),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if ans != QMessageBox.Yes:
                    return False
        return True

    def _start_worker(self, action: str, frames: Optional[list[FrameBox]] = None) -> None:
        if self._close_pending or (self._worker and self._worker.isRunning()):
            return
        if action == "scan_frames":
            self._active_batch_workflow_mode = self._workflow_mode()
            if self._active_batch_workflow_mode == "immediate":
                self._controls.export_group.begin_batch(frame_indices=[f.index for f in (frames or [])])
        self._set_busy(True)
        self._progress.setValue(0)
        cfg = {
            "overview_dpi": int(self._combo_overview_dpi.currentData() or 150),
            "dpi": int(self._combo_dpi.currentData()),
            "include_ir": bool(self._chk_ir.isChecked()),
            "film_type": str(self._combo_film.currentData()),
            "option_unit": str(self._combo_source.currentData() or "tpu"),
        }
        if action == "scan_frames" and frames and cfg["include_ir"] and resolve_option_unit_optics(cfg["option_unit"]).supports_ir:
            for box in frames:
                w_px = mm_to_epson_px(box.w_mm, cfg["dpi"])
                h_px = mm_to_epson_px(box.h_mm, cfg["dpi"])
                if min(w_px, h_px) < 128:
                    self._log(tr("mw.ir_small_area", idx=box.index, w=w_px, h=h_px))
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
        self._conn_status_kind = "simulation" if checked else "disconnected"
        self._update_conn_status_label()
        self._log(tr("mw.mode_sim") if checked else tr("mw.mode_usb"))
        self._on_source_changed()

    def _restore_global_flatbed_settings(self) -> None:
        cfg = load_flatbed_session_settings(self._settings)
        self._restoring_source_state = True
        try:
            landscape = bool(cfg["landscape"])
            init_rot = 270 if landscape else 0
            self._canvas.set_view_rotation_deg(init_rot)
            self._develop_panel.set_preview_rotation_deg(init_rot)
            self._action_bar.set_orientation_state(init_rot, self._canvas.is_flip_horizontal())

            with QSignalBlocker(self._chk_auto_fit_after_overview):
                self._chk_auto_fit_after_overview.setChecked(bool(cfg["auto_fit_after_overview"]))

            with QSignalBlocker(self._chk_overview_dev):
                self._chk_overview_dev.setChecked(bool(cfg["overview_dev"]))

            with QSignalBlocker(self._action_bar.spin_auto_fit_inset):
                self._action_bar.spin_auto_fit_inset.setValue(float(cfg["auto_fit_inset"]))

            ov_dpi_idx = self._combo_overview_dpi.findData(int(cfg["overview_dpi"]))
            if ov_dpi_idx >= 0:
                with QSignalBlocker(self._combo_overview_dpi):
                    self._combo_overview_dpi.setCurrentIndex(ov_dpi_idx)

            opt_idx = self._combo_source.findData(cfg["option_unit"])
            if opt_idx >= 0:
                with QSignalBlocker(self._combo_source):
                    self._combo_source.setCurrentIndex(opt_idx)

            ft = str(cfg["film_type"])
            ft_idx = self._combo_film.findData(ft)
            if ft_idx >= 0:
                with QSignalBlocker(self._combo_film):
                    self._combo_film.setCurrentIndex(ft_idx)
                self._develop_panel.set_default_film_type(ft)

            dpi_idx = self._combo_dpi.findData(int(cfg["scan_dpi"]))
            if dpi_idx >= 0:
                with QSignalBlocker(self._combo_dpi):
                    self._combo_dpi.setCurrentIndex(dpi_idx)

            with QSignalBlocker(self._chk_ir):
                self._chk_ir.setChecked(bool(cfg["include_ir"]))

            self._controls.workflow_mode_bar.set_value(str(cfg.get("workflow_mode", "immediate")), emit=False)
            self._splitter.setSizes(load_tab1_splitter_sizes(self._settings))
            if self._controls.export_group.replaced_dir_notice is not None:
                old_dir, new_dir = self._controls.export_group.replaced_dir_notice
                self._controls.export_group.replaced_dir_notice = None
                self._log(tr("mw.dir_replaced", old=old_dir, new=new_dir))
        finally:
            self._restoring_source_state = False

    def _schedule_settings_save(self) -> None:
        if self._restoring_source_state:
            return
        self._settings_save_timer.start()

    def _flush_flatbed_settings(self, option_unit: Optional[str] = None) -> None:
        self._settings_save_timer.stop()
        if self._restoring_source_state:
            return
        opt = str(option_unit or self._active_option_unit or self._combo_source.currentData() or "tpu").strip().lower()
        self._save_source_state(opt)
        save_flatbed_session_settings(
            self._settings,
            {
                "option_unit": opt,
                "landscape": bool(self._canvas.is_landscape()),
                "auto_fit_after_overview": bool(self._chk_auto_fit_after_overview.isChecked()),
                "film_type": str(self._combo_film.currentData() or "color_negative"),
                "scan_dpi": int(self._combo_dpi.currentData() or 2400),
                "overview_dpi": int(self._combo_overview_dpi.currentData() or 150),
                "include_ir": bool(self._chk_ir.isChecked()),
                "auto_fit_inset": float(self._action_bar.spin_auto_fit_inset.value()),
                "overview_dev": bool(self._chk_overview_dev.isChecked()),
                "workflow_mode": self._workflow_mode(),
            },
        )
        if not self._zen_mode:
            save_tab1_splitter_sizes(self._settings, self._splitter.sizes())

    def _save_source_state(self, option_unit: Optional[str] = None) -> None:
        if self._restoring_source_state:
            return
        opt = str(option_unit or self._active_option_unit or self._combo_source.currentData() or "tpu").strip().lower()
        self._settings.setValue(f"flatbed/frames/{opt}", serialize_frame_boxes(self._canvas.frames))
        self._settings.setValue(f"flatbed/view_rot/{opt}", int(self._canvas.view_rotation_deg()))
        self._settings.setValue(f"flatbed/flip_h/{opt}", bool(self._canvas.is_flip_horizontal()))

    def _on_source_changed(self) -> None:
        prev_opt = self._active_option_unit
        opt = str(self._combo_source.currentData() or "tpu").strip().lower()
        if prev_opt is not None and prev_opt != opt:
            self._settings_save_timer.stop()
            self._save_source_state(prev_opt)

        optics = resolve_option_unit_optics(opt)
        w_mm, h_mm = self._active_scanner().area_bounds_mm(opt)
        if self._last_overview is not None and getattr(self._last_overview, "option_unit", "tpu") != opt:
            self._last_overview, self._display_overview_raw, self._base_overview_u8 = None, None, None
            self._canvas.set_bed_image(None, bed_width_mm=w_mm, bed_height_mm=h_mm)
            if self._locked_calibration is not None:
                self._locked_calibration = None
                self._develop_panel.set_locked_calibration(None)
                self._sync_grade_bar()
        self._canvas.set_bed_area(optics.active_lens, w_mm, h_mm, sub_rect_mm=(149.86, 246.38) if opt != "tpu" else None)
        self._last_optics = optics
        self._last_optics_accent = TEXT_PRIMARY if opt == "tpu" else STATUS_WARN
        self._canvas.set_optics_badge(
            tr("common.ir_badge_focus", lens=optics.active_lens, focus_mm=optics.focus_plane_mm),
            accent=self._last_optics_accent,
        )
        self._controls.apply_source_optics(optics)
        self._action_bar.apply_source_optics(optics)
        if optics.supports_ir and str(self._combo_film.currentData() or "") == "bw_negative":
            self._chk_ir.setChecked(False)

        if prev_opt != opt:
            self._restoring_source_state = True
            try:
                legacy_land = read_settings_bool(self._settings, "flatbed/landscape", True)
                view_rot = load_source_view_rotation(self._settings, opt, legacy_landscape=legacy_land)
                flip_h = read_settings_bool(self._settings, f"flatbed/flip_h/{opt}", False)
                self._set_view_orientation(view_rot, flip_h, save=False)

                saved = deserialize_frame_boxes(self._settings.value(f"flatbed/frames/{opt}", ""), w_mm, h_mm)
                if saved:
                    self._canvas.set_frames(saved, select_idx=0)
                elif not self._canvas.frames or not boxes_fit_in_bed(self._canvas.frames, w_mm, h_mm):
                    self._apply_preset("v700_35mm_12")
            finally:
                self._restoring_source_state = False
            self._active_option_unit = opt
            self._settings.setValue("flatbed/option_unit", opt)

    def _on_connect_clicked(self) -> None:
        if not self._simulation_mode:
            self._refresh_scanner_list(bind=True)
        self._start_worker("diagnostics")

    def _on_scan_single_clicked(self) -> None:
        selected = self._canvas.get_selected_indices()
        if selected:
            targets = [self._canvas.frames[i] for i in selected]
            if self._prepare_scan_frames(targets):
                self._start_worker("scan_frames", frames=targets)
        else:
            QMessageBox.information(self, tr("mw.select_frame_title"), tr("mw.select_frame_body"))

    def _on_scan_batch_clicked(self) -> None:
        targets = [f for f in self._canvas.frames if f.enabled]
        if targets:
            if self._prepare_scan_frames(targets):
                self._start_worker("scan_frames", frames=targets)
        else:
            QMessageBox.information(self, tr("mw.no_checked_title"), tr("mw.no_checked_body"))

    def _on_cancel_clicked(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()

    def _on_progress(self, pct: int, msg: str) -> None:
        self._progress.setValue(pct)
        entry = (
            self._worker.last_progress_entry
            if (self._worker is not None and self._worker.last_progress_entry == msg)
            else msg
        )
        self._set_status_msg(entry)

    def _on_diagnostics_ready(self, diag: EpsonDiagnostic) -> None:
        self._conn_status_kind = "connected"
        self._last_diag_status_key = str(getattr(diag, "status_key", "") or "")
        self._last_diag_status_text = diag.status_text
        status_entry = tr(self._last_diag_status_key) if self._last_diag_status_key else diag.status_text
        self._update_conn_status_label()
        self._log(
            tr(
                "mw.diag_log",
                model=diag.model_name,
                path=diag.device_path,
                dpi=diag.optical_dpi,
                lens=diag.active_lens,
                focus_mm=diag.focus_plane_mm,
                status=status_entry,
            )
        )

    def _on_film_type_changed(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        self._develop_panel.set_default_film_type(ft)
        if ft == "bw_negative" and self._chk_ir.isChecked():
            self._chk_ir.setChecked(False)
            self._log(tr("mw.ir_bw_auto_off"))
        if self._locked_calibration is not None:
            self._locked_calibration = None
            self._develop_panel.set_locked_calibration(None)
        self._sync_grade_bar()
        self._rebuild_base_overview()
        self._schedule_settings_save()

    def _on_overview_dev_toggled(self, _checked: bool) -> None:
        self._rebuild_base_overview()
        self._schedule_settings_save()

    def _set_view_orientation(self, rot_deg: int, flip_h: bool, *, save: bool = True) -> None:
        rot = normalize_view_rotation_deg(rot_deg)
        fh = bool(flip_h)
        self._canvas.set_view_orientation(rot, fh)
        self._develop_panel.set_preview_orientation(rot, fh)
        self._action_bar.set_orientation_state(rot, fh)
        if save:
            self._schedule_settings_save()

    def _apply_view_action(self, action: str) -> None:
        new_rot, new_fh = apply_view_action(
            self._canvas.view_rotation_deg(),
            self._canvas.is_flip_horizontal(),
            action,
        )
        self._set_view_orientation(new_rot, new_fh, save=True)

    def _renumber_frames_by_view(self) -> None:
        if self._is_busy or not self._canvas.frames:
            return
        renumbered, old_to_new = renumber_frames_by_view(
            self._canvas.frames,
            self._canvas.bed_width_mm,
            self._canvas.bed_height_mm,
            self._canvas.view_rotation_deg(),
            self._canvas.is_flip_horizontal(),
        )
        if (self._scanned_frames or self._disk_queue.all_refs()) and old_to_new:
            self._scanned_frames = {int(old_to_new.get(k, k)): v for k, v in self._scanned_frames.items()}
            self._disk_queue.remap_indices(old_to_new)
            self._develop_panel.remap_frame_indices(old_to_new)
        self._canvas.set_frames(renumbered, select_idx=0 if renumbered else -1)
        msg = tr("mw.renumber_done", count=len(renumbered))
        self._set_status_msg(msg)
        self._log(msg)

    def _on_landscape_toggled(self, checked: bool) -> None:
        self._set_view_orientation(270 if checked else 0, self._canvas.is_flip_horizontal(), save=True)

    def _on_flip_h_toggled(self, checked: bool) -> None:
        self._set_view_orientation(self._canvas.view_rotation_deg(), bool(checked), save=True)

    def _on_auto_fit_after_overview_toggled(self, _checked: bool) -> None:
        self._schedule_settings_save()

    def _rebuild_base_overview(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        self._display_overview_raw = build_overview_display_raw(self._last_overview, max_dim=2400)
        self._base_overview_u8 = render_base_overview_u8(
            self._last_overview,
            ft,
            self._chk_overview_dev.isChecked(),
            display_raw=self._display_overview_raw,
        )
        self._apply_overview_grading()

    def _apply_overview_grading(self) -> None:
        ft = str(self._combo_film.currentData() or "color_negative")
        res = self._last_overview
        raw_ov = (
            self._display_overview_raw
            if (res is not None and self._chk_overview_dev.isChecked())
            else None
        )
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
        self._rebuild_base_overview()
        if self._chk_auto_fit_after_overview.isChecked() and self._canvas.frames:
            self._auto_fit_frames(selected_only=False, allow_while_busy=True, force_all=True)
        if self._locked_calibration is not None:
            ft = str(self._combo_film.currentData() or "color_negative")
            cal, count = extract_holder_calibration(self._last_overview, self._scanned_frames, self._canvas.frames, ft)
            if cal is not None:
                self._locked_calibration = cal
                self._develop_panel.set_locked_calibration(cal)
                self._log(tr("mw.color_lock_ov_updated", count=count))
            else:
                self._locked_calibration = None
                self._develop_panel.set_locked_calibration(None)
                self._log(tr("mw.color_lock_ov_cleared"))
            self._sync_grade_bar()
            self._apply_overview_grading()

    def _enqueue_frame_export(self, frame_idx: int, *, save_num: Optional[int] = None) -> None:
        res = self._scanned_frames.get(frame_idx)
        qref = self._disk_queue.get(frame_idx) if res is None else None
        if res is None and qref is None:
            self._log(tr("mw.export_no_data", idx=frame_idx))
            return
        eg = self._controls.export_group
        if save_num is None and qref is not None:
            eff_num = int(eg.spin_start.value())
            eg.spin_start.setValue(min(99999, eff_num + 1))
        elif save_num is not None:
            eff_num = int(save_num)
        else:
            eff_num = eg.save_num_for(frame_idx)
        out_dir, replaced = resolve_safe_output_dir(
            self._edit_dir.text().strip() or self._output_dir,
            fallback_dir=self._output_dir,
        )
        if replaced:
            old_dir = self._edit_dir.text().strip()
            self._edit_dir.setText(out_dir)
            self._log(tr("mw.dir_replaced", old=old_dir, new=out_dir))
        self._export_worker.enqueue(build_export_job(
            frame_idx, eff_num, res, self._develop_panel.effective_params(frame_idx),
            out_dir,
            self._edit_prefix.text().strip() or "epson_scan",
            str(self._combo_fmt.currentData() or "tif"),
            jpeg_quality=int(eg.spin_jpg_quality.value()),
            prevent_overwrite=bool(eg.chk_prevent_overwrite.isChecked()),
            dump_raw_ir=bool(eg.chk_dump_raw_ir.isChecked()),
            queued_ref=qref,
            disk_queue=self._disk_queue if qref is not None else None,
        ))

    def _on_frame_scanned(self, frame_idx: int, res: ScanResult) -> None:
        try:
            if self._active_batch_workflow_mode == "develop_first":
                ft = str(self._combo_film.currentData() or "color_negative")
                self._export_worker.enqueue(
                    build_stage_job(
                        frame_idx,
                        res,
                        self._disk_queue,
                        film_type=ft,
                        view_rotation_deg=self._canvas.view_rotation_deg(),
                        view_flip_h=self._canvas.is_flip_horizontal(),
                        locked_calibration=self._locked_calibration,
                    )
                )
            else:
                self._scanned_frames[frame_idx] = res
                self._controls.export_group.record_scanned(frame_idx)
                self._develop_panel.set_frame_result(frame_idx, res)
                self._refresh_frame_list()
                self._enqueue_frame_export(frame_idx)
        finally:
            self._frame_export_enqueued.set()

    def _on_frame_staged(self, frame_idx: int, ref: Any) -> None:
        self._develop_panel.set_queued_frame(frame_idx, ref, self._disk_queue)
        self._refresh_frame_list()
        self._log(tr("mw.queue_staged", idx=frame_idx, w=ref.width_px, h=ref.height_px, dpi=ref.dpi))

    def _on_staging_failed(self, frame_idx: int, err: str) -> None:
        self._log(tr("mw.queue_stage_fail", idx=frame_idx, err=err))

    def _clear_all_queue_and_results(self) -> None:
        self._scanned_frames.clear()
        self._disk_queue.clear()
        self._develop_panel.clear()
        self._refresh_frame_list()

    def _on_clear_queue_requested(self) -> None:
        if self._is_busy:
            return
        if self._disk_queue.has_unsaved():
            unsaved = self._disk_queue.unsaved_count()
            ans = QMessageBox.question(
                self,
                tr("mw.clear_queue_title"),
                tr("mw.clear_queue_body", unsaved=unsaved),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self._clear_all_queue_and_results()
        self._log(tr("mw.clear_queue_done"))

    def _on_export_all_requested(self) -> None:
        all_ids = sorted(set(self._scanned_frames.keys()) | set(self._disk_queue.all_refs().keys()))
        if not all_ids:
            self._log(tr("mw.export_all_no_data"))
            return
        has_queued = bool(self._disk_queue.all_refs())
        if has_queued:
            eg = self._controls.export_group
            eg.begin_batch(frame_indices=all_ids)
            for fidx in all_ids:
                eg.record_scanned(fidx)
                self._enqueue_frame_export(fidx, save_num=eg.save_num_for(fidx))
            if (counter_msg := eg.finish_batch()):
                self._log(counter_msg)
        else:
            for fidx in all_ids:
                self._enqueue_frame_export(fidx)

    def _on_worker_finished(self, action: str, ok: bool, msg: str) -> None:
        if action == "scan_frames" and self._active_batch_workflow_mode == "immediate":
            if (counter_msg := self._controls.export_group.finish_batch()):
                self._log(counter_msg)
        if self._close_pending:
            self._finish_close_when_idle()
            return
        self._set_busy(False)
        entry = (
            self._worker.last_finished_entry
            if (self._worker is not None and self._worker.last_finished_entry == msg)
            else msg
        )
        self._set_status_msg(entry)
        self._log(entry)
        if (
            action == "scan_frames"
            and ok
            and self._active_batch_workflow_mode == "develop_first"
            and self._disk_queue.all_refs()
        ):
            self._log(tr("mw.queue_ready_tab2"))
            with QSignalBlocker(self._tabs):
                self._tabs.setCurrentIndex(1)
            self._toolbar.tab_switcher.set_value("1", emit=False)

    def _apply_preset(self, key: str) -> None:
        boxes = build_epson_holder_preset(key, self._canvas.bed_width_mm, self._canvas.bed_height_mm)
        self._canvas.set_frames(boxes, select_idx=0 if boxes else -1)

    def _open_custom_grid_dialog(self) -> None:
        if self._is_busy:
            return
        from .custom_grid_dialog import CustomGridDialog

        dlg = CustomGridDialog(
            bed_w_mm=self._canvas.bed_width_mm,
            bed_h_mm=self._canvas.bed_height_mm,
            view_rotation_deg=self._canvas.view_rotation_deg(),
            flip_horizontal=self._canvas.is_flip_horizontal(),
            option_unit=str(self._combo_source.currentData() or "tpu"),
            settings=self._settings,
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted and dlg.generated_plan and dlg.generated_plan.boxes:
            plan = dlg.generated_plan
            self._canvas.set_frames(plan.boxes, select_idx=0)
            note = ""
            if plan.overflowed:
                note = (
                    tr("mw.grid_note_auto")
                    if plan.overflow_mode == "auto_fit"
                    else tr("mw.grid_note_clip", dropped=plan.dropped_count)
                )
            msg = tr(
                "mw.grid_done",
                cols=plan.generated_cols,
                rows=plan.generated_rows,
                count=len(plan.boxes),
                fw=plan.effective_frame_w_mm,
                fh=plan.effective_frame_h_mm,
                note=note,
            )
            self._set_status_msg(msg)
            self._log(msg)

    def _on_auto_fit_clicked(self) -> None:
        shift_held = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        self._auto_fit_frames(selected_only=shift_held)

    def _auto_fit_frames(
        self,
        selected_only: bool = False,
        *,
        allow_while_busy: bool = False,
        force_all: bool = False,
    ) -> list[Any]:
        if self._is_busy and not allow_while_busy:
            return []
        if self._last_overview is None or self._last_overview.rgb is None or self._last_overview.rgb.size == 0:
            msg = tr("mw.autofit_need_preview")
            self._set_status_msg(msg)
            self._log(msg)
            return []
        if not self._canvas.frames:
            msg = tr("mw.autofit_no_frames")
            self._set_status_msg(msg)
            self._log(msg)
            return []

        sel = self._canvas.get_selected_indices()
        if not force_all and (selected_only or len(sel) > 1) and sel:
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
                self._log(tr("mw.color_lock_autofit_updated", count=count))
            self._sync_grade_bar()
            self._apply_overview_grading()

        summary = tr("mw.autofit_done", target=n_target, changed=n_changed, inset=inset_mm)
        self._set_status_msg(summary)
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
        self._schedule_settings_save()

    def _check_unscanned_frames(self) -> None:
        if self._is_busy or not self._canvas.frames:
            return
        known_ids = set(self._scanned_frames.keys()) | set(self._disk_queue.all_refs().keys())
        unscanned = 0
        for box in self._canvas.frames:
            box.enabled = box.index not in known_ids
            if box.enabled:
                unscanned += 1
        self._canvas.update()
        self._refresh_frame_list()
        self._schedule_settings_save()
        msg = tr("mw.check_unscanned_done", total=len(self._canvas.frames), unscanned=unscanned)
        self._set_status_msg(msg)
        self._log(msg)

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
            self._set_status_msg(tr("mw.color_lock_off_status"))
            self._log(tr("mw.color_lock_off_log"))
        else:
            ft = str(self._combo_film.currentData() or "color_negative")
            cal, count = extract_holder_calibration(self._last_overview, self._scanned_frames, self._canvas.frames, ft)
            if cal is None:
                self._locked_calibration = None
                self._develop_panel.set_color_lock_checked(False)
                self._set_status_msg(tr("mw.color_lock_need_scan_status"))
                self._log(tr("mw.color_lock_need_scan_log"))
            else:
                self._locked_calibration = cal
                self._develop_panel.set_locked_calibration(cal)
                self._set_status_msg(tr("mw.color_lock_on_status", count=count))
                self._log(tr("mw.color_lock_on_log", count=count))
        self._sync_grade_bar()
        self._apply_overview_grading()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype in (QEvent.WindowDeactivate, QEvent.ApplicationDeactivate):
            if obj is self or obj is QApplication.instance():
                self._develop_panel.set_hold_before(False)
            return False
        if etype not in (QEvent.KeyPress, QEvent.KeyRelease):
            return False
        if not isinstance(obj, QWidget) or obj.window() is not self:
            return False
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False
        handled = (
            self._handle_shortcut_key_press(event, target_widget=obj)
            if etype == QEvent.KeyPress
            else self._handle_shortcut_key_release(event, target_widget=obj)
        )
        if handled:
            event.accept()
            return True
        return False

    def _handle_shortcut_key_press(self, event, target_widget: Optional[QWidget] = None) -> bool:
        focus = QApplication.focusWidget()
        is_text = is_text_input_widget(focus) or is_text_input_widget(target_widget)
        key = event.key()
        mods = event.modifiers()

        if not is_text and key == Qt.Key_Tab and mods == Qt.NoModifier:
            if not event.isAutoRepeat():
                self._toggle_zen_mode()
            return True

        if self._tabs.currentIndex() == 1:
            if key == Qt.Key_Escape and self._develop_panel.cancel_straighten_if_active():
                return True
            if not is_text and key == Qt.Key_Space and mods == Qt.NoModifier:
                if not event.isAutoRepeat():
                    self._develop_panel.set_hold_before(True)
                return True
            if not is_text and key == Qt.Key_J and mods == Qt.NoModifier:
                if not event.isAutoRepeat():
                    self._develop_panel.toggle_clipping()
                return True

        if (
            self._tabs.currentIndex() == 0
            and not is_text
            and (
                key == Qt.Key_Delete
                or (
                    key == Qt.Key_Backspace
                    and (
                        focus in (self._canvas, self._frame_list)
                        or target_widget in (self._canvas, self._frame_list)
                    )
                )
            )
        ):
            if self._canvas.get_selected_indices():
                self._delete_selected_frame()
                return True

        if not is_text:
            parsed = parse_noritsu_key_event(event, check_focus=False)
            if parsed is not None:
                axis, delta = parsed
                target_fidx = (
                    self._develop_panel.current_frame_idx()
                    if self._tabs.currentIndex() == 1
                    else self._selected_frame_index()
                )
                if target_fidx is not None:
                    if axis == "reset":
                        self._develop_panel.reset_cmyd(target_fidx)
                    else:
                        self._develop_panel.adjust_cmyd(target_fidx, axis, delta)
                    return True
        return False

    def _handle_shortcut_key_release(self, event, target_widget: Optional[QWidget] = None) -> bool:
        if self._tabs.currentIndex() == 1 and event.key() == Qt.Key_Space:
            is_text = is_text_input_widget(QApplication.focusWidget()) or is_text_input_widget(target_widget)
            if not is_text:
                if not event.isAutoRepeat():
                    self._develop_panel.set_hold_before(False)
                return True
        return False

    def keyPressEvent(self, event) -> None:
        if self._handle_shortcut_key_press(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if self._handle_shortcut_key_release(event):
            event.accept()
            return
        super().keyReleaseEvent(event)

    def _refresh_frame_list(self) -> None:
        known_ids = set(self._scanned_frames.keys()) | set(self._disk_queue.all_refs().keys())
        self._frame_panel.refresh(
            self._canvas.frames,
            known_ids,
            self._develop_panel.all_params(),
            self._canvas.get_selected_indices(),
            self._canvas.selected_idx,
        )

    def _on_list_item_check_toggled(self, row: int, checked: bool) -> None:
        if 0 <= row < len(self._canvas.frames):
            self._canvas.frames[row].enabled = bool(checked)
            self._canvas.update()
            self._schedule_settings_save()

    def _open_frame_in_develop(self, idx: int) -> None:
        if 0 <= idx < len(self._canvas.frames):
            fidx = self._canvas.frames[idx].index
            if fidx in self._scanned_frames or self._disk_queue.get(fidx) is not None:
                self._develop_panel._refresh_combo(select_idx=fidx)
                with QSignalBlocker(self._tabs):
                    self._tabs.setCurrentIndex(1)
                self._toolbar.tab_switcher.set_value("1", emit=False)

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
                self._set_status_msg(tr("mw.safe_close_status"))
                try:
                    self._worker.finished.connect(self._finish_close_when_idle, Qt.UniqueConnection)
                except TypeError:
                    pass
                self._close_timer.start(6000)
                event.ignore()
                return
        self._close_timer.stop()
        try:
            self._lang_notifier.languageChanged.disconnect(self._on_external_language_changed)
        except Exception:
            pass
        if self._app_filter_installed:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._app_filter_installed = False
        self._flush_flatbed_settings()
        self._controls.export_group.save_settings()
        teardown_window_workers(self._worker, self._develop_panel, self._export_worker, self.real_scanner, self._usb_lock)
        try:
            self._disk_queue.cleanup_session()
        except Exception:
            pass
        super().closeEvent(event)
