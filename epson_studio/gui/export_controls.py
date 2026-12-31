# SPDX-License-Identifier: GPL-3.0-or-later
"""Modular export settings group with start-number counter, JPEG quality, and QSettings persistence."""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from PyQt5.QtCore import QSettings, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from ..i18n import tr
from .session_settings import default_output_dir, resolve_safe_output_dir


class ExportSettingsGroup(QGroupBox):
    """Export format, JPEG quality, sequential start-number counter, and output folder controls."""

    def __init__(
        self,
        initial_output_dir: str,
        settings: Optional[QSettings] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(tr("export.group_title"), parent)
        self._settings = settings
        self._default_output_dir = str(initial_output_dir or default_output_dir())
        self.replaced_dir_notice: Optional[tuple[str, str]] = None
        self._batch_start_num: Optional[int] = None
        self._batch_scanned_frames: list[int] = []
        self._batch_frame_order: dict[int, int] = {}
        self._build_ui(self._default_output_dir)
        if self._settings is not None:
            self.load_settings()

    def _build_ui(self, initial_output_dir: str) -> None:
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        f_out = QFormLayout(self)
        f_out.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.combo_fmt = QComboBox()
        self.combo_fmt.addItem(tr("export.fmt_tif"), "tif")
        self.combo_fmt.addItem(tr("export.fmt_jpg"), "jpg")
        self.combo_fmt.addItem(tr("export.fmt_both"), "both")
        self.combo_fmt.addItem(tr("export.fmt_linear_tif"), "linear_tif")
        self.combo_fmt.addItem(tr("export.fmt_linear_both"), "linear_both")
        self.combo_fmt.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_fmt.setMinimumContentsLength(10)
        self.combo_fmt.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.combo_fmt.currentIndexChanged.connect(self._sync_jpg_quality_enabled)
        self._lbl_fmt = QLabel(tr("export.fmt_label"))
        f_out.addRow(self._lbl_fmt, self.combo_fmt)

        self.spin_jpg_quality = QSpinBox()
        self.spin_jpg_quality.setRange(1, 100)
        self.spin_jpg_quality.setSingleStep(5)
        self.spin_jpg_quality.setValue(100)
        self.spin_jpg_quality.setSuffix(" %")
        self.spin_jpg_quality.setToolTip(tr("export.jpg_quality_tip"))
        self._lbl_jpg_q = QLabel(tr("export.jpg_quality_label"))
        f_out.addRow(self._lbl_jpg_q, self.spin_jpg_quality)

        self.edit_prefix = QLineEdit("epson_scan")
        self.edit_prefix.setMinimumWidth(0)
        self._lbl_prefix = QLabel(tr("export.prefix_label"))
        f_out.addRow(self._lbl_prefix, self.edit_prefix)

        self.spin_start = QSpinBox()
        self.spin_start.setRange(1, 99999)
        self.spin_start.setValue(1)
        self.spin_start.setToolTip(tr("export.start_tip"))
        self.spin_start.valueChanged.connect(self._on_start_num_changed)
        self._lbl_start = QLabel(tr("export.start_label"))
        f_out.addRow(self._lbl_start, self.spin_start)

        dir_hdr = QHBoxLayout()
        dir_hdr.setContentsMargins(0, 0, 0, 0)
        dir_hdr.setSpacing(4)
        dir_hdr.addStretch(1)
        self.btn_dir = QPushButton(tr("export.btn_dir"))
        self.btn_dir.setToolTip(tr("export.btn_dir_tip"))
        self.btn_dir.clicked.connect(self._choose_dir)
        self.btn_open_dir = QPushButton(tr("export.btn_open_dir"))
        self.btn_open_dir.setToolTip(tr("export.btn_open_dir_tip"))
        self.btn_open_dir.clicked.connect(self._open_dir)
        dir_hdr.addWidget(self.btn_dir)
        dir_hdr.addWidget(self.btn_open_dir)
        self._lbl_dir = QLabel(tr("export.dir_label"))
        f_out.addRow(self._lbl_dir, dir_hdr)

        self.edit_dir = QLineEdit(initial_output_dir)
        self.edit_dir.setMinimumWidth(0)
        self.edit_dir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.edit_dir.setPlaceholderText(tr("export.dir_placeholder"))
        self.edit_dir.textChanged.connect(self._sync_dir_tooltip)
        self._sync_dir_tooltip(self.edit_dir.text())
        self.edit_dir.setCursorPosition(len(self.edit_dir.text()))
        f_out.addRow(self.edit_dir)

        self.chk_prevent_overwrite = QCheckBox(tr("export.chk_overwrite"))
        self.chk_prevent_overwrite.setChecked(True)
        self.chk_prevent_overwrite.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        f_out.addRow(self.chk_prevent_overwrite)

        self.chk_dump_raw_ir = QCheckBox(tr("export.chk_dump_raw_ir"))
        self.chk_dump_raw_ir.setChecked(False)
        self.chk_dump_raw_ir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.chk_dump_raw_ir.setToolTip(tr("export.chk_dump_raw_ir_tip"))
        f_out.addRow(self.chk_dump_raw_ir)

        self._sync_jpg_quality_enabled()

    def retranslate_ui(self) -> None:
        self.setTitle(tr("export.group_title"))
        fmt_keys = {
            "tif": "export.fmt_tif",
            "jpg": "export.fmt_jpg",
            "both": "export.fmt_both",
            "linear_tif": "export.fmt_linear_tif",
            "linear_both": "export.fmt_linear_both",
        }
        for i in range(self.combo_fmt.count()):
            key = fmt_keys.get(str(self.combo_fmt.itemData(i) or ""))
            if key:
                self.combo_fmt.setItemText(i, tr(key))
        self._lbl_fmt.setText(tr("export.fmt_label"))
        self._lbl_jpg_q.setText(tr("export.jpg_quality_label"))
        self.spin_jpg_quality.setToolTip(tr("export.jpg_quality_tip"))
        self._lbl_prefix.setText(tr("export.prefix_label"))
        self._lbl_start.setText(tr("export.start_label"))
        self.spin_start.setToolTip(tr("export.start_tip"))
        self._lbl_dir.setText(tr("export.dir_label"))
        self.btn_dir.setText(tr("export.btn_dir"))
        self.btn_dir.setToolTip(tr("export.btn_dir_tip"))
        self.btn_open_dir.setText(tr("export.btn_open_dir"))
        self.btn_open_dir.setToolTip(tr("export.btn_open_dir_tip"))
        self.edit_dir.setPlaceholderText(tr("export.dir_placeholder"))
        self.chk_prevent_overwrite.setText(tr("export.chk_overwrite"))
        self.chk_dump_raw_ir.setText(tr("export.chk_dump_raw_ir"))
        self.chk_dump_raw_ir.setToolTip(tr("export.chk_dump_raw_ir_tip"))

    def _sync_jpg_quality_enabled(self) -> None:
        fmt = str(self.combo_fmt.currentData() or "tif")
        self.spin_jpg_quality.setEnabled(fmt in ("jpg", "both"))

    def _on_start_num_changed(self, value: int) -> None:
        if self._settings is not None:
            self._settings.setValue("export/start_num", int(value))

    def _sync_dir_tooltip(self, text: str) -> None:
        self.edit_dir.setToolTip(str(text or "").strip() or self._default_output_dir)

    def _choose_dir(self) -> None:
        start = Path(self.edit_dir.text().strip() or self._default_output_dir)
        while not start.exists():
            parent = start.parent
            if parent == start:
                start = Path.home()
                break
            start = parent
        chosen = QFileDialog.getExistingDirectory(self, tr("export.dlg_choose_dir"), str(start))
        if chosen:
            self.edit_dir.setText(chosen)
            self.edit_dir.setCursorPosition(len(chosen))
            if self._settings is not None:
                self._settings.setValue("export/dir", chosen)

    def _open_dir(self) -> None:
        target = Path(self.edit_dir.text().strip() or self._default_output_dir)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("export.dlg_open_fail_title"),
                tr("export.dlg_open_fail_body", target=target, exc=exc),
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def load_settings(self) -> None:
        if self._settings is None:
            return
        fmt = str(self._settings.value("export/format", "tif"))
        idx = self.combo_fmt.findData(fmt)
        if idx >= 0:
            self.combo_fmt.setCurrentIndex(idx)

        q = self._settings.value("export/jpeg_quality", 100)
        try:
            self.spin_jpg_quality.setValue(max(1, min(100, int(q))))
        except (TypeError, ValueError):
            self.spin_jpg_quality.setValue(100)

        prefix = str(self._settings.value("export/prefix", "epson_scan") or "epson_scan")
        self.edit_prefix.setText(prefix)

        start_num = self._settings.value("export/start_num", 1)
        try:
            self.spin_start.blockSignals(True)
            self.spin_start.setValue(max(1, min(99999, int(start_num))))
        except (TypeError, ValueError):
            self.spin_start.setValue(1)
        finally:
            self.spin_start.blockSignals(False)

        saved_dir = str(self._settings.value("export/dir", "") or "").strip()
        resolved, replaced = resolve_safe_output_dir(saved_dir, fallback_dir=self._default_output_dir)
        self.edit_dir.setText(resolved)
        self.edit_dir.setCursorPosition(len(resolved))
        if replaced:
            self.replaced_dir_notice = (saved_dir, resolved)
            self._settings.setValue("export/dir", resolved)

        prevent = self._settings.value("export/prevent_overwrite", True)
        if isinstance(prevent, str):
            prevent = prevent.lower() not in ("false", "0", "no")
        self.chk_prevent_overwrite.setChecked(bool(prevent))

        dump = self._settings.value("export/dump_raw_ir", False)
        if isinstance(dump, str):
            dump = dump.lower() in ("true", "1", "yes")
        self.chk_dump_raw_ir.setChecked(bool(dump))
        self._sync_jpg_quality_enabled()

    def save_settings(self) -> None:
        if self._settings is None:
            return
        self._settings.setValue("export/format", str(self.combo_fmt.currentData() or "tif"))
        self._settings.setValue("export/jpeg_quality", int(self.spin_jpg_quality.value()))
        self._settings.setValue("export/prefix", self.edit_prefix.text().strip() or "epson_scan")
        self._settings.setValue("export/start_num", int(self.spin_start.value()))
        self._settings.setValue("export/dir", self.edit_dir.text().strip())
        self._settings.setValue("export/prevent_overwrite", bool(self.chk_prevent_overwrite.isChecked()))
        self._settings.setValue("export/dump_raw_ir", bool(self.chk_dump_raw_ir.isChecked()))

    def begin_batch(self, frame_indices: Optional[Sequence[int]] = None) -> None:
        self._batch_start_num = int(self.spin_start.value())
        self._batch_scanned_frames = []
        self._batch_frame_order = {}
        if frame_indices is not None:
            for fidx in frame_indices:
                key = int(fidx)
                if key not in self._batch_frame_order:
                    self._batch_frame_order[key] = len(self._batch_frame_order)

    def record_scanned(self, fidx: int) -> None:
        if fidx not in self._batch_scanned_frames:
            self._batch_scanned_frames.append(fidx)

    def save_num_for(self, fidx: int) -> int:
        if self._batch_start_num is None:
            return int(fidx)
        key = int(fidx)
        if key in self._batch_frame_order:
            return self._batch_start_num + self._batch_frame_order[key]
        if fidx in self._batch_scanned_frames:
            return self._batch_start_num + self._batch_scanned_frames.index(fidx)
        return self._batch_start_num + len(self._batch_scanned_frames)

    def finish_batch(self) -> Optional[str]:
        count = len(self._batch_scanned_frames)
        start = self._batch_start_num
        assigned_nums = [self.save_num_for(fidx) for fidx in self._batch_scanned_frames]
        has_order = bool(self._batch_frame_order)
        self._batch_start_num = None
        self._batch_scanned_frames = []
        self._batch_frame_order = {}
        if start is None or count <= 0:
            return None
        if has_order and assigned_nums:
            next_num = min(99999, max(max(assigned_nums) + 1, start + count))
        else:
            next_num = min(99999, start + count)
        self.spin_start.setValue(next_num)
        return tr("export.counter_log", start=start, next_num=next_num, count=count)
