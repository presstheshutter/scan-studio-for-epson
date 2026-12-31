# SPDX-License-Identifier: GPL-3.0-or-later
"""Modular toolbar, right scan/export sidebar, and holder-calibration helpers for EpsonMainWindow."""
from __future__ import annotations

from typing import Any, Optional

import cv2
import numpy as np
from PyQt5.QtCore import QSettings, QSignalBlocker, Qt
from PyQt5.QtGui import QFont, QTextOption
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..esci2 import EpsonOpticsInfo
from ..frame_geometry import extract_overview_frame_crop
from ..i18n import tr
from ..models import FrameBox, ScanResult
from ..processing import RenderParams, _is_positive_film, develop_overview_preview, extract_strip_calibration
from ..view_transform import format_view_orientation_summary, normalize_view_rotation_deg
from .export_controls import ExportSettingsGroup
from .noritsu_pad import format_cmyd_compact
from .session_settings import TAB1_LEFT_MIN_WIDTH
from .studio_widgets import ElidedLabel, SegmentedButtonBar
from .theme import (
    BG_PANEL,
    BG_TITLEBAR,
    BORDER_HAIRLINE,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_FONT,
)


class ScannerToolbarWidget(QFrame):
    """Unified slim 36px top bar: scanner connection | 1/2 mode switcher | Zen/Connect/About/?."""

    def __init__(self, app_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("scannerToolbar")
        self.setFixedHeight(38)
        self.setStyleSheet(
            f"QFrame#scannerToolbar {{ background-color: {BG_TITLEBAR}; border-bottom: 1px solid {BORDER_HAIRLINE}; }}"
        )
        tb = QHBoxLayout(self)
        tb.setContentsMargins(10, 4, 10, 4)
        tb.setSpacing(7)

        title = QLabel(app_name)
        title.setFont(QFont(UI_FONT, 10, QFont.Bold))
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; border: none;")
        tb.addWidget(title)

        self.lbl_status = QLabel(tr("toolbar.status_disconnected"))
        self.lbl_status.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; font-weight: bold; font-size: 11px;")
        tb.addWidget(self.lbl_status)

        self.combo_scanner = QComboBox()
        self.combo_scanner.setFocusPolicy(Qt.ClickFocus)
        self.combo_scanner.setMinimumWidth(140)
        self.combo_scanner.setMaximumWidth(260)
        tb.addWidget(self.combo_scanner)

        self.btn_refresh = QPushButton(tr("toolbar.refresh"))
        self.btn_refresh.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        tb.addWidget(self.btn_refresh)

        self.chk_sim = QCheckBox(tr("toolbar.simulation"))
        self.chk_sim.setStyleSheet("font-size: 11px;")
        tb.addWidget(self.chk_sim)

        tb.addStretch(1)
        self.tab_switcher = SegmentedButtonBar(
            [(tr("toolbar.tab1_short"), "0"), (tr("toolbar.tab2_short"), "1")],
            parent=self,
        )
        tb.addWidget(self.tab_switcher)
        tb.addStretch(1)

        self.btn_zen = QPushButton(tr("toolbar.zen"))
        self.btn_zen.setCheckable(True)
        self.btn_zen.setFocusPolicy(Qt.NoFocus)
        self.btn_zen.setToolTip(tr("toolbar.zen_tip"))
        self.btn_zen.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        tb.addWidget(self.btn_zen)

        self.btn_connect = QPushButton(tr("toolbar.connect"))
        self.btn_connect.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        tb.addWidget(self.btn_connect)

        self.btn_about = QPushButton(tr("toolbar.about"))
        self.btn_about.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        tb.addWidget(self.btn_about)

        self.btn_help = QPushButton("?")
        self.btn_help.setFixedWidth(26)
        self.btn_help.setFocusPolicy(Qt.NoFocus)
        self.btn_help.setToolTip(tr("toolbar.help_tip"))
        self.btn_help.setStyleSheet("padding: 3px 0px; font-size: 12px; font-weight: bold;")
        tb.addWidget(self.btn_help)

        # Keep lang_toggle strictly AFTER btn_help so btn_help stays right next to btn_about.
        self.lang_toggle = SegmentedButtonBar(
            [("KR", "ko"), ("EN", "en")],
            parent=self,
        )
        self.lang_toggle.setToolTip(tr("toolbar.lang_tip"))
        tb.addWidget(self.lang_toggle)

    def set_language_value(self, lang: str) -> None:
        self.lang_toggle.set_value(str(lang or "ko"), emit=False)

    def retranslate_ui(self) -> None:
        self.btn_refresh.setText(tr("toolbar.refresh"))
        self.chk_sim.setText(tr("toolbar.simulation"))
        self.tab_switcher.set_labels({"0": tr("toolbar.tab1_short"), "1": tr("toolbar.tab2_short")})
        self.btn_zen.setText(tr("toolbar.zen"))
        self.btn_zen.setToolTip(tr("toolbar.zen_tip"))
        self.btn_connect.setText(tr("toolbar.connect"))
        self.btn_about.setText(tr("toolbar.about"))
        self.btn_help.setToolTip(tr("toolbar.help_tip"))
        self.lang_toggle.setToolTip(tr("toolbar.lang_tip"))

    def set_busy(self, busy: bool) -> None:
        for w in (self.btn_connect, self.chk_sim, self.combo_scanner):
            w.setEnabled(not busy)


class FlatbedActionBarWidget(QWidget):
    """Top action & holder-preset row for Tab 1 (Flatbed TPU Preview)."""

    PRESET_KEYS: tuple[str, ...] = (
        "v700_35mm_12",
        "v700_120_6x45",
        "v700_120_6x6",
        "v700_120_6x7",
        "v700_120_6x9",
        "v700_120_6x10",
        "v700_4x5_2",
        "v700_slide_12",
    )
    # Backward-compatible class metadata referenced by legacy callers/tests.
    PRESETS: tuple[tuple[str, str], ...] = (
        ("35mm 12컷", "v700_35mm_12"),
        ("120 6×4.5", "v700_120_6x45"),
        ("120 6×6", "v700_120_6x6"),
        ("120 6×7", "v700_120_6x7"),
        ("120 6×9", "v700_120_6x9"),
        ("120 6×10", "v700_120_6x10"),
        ("4×5 2매", "v700_4x5_2"),
        ("슬라이드 12컷", "v700_slide_12"),
    )
    WIDE_PRESET_LABELS: dict[str, str] = {
        "v700_35mm_12": "35mm 24컷",
        "v700_120_6x45": "6×4.5 ×8",
        "v700_120_6x6": "6×6 ×6",
        "v700_120_6x7": "6×7 ×6",
        "v700_120_6x9": "6×9 ×4",
        "v700_120_6x10": "6×10 ×4",
        "v700_4x5_2": "4×5 2매",
        "v700_slide_12": "슬라이드 12컷",
    }

    def __init__(self, on_preset, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._is_tpu1 = True
        self._last_rot_deg = 270
        self._last_flip_h = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(4)
        self.btn_overview = QPushButton(tr("action.overview"))
        self.btn_overview.setObjectName("primaryBtn")
        self.btn_overview.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_overview.setToolTip(tr("action.overview_tip"))
        self.combo_overview_dpi = QComboBox()
        self.combo_overview_dpi.addItem(tr("action.ov_dpi_150"), 150)
        self.combo_overview_dpi.addItem(tr("action.ov_dpi_300"), 300)
        self.combo_overview_dpi.addItem(tr("action.ov_dpi_600"), 600)
        self.combo_overview_dpi.setFixedWidth(108)
        self.combo_overview_dpi.setStyleSheet("font-size: 11px;")
        self.combo_overview_dpi.setToolTip(tr("action.ov_dpi_tip"))
        self.btn_focus_cal = QPushButton(tr("action.focus_cal"))
        self.btn_focus_cal.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self._busy = False
        self._focus_cal_supported = True
        self.btn_focus_cal.setToolTip(tr("action.focus_cal_tip_tpu1"))
        self.btn_auto_fit = QPushButton(tr("action.auto_fit"))
        self.btn_auto_fit.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_auto_fit.setToolTip(tr("action.auto_fit_tip"))
        self._lbl_inset = QLabel(tr("action.inset_label"))
        self._lbl_inset.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; font-size: 11px;")
        self.spin_auto_fit_inset = QDoubleSpinBox()
        self.spin_auto_fit_inset.setRange(0.0, 3.0)
        self.spin_auto_fit_inset.setSingleStep(0.1)
        self.spin_auto_fit_inset.setDecimals(1)
        self.spin_auto_fit_inset.setValue(0.4)
        self.spin_auto_fit_inset.setSuffix(" mm")
        self.spin_auto_fit_inset.setFixedWidth(64)
        self.spin_auto_fit_inset.setToolTip(tr("action.inset_tip"))

        # Hidden backward-compatible shim for legacy callers referencing btn_landscape
        self.btn_landscape = QPushButton(tr("action.landscape"), self)
        self.btn_landscape.setCheckable(True)
        self.btn_landscape.setChecked(True)
        self.btn_landscape.setVisible(False)

        # Compact 4-button D4 view orientation group (↺ 90° / ↻ 90° / ⇄ Flip H / ⇅ Flip V)
        self.btn_rot_ccw = QPushButton("↺ 90°")
        self.btn_rot_ccw.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_rot_ccw.setToolTip(tr("action.rot_ccw_tip"))
        self.btn_rot_cw = QPushButton("↻ 90°")
        self.btn_rot_cw.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_rot_cw.setToolTip(tr("action.rot_cw_tip"))
        self.btn_flip_h = QPushButton(tr("action.flip_h"))
        self.btn_flip_h.setCheckable(True)
        self.btn_flip_h.setChecked(False)
        self.btn_flip_h.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_flip_h.setToolTip(tr("action.flip_h_tip"))
        self.btn_flip_v = QPushButton(tr("action.flip_v"))
        self.btn_flip_v.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_flip_v.setToolTip(tr("action.flip_v_tip"))

        self.chk_overview_dev = QCheckBox(tr("action.overview_dev"))
        self.chk_overview_dev.setStyleSheet("font-size: 11px;")
        self.chk_overview_dev.setChecked(True)
        for w in (
            self.btn_overview,
            self.combo_overview_dpi,
            self.btn_focus_cal,
            self.btn_auto_fit,
            self._lbl_inset,
            self.spin_auto_fit_inset,
            self.btn_rot_ccw,
            self.btn_rot_cw,
            self.btn_flip_h,
            self.btn_flip_v,
            self.chk_overview_dev,
        ):
            row1.addWidget(w)
        self.btn_zoom_out = QPushButton("-")
        self.btn_zoom_out.setFixedWidth(24)
        self.btn_zoom_out.setStyleSheet("padding: 3px 0px; font-size: 11px;")
        self.btn_zoom_out.setToolTip(tr("action.zoom_out_tip"))
        self.btn_zoom_reset = QPushButton("100%")
        self.btn_zoom_reset.setFixedWidth(42)
        self.btn_zoom_reset.setStyleSheet("padding: 3px 0px; font-size: 11px;")
        self.btn_zoom_reset.setToolTip(tr("action.zoom_reset_tip"))
        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.setFixedWidth(24)
        self.btn_zoom_in.setStyleSheet("padding: 3px 0px; font-size: 11px;")
        self.btn_zoom_in.setToolTip(tr("action.zoom_in_tip"))
        for w in (self.btn_zoom_out, self.btn_zoom_reset, self.btn_zoom_in):
            row1.addWidget(w)
        row1.addStretch(1)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(4)
        self._lbl_preset = QLabel(tr("action.preset_label"))
        self._lbl_preset.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; font-size: 11px;")
        row2.addWidget(self._lbl_preset)
        self.preset_buttons: dict[str, QPushButton] = {}
        for key in self.PRESET_KEYS:
            lbl = tr(f"preset.narrow.{key}")
            btn = QPushButton(lbl)
            btn.setStyleSheet("padding: 2px 5px; font-size: 11px;")
            btn.setToolTip(tr("action.preset_tip_holder", label=lbl))
            btn.clicked.connect(lambda _=False, k=key: on_preset(k))
            self.preset_buttons[key] = btn
            row2.addWidget(btn)
        self.btn_custom_grid = QPushButton(tr("action.custom_grid"))
        self.btn_custom_grid.setStyleSheet("padding: 2px 5px; font-size: 11px;")
        self.btn_custom_grid.setToolTip(tr("action.custom_grid_tip"))
        row2.addWidget(self.btn_custom_grid)
        self.chk_auto_fit_after_overview = QCheckBox(tr("action.auto_fit_after_overview"))
        self.chk_auto_fit_after_overview.setStyleSheet("font-size: 11px;")
        self.chk_auto_fit_after_overview.setChecked(False)
        self.chk_auto_fit_after_overview.setToolTip(tr("action.auto_fit_after_overview_tip"))
        row2.addWidget(self.chk_auto_fit_after_overview)
        row2.addStretch(1)
        outer.addLayout(row2)

    def _refresh_preset_buttons(self) -> None:
        prefix = "preset.narrow" if self._is_tpu1 else "preset.wide"
        tip_key = "action.preset_tip_holder" if self._is_tpu1 else "action.preset_tip_wide"
        for key in self.PRESET_KEYS:
            btn = self.preset_buttons.get(key)
            if btn is None:
                continue
            lbl = tr(f"{prefix}.{key}")
            btn.setText(lbl)
            btn.setToolTip(tr(tip_key, label=lbl))

    def set_orientation_state(self, rot_deg: int, flip_h: bool) -> None:
        r = normalize_view_rotation_deg(rot_deg)
        fh = bool(flip_h)
        self._last_rot_deg = r
        self._last_flip_h = fh
        summary = format_view_orientation_summary(r, fh)
        with QSignalBlocker(self.btn_flip_h):
            self.btn_flip_h.setChecked(fh)
        with QSignalBlocker(self.btn_landscape):
            self.btn_landscape.setChecked(r in (90, 270))
        self.btn_landscape.setText(tr("action.landscape") if r in (90, 270) else tr("action.portrait"))
        self.btn_rot_ccw.setToolTip(tr("action.rot_ccw_tip_cur", summary=summary))
        self.btn_rot_cw.setToolTip(tr("action.rot_cw_tip_cur", summary=summary))
        self.btn_flip_h.setToolTip(tr("action.flip_h_tip_cur", summary=summary))
        self.btn_flip_v.setToolTip(tr("action.flip_v_tip_cur", summary=summary))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_overview.setEnabled(not self._busy)
        self.combo_overview_dpi.setEnabled(not self._busy)
        self.btn_focus_cal.setEnabled((not self._busy) and self._focus_cal_supported)
        self.btn_auto_fit.setEnabled(not self._busy)
        self.spin_auto_fit_inset.setEnabled(not self._busy)
        self.btn_custom_grid.setEnabled(not self._busy)
        self.chk_auto_fit_after_overview.setEnabled(not self._busy)

    def apply_source_optics(self, optics: EpsonOpticsInfo) -> None:
        is_tpu1 = str(optics.option_unit or "tpu").strip().lower() == "tpu"
        self._is_tpu1 = is_tpu1
        self._focus_cal_supported = is_tpu1
        self.btn_focus_cal.setEnabled((not self._busy) and self._focus_cal_supported)
        self.btn_focus_cal.setToolTip(
            tr("action.focus_cal_tip_tpu1")
            if self._focus_cal_supported
            else tr("action.focus_cal_tip_unsupported")
        )
        self._refresh_preset_buttons()

    def retranslate_ui(self) -> None:
        self.btn_overview.setText(tr("action.overview"))
        self.btn_overview.setToolTip(tr("action.overview_tip"))
        dpi_keys = {150: "action.ov_dpi_150", 300: "action.ov_dpi_300", 600: "action.ov_dpi_600"}
        for i in range(self.combo_overview_dpi.count()):
            val = int(self.combo_overview_dpi.itemData(i) or 0)
            if val in dpi_keys:
                self.combo_overview_dpi.setItemText(i, tr(dpi_keys[val]))
        self.combo_overview_dpi.setToolTip(tr("action.ov_dpi_tip"))
        self.btn_focus_cal.setText(tr("action.focus_cal"))
        self.btn_focus_cal.setToolTip(
            tr("action.focus_cal_tip_tpu1")
            if self._focus_cal_supported
            else tr("action.focus_cal_tip_unsupported")
        )
        self.btn_auto_fit.setText(tr("action.auto_fit"))
        self.btn_auto_fit.setToolTip(tr("action.auto_fit_tip"))
        self._lbl_inset.setText(tr("action.inset_label"))
        self.spin_auto_fit_inset.setToolTip(tr("action.inset_tip"))
        self.btn_flip_h.setText(tr("action.flip_h"))
        self.btn_flip_v.setText(tr("action.flip_v"))
        self.chk_overview_dev.setText(tr("action.overview_dev"))
        self.btn_zoom_out.setToolTip(tr("action.zoom_out_tip"))
        self.btn_zoom_reset.setToolTip(tr("action.zoom_reset_tip"))
        self.btn_zoom_in.setToolTip(tr("action.zoom_in_tip"))
        self._lbl_preset.setText(tr("action.preset_label"))
        self._refresh_preset_buttons()
        self.btn_custom_grid.setText(tr("action.custom_grid"))
        self.btn_custom_grid.setToolTip(tr("action.custom_grid_tip"))
        self.chk_auto_fit_after_overview.setText(tr("action.auto_fit_after_overview"))
        self.chk_auto_fit_after_overview.setToolTip(tr("action.auto_fit_after_overview_tip"))
        self.set_orientation_state(self._last_rot_deg, self._last_flip_h)


class ScanControlsPanel(QWidget):
    """Left full-height rail housing scan source/film/DPI/IR, export settings, actions, and logs."""

    def __init__(
        self,
        initial_output_dir: str,
        settings: Optional[QSettings] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._build_ui(initial_output_dir, settings)

    def _build_ui(self, initial_output_dir: str, settings: Optional[QSettings]) -> None:
        self._supports_ir = True
        self._is_default_status = True
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumWidth(TAB1_LEFT_MIN_WIDTH)
        self.setStyleSheet(f"ScanControlsPanel {{ background-color: {BG_PANEL}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self._grp_scan = QGroupBox(tr("scan.group_title"))
        self._grp_scan.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        f_scan = QFormLayout(self._grp_scan)
        f_scan.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.combo_source = QComboBox()
        self.combo_source.addItem(tr("scan.source_tpu"), "tpu")
        self.combo_source.addItem(tr("scan.source_tpu2"), "tpu2")
        self.combo_source.addItem(tr("scan.source_flatbed"), "flatbed")
        self._lbl_source = QLabel(tr("scan.source_label"))
        f_scan.addRow(self._lbl_source, self.combo_source)

        self.combo_film = QComboBox()
        self.combo_film.addItem(tr("scan.film_color_neg"), "color_negative")
        self.combo_film.addItem(tr("scan.film_bw_neg"), "bw_negative")
        self.combo_film.addItem(tr("scan.film_positive"), "positive")
        self._lbl_film = QLabel(tr("scan.film_label"))
        f_scan.addRow(self._lbl_film, self.combo_film)

        self.combo_dpi = QComboBox()
        for d in (300, 600, 1200, 2400, 3200, 4800, 6400):
            self.combo_dpi.addItem(tr("scan.dpi_max_optical", dpi=d) if d == 6400 else f"{d} DPI", d)
        self.combo_dpi.setCurrentIndex(self.combo_dpi.findData(2400))
        self._lbl_dpi = QLabel(tr("scan.dpi_label"))
        f_scan.addRow(self._lbl_dpi, self.combo_dpi)

        for combo in (self.combo_source, self.combo_film, self.combo_dpi):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(10)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self.chk_ir = QCheckBox(tr("scan.chk_ir"))
        self.chk_ir.setChecked(True)
        self.chk_ir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        f_scan.addRow(self.chk_ir)
        lay.addWidget(self._grp_scan)

        self.export_group = ExportSettingsGroup(initial_output_dir, settings=settings, parent=self)
        self.combo_fmt = self.export_group.combo_fmt
        self.edit_prefix = self.export_group.edit_prefix
        self.spin_start = self.export_group.spin_start
        self.edit_dir = self.export_group.edit_dir
        self.btn_dir = self.export_group.btn_dir
        lay.addWidget(self.export_group)

        self.workflow_mode_bar = SegmentedButtonBar(
            [(tr("scan.wf_immediate"), "immediate"), (tr("scan.wf_develop_first"), "develop_first")],
            parent=self,
        )
        self.workflow_mode_bar.setToolTip(tr("scan.wf_tip"))
        lay.addWidget(self.workflow_mode_bar)

        self.btn_scan_single = QPushButton(tr("scan.btn_single"))
        lay.addWidget(self.btn_scan_single)

        self.btn_scan_batch = QPushButton(tr("scan.btn_batch"))
        self.btn_scan_batch.setObjectName("primaryBtn")
        lay.addWidget(self.btn_scan_batch)

        self.btn_cancel = QPushButton(tr("scan.btn_cancel"))
        self.btn_cancel.setEnabled(False)
        lay.addWidget(self.btn_cancel)

        self.progress = QProgressBar()
        self.progress.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.progress.setMinimumWidth(0)
        lay.addWidget(self.progress)
        self.lbl_prog = ElidedLabel(tr("common.idle"))
        lay.addWidget(self.lbl_prog)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log_box.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.log_box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log_box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.log_box.setMinimumWidth(0)
        lay.addWidget(self.log_box, stretch=1)

    def set_status_text(self, msg: str) -> None:
        self._is_default_status = False
        self.lbl_prog.setText(str(msg or ""))

    def retranslate_ui(self) -> None:
        self._grp_scan.setTitle(tr("scan.group_title"))
        self._lbl_source.setText(tr("scan.source_label"))
        self._lbl_film.setText(tr("scan.film_label"))
        self._lbl_dpi.setText(tr("scan.dpi_label"))

        src_keys = {"tpu": "scan.source_tpu", "tpu2": "scan.source_tpu2", "flatbed": "scan.source_flatbed"}
        for i in range(self.combo_source.count()):
            k = src_keys.get(str(self.combo_source.itemData(i) or ""))
            if k:
                self.combo_source.setItemText(i, tr(k))

        film_keys = {
            "color_negative": "scan.film_color_neg",
            "bw_negative": "scan.film_bw_neg",
            "positive": "scan.film_positive",
        }
        for i in range(self.combo_film.count()):
            k = film_keys.get(str(self.combo_film.itemData(i) or ""))
            if k:
                self.combo_film.setItemText(i, tr(k))

        for i in range(self.combo_dpi.count()):
            d = int(self.combo_dpi.itemData(i) or 0)
            self.combo_dpi.setItemText(i, tr("scan.dpi_max_optical", dpi=d) if d == 6400 else f"{d} DPI")

        self.chk_ir.setText(tr("scan.chk_ir"))
        self.chk_ir.setToolTip(
            tr("scan.ir_tip_supported") if self._supports_ir else tr("scan.ir_tip_unsupported")
        )
        self.export_group.retranslate_ui()
        self.workflow_mode_bar.set_labels(
            {"immediate": tr("scan.wf_immediate"), "develop_first": tr("scan.wf_develop_first")}
        )
        self.workflow_mode_bar.setToolTip(tr("scan.wf_tip"))
        self.btn_scan_single.setText(tr("scan.btn_single"))
        self.btn_scan_batch.setText(tr("scan.btn_batch"))
        self.btn_cancel.setText(tr("scan.btn_cancel"))
        if self._is_default_status:
            self.lbl_prog.setText(tr("common.idle"))

    def set_busy(self, busy: bool) -> None:
        for w in (self.btn_scan_single, self.btn_scan_batch, self.combo_source, self.workflow_mode_bar):
            w.setEnabled(not busy)
        self.btn_cancel.setEnabled(busy)

    def apply_source_optics(self, optics: EpsonOpticsInfo) -> None:
        """Restrict DPI choices and IR availability to match the selected dual-lens optical path."""
        self._supports_ir = bool(optics.supports_ir)
        max_dpi = int(optics.lens_optical_dpi)
        model = self.combo_dpi.model()
        highest_valid_idx = 0
        for i in range(self.combo_dpi.count()):
            val = int(self.combo_dpi.itemData(i) or 0)
            allowed = val <= max_dpi
            if hasattr(model, "item"):
                it = model.item(i)
                if it is not None:
                    it.setEnabled(allowed)
            if allowed:
                highest_valid_idx = i

        cur_dpi = int(self.combo_dpi.currentData() or 0)
        if cur_dpi > max_dpi:
            self.combo_dpi.setCurrentIndex(highest_valid_idx)

        if not self._supports_ir:
            self.chk_ir.setChecked(False)
            self.chk_ir.setEnabled(False)
            self.chk_ir.setToolTip(tr("scan.ir_tip_unsupported"))
        else:
            self.chk_ir.setEnabled(True)
            self.chk_ir.setToolTip(tr("scan.ir_tip_supported"))


def build_overview_display_raw(
    res: Optional[ScanResult],
    max_dim: int = 2400,
) -> Optional[np.ndarray]:
    """Return a display-sized overview array capped at max_dim px so 300/600 DPI stays responsive."""
    if res is None or res.rgb is None or res.rgb.size == 0:
        return None
    rgb = res.rgb
    h, w = rgb.shape[:2]
    lim = max(256, int(max_dim))
    if max(h, w) <= lim:
        return rgb
    scale = float(lim) / float(max(h, w))
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)


def render_base_overview_u8(
    res: Optional[ScanResult],
    film_type: str,
    develop_negative: bool,
    *,
    display_raw: Optional[np.ndarray] = None,
) -> Optional[np.ndarray]:
    """Convert raw flatbed overview ScanResult into an 8-bit display base image."""
    if res is None:
        return None
    src = display_raw if (display_raw is not None and display_raw.size > 0) else build_overview_display_raw(res)
    if src is None or src.size == 0:
        return None
    if develop_negative:
        return develop_overview_preview(src, film_type=film_type)
    if src.dtype == np.uint16:
        return np.clip(
            src.astype(np.float32) * np.float32(255.0 / 65535.0) + np.float32(0.5), 0, 255
        ).astype(np.uint8)
    return src.astype(np.uint8)


def extract_holder_calibration(
    overview: Optional[ScanResult],
    scanned_frames: dict[int, ScanResult],
    frames: list[FrameBox],
    film_type: str,
) -> tuple[Optional[dict[str, Any]], int]:
    """Compute holder-wide locked color/exposure calibration from pre-trimmed, film-filtered frame crops."""
    ft = str(film_type)
    crop_margin = 0.06 if _is_positive_film(ft) else 0.12
    crops: list[np.ndarray] = []
    if overview is not None and overview.rgb is not None and overview.rgb.size > 0:
        bw, bh = max(1.0, float(overview.w_mm)), max(1.0, float(overview.h_mm))
        targets = [b for b in frames if b.enabled] or list(frames)
        for b in targets:
            crop = extract_overview_frame_crop(overview.rgb, b, bw, bh, inner_margin_frac=crop_margin, out_size=128)
            if crop is not None:
                crops.append(crop)
    elif scanned_frames:
        for res in scanned_frames.values():
            if res.rgb is not None and res.rgb.size > 0:
                h_r, w_r = res.rgb.shape[:2]
                r0, r1 = int(h_r * crop_margin), max(int(h_r * crop_margin) + 1, int(h_r * (1.0 - crop_margin)))
                c0, c1 = int(w_r * crop_margin), max(int(w_r * crop_margin) + 1, int(w_r * (1.0 - crop_margin)))
                crops.append(cv2.resize(res.rgb[r0:r1, c0:c1], (128, 128), interpolation=cv2.INTER_AREA))

    if not crops:
        return None, 0

    selected_crops = crops
    if ft in ("color_negative", "bw_negative"):
        film_crops: list[np.ndarray] = []
        c41_crops: list[np.ndarray] = []
        for crop in crops:
            rgb3 = np.repeat(crop[..., None], 3, axis=2) if crop.ndim == 2 else crop[..., :3]
            max_dn = 65535.0 if rgb3.dtype == np.uint16 else 255.0
            cf = rgb3.astype(np.float32) / np.float32(max_dn)
            lum = 0.299 * cf[..., 0] + 0.587 * cf[..., 1] + 0.114 * cf[..., 2]
            in_film = (lum > 0.04) & (lum < 0.85)
            if float(np.mean(in_film)) >= 0.25:
                film_crops.append(crop)
                if ft == "color_negative" and float(np.mean(in_film & (cf[..., 0] > cf[..., 2] * np.float32(1.12)))) >= 0.25:
                    c41_crops.append(crop)
        if c41_crops:
            selected_crops = c41_crops
        elif film_crops:
            selected_crops = film_crops
    elif _is_positive_film(ft):
        slide_crops: list[np.ndarray] = []
        for crop in crops:
            rgb3 = np.repeat(crop[..., None], 3, axis=2) if crop.ndim == 2 else crop[..., :3]
            max_dn = 65535.0 if rgb3.dtype == np.uint16 else 255.0
            cf = rgb3.astype(np.float32) / np.float32(max_dn)
            lum = 0.299 * cf[..., 0] + 0.587 * cf[..., 1] + 0.114 * cf[..., 2]
            in_slide = (lum > 0.025) & (lum < 0.92)
            if float(np.mean(in_slide)) >= 0.25:
                slide_crops.append(crop)
        if slide_crops:
            selected_crops = slide_crops

    return (
        extract_strip_calibration(
            selected_crops,
            film_type=film_type,
            border_margin_frac=0.0,
            reported_border_margin=crop_margin,
        ),
        len(selected_crops),
    )


def format_frame_list_label(box: FrameBox, scanned: bool, params: Optional[RenderParams]) -> str:
    """Format a compact Tab 1 frame list row with geometry, scan status, rotation, and CMY·D."""
    status = tr("frame_list.status_scanned") if scanned else tr("frame_list.status_unscanned")
    tags: list[str] = []
    box_rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(box_rot) >= 0.05:
        tags.append(f"∠{box_rot:+.1f}°")
    if params is not None:
        rot = int(params.rotation_deg) % 360
        if rot != 0:
            tags.append(f"{rot}°")
        fine = float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)
        if abs(fine) >= 0.05:
            tags.append(f"{fine:+.1f}°")
        cmyd = format_cmyd_compact(params)
        if cmyd:
            tags.append(cmyd)
    extra = (" · " + " ".join(tags)) if tags else ""
    return f"{box.label()} [{status}] ({box.x_mm:.1f}, {box.y_mm:.1f}) {box.w_mm:.1f}×{box.h_mm:.1f}mm{extra}"


_DETACHED_THREADS: list[Any] = []


def detach_stuck_thread(thread: Any) -> None:
    """Detach a wedged QThread from its Qt parent so ~QThread() never aborts on exit."""
    if thread is None:
        return
    try:
        thread.disconnect()
    except Exception:
        pass
    try:
        thread.setParent(None)
    except Exception:
        pass
    _DETACHED_THREADS.append(thread)


def has_detached_running_threads() -> bool:
    """Return True if any detached QThread is still blocked inside OS/driver I/O."""
    return any(getattr(t, "isRunning", lambda: False)() for t in _DETACHED_THREADS)


def teardown_window_workers(worker: Any, develop_panel: Any, export_worker: Any, real_scanner: Any, usb_lock: Any) -> None:
    """Cleanly stop or detach background QThreads and close the scanner handle on window exit."""
    if worker is not None and worker.isRunning():
        detach_stuck_thread(worker)
    develop_panel.stop_worker()
    if export_worker is not None and export_worker.isRunning():
        export_worker.stop()
        if not export_worker.wait(3000):
            detach_stuck_thread(export_worker)
    if usb_lock.acquire(blocking=False):
        try:
            real_scanner.close()
        except Exception:
            pass
        finally:
            usb_lock.release()


def populate_scanner_combo(combo: QComboBox, devices: list[Any]) -> None:
    """Populate top-toolbar scanner combo box without firing selection signals."""
    combo.blockSignals(True)
    combo.clear()
    if devices:
        for d in devices:
            combo.addItem(d.display_label(), d)
    else:
        combo.addItem(tr("toolbar.no_scanner"), None)
    combo.blockSignals(False)


def bind_scanner_from_summary(summary: Any, current_scanner: Any, usb_lock: Any) -> Any:
    """Close previous real scanner handle and create a new EpsonScanner bound to summary."""
    from ..scanner import EpsonScanner
    from ..transport import EpsonDeviceSummary, create_epson_transport

    with usb_lock:
        try:
            current_scanner.close()
        except Exception:
            pass
        return EpsonScanner(create_epson_transport(summary)) if isinstance(summary, EpsonDeviceSummary) else EpsonScanner()


def build_stage_job(
    frame_idx: int,
    res: ScanResult,
    disk_queue: Any,
    *,
    film_type: str = "color_negative",
    view_rotation_deg: int = 270,
    view_flip_h: bool = False,
    locked_calibration: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Assemble an ExportWorker job payload that stages a raw scan into DiskBackedScanQueue."""
    return {
        "mode": "stage_to_queue",
        "frame_index": int(frame_idx),
        "result": res,
        "disk_queue": disk_queue,
        "film_type": str(film_type),
        "view_rotation_deg": int(view_rotation_deg),
        "view_flip_h": bool(view_flip_h),
        "locked_calibration": locked_calibration,
    }


def build_export_job(
    frame_idx: int,
    save_num: int,
    res: Optional[ScanResult],
    params: RenderParams,
    out_dir: str,
    prefix: str,
    fmt: str,
    jpeg_quality: int = 100,
    prevent_overwrite: bool = True,
    dump_raw_ir: bool = False,
    *,
    queued_ref: Optional[Any] = None,
    disk_queue: Optional[Any] = None,
) -> dict[str, Any]:
    """Assemble an ExportWorker job payload dict (in-memory or disk-backed streaming)."""
    return {
        "mode": "export",
        "frame_index": frame_idx,
        "save_num": save_num,
        "result": res,
        "queued_ref": queued_ref,
        "disk_queue": disk_queue,
        "params": params,
        "out_dir": out_dir,
        "prefix": prefix,
        "fmt": fmt,
        "jpeg_quality": int(jpeg_quality),
        "prevent_overwrite": bool(prevent_overwrite),
        "dump_raw_ir": bool(dump_raw_ir),
    }


def open_focus_calibration_dialog(
    scanner: Any,
    usb_lock: Any,
    frames: list[FrameBox],
    selected_idx: int,
    film_type: str,
    parent: Optional[QWidget] = None,
    settings: Optional[Any] = None,
    option_unit: str = "tpu",
) -> None:
    """Open FocusCalibrationDialog centered on the currently selected frame."""
    if str(option_unit or "tpu").strip().lower() != "tpu":
        from PyQt5.QtWidgets import QMessageBox

        QMessageBox.information(
            parent,
            tr("focus_cal.unsupported_title"),
            tr("focus_cal.unsupported_body"),
        )
        return

    from .focus_cal_dialog import FocusCalibrationDialog
    from .focus_tutorial import prompt_focus_tutorial_mode

    tutorial_mode = prompt_focus_tutorial_mode(settings=settings, parent=parent)
    if tutorial_mode is None:
        return

    b = frames[selected_idx] if 0 <= selected_idx < len(frames) else None
    cx, cy = (b.x_mm + b.w_mm * 0.5, b.y_mm + b.h_mm * 0.5) if b is not None else (36.0, 28.0)
    dlg = FocusCalibrationDialog(
        scanner=scanner,
        usb_lock=usb_lock,
        initial_center_mm=(cx, cy),
        film_type=film_type,
        tutorial_mode=tutorial_mode,
        parent=parent,
    )
    dlg.exec_()


def build_about_html(app_name: str, version: str) -> str:
    """Return rich-text HTML body for the About dialog including GitHub and Ko-fi links."""
    return tr("about.html", app_name=app_name, version=version)


def show_about_dialog(parent: Optional[QWidget], app_name: str, version: str) -> None:
    """Display GPL-3.0-or-later license, compatibility notice, and Ko-fi/GitHub links."""
    from PyQt5.QtWidgets import QMessageBox

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Information)
    box.setWindowTitle(tr("about.title", app_name=app_name))
    box.setTextFormat(Qt.RichText)
    box.setTextInteractionFlags(Qt.TextBrowserInteraction)
    box.setText(build_about_html(app_name, version))
    box.setStandardButtons(QMessageBox.Ok)
    box.exec_()
