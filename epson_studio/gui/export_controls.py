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
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from .session_settings import default_output_dir, resolve_safe_output_dir


class ExportSettingsGroup(QGroupBox):
    """Export format, JPEG quality, sequential start-number counter, and output folder controls."""

    def __init__(
        self,
        initial_output_dir: str,
        settings: Optional[QSettings] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("저장 설정", parent)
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
        self.combo_fmt.addItem("16-bit TIFF (현상본)", "tif")
        self.combo_fmt.addItem("8-bit JPEG (현상본)", "jpg")
        self.combo_fmt.addItem("16-bit TIFF + JPEG", "both")
        self.combo_fmt.addItem("16-bit Linear Raw TIFF (무보정 선형)", "linear_tif")
        self.combo_fmt.addItem("16-bit Linear Raw + 현상 TIFF", "linear_both")
        self.combo_fmt.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_fmt.setMinimumContentsLength(10)
        self.combo_fmt.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.combo_fmt.currentIndexChanged.connect(self._sync_jpg_quality_enabled)
        f_out.addRow("출력 포맷:", self.combo_fmt)

        self.spin_jpg_quality = QSpinBox()
        self.spin_jpg_quality.setRange(1, 100)
        self.spin_jpg_quality.setSingleStep(5)
        self.spin_jpg_quality.setValue(100)
        self.spin_jpg_quality.setSuffix(" %")
        self.spin_jpg_quality.setToolTip("JPEG 저장 시 화질 (1~100%, 기본 100%)")
        f_out.addRow("JPEG 화질:", self.spin_jpg_quality)

        self.edit_prefix = QLineEdit("epson_scan")
        self.edit_prefix.setMinimumWidth(0)
        f_out.addRow("파일 접두어:", self.edit_prefix)

        self.spin_start = QSpinBox()
        self.spin_start.setRange(1, 99999)
        self.spin_start.setValue(1)
        self.spin_start.setToolTip("이 번호부터 순차 저장됩니다. 스캔 완료 시 다음 번호로 자동 증가합니다.")
        self.spin_start.valueChanged.connect(self._on_start_num_changed)
        f_out.addRow("시작 번호:", self.spin_start)

        dir_hdr = QHBoxLayout()
        dir_hdr.setContentsMargins(0, 0, 0, 0)
        dir_hdr.setSpacing(4)
        dir_hdr.addStretch(1)
        self.btn_dir = QPushButton("폴더")
        self.btn_dir.setToolTip("스캔 파일 저장 폴더 변경")
        self.btn_dir.clicked.connect(self._choose_dir)
        self.btn_open_dir = QPushButton("열기")
        self.btn_open_dir.setToolTip("현재 저장 폴더를 탐색기/Finder로 열기")
        self.btn_open_dir.clicked.connect(self._open_dir)
        dir_hdr.addWidget(self.btn_dir)
        dir_hdr.addWidget(self.btn_open_dir)
        f_out.addRow("저장 경로:", dir_hdr)

        self.edit_dir = QLineEdit(initial_output_dir)
        self.edit_dir.setMinimumWidth(0)
        self.edit_dir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.edit_dir.setPlaceholderText("저장 폴더 경로")
        self.edit_dir.textChanged.connect(self._sync_dir_tooltip)
        self._sync_dir_tooltip(self.edit_dir.text())
        self.edit_dir.setCursorPosition(len(self.edit_dir.text()))
        f_out.addRow(self.edit_dir)

        self.chk_prevent_overwrite = QCheckBox("기존 파일 덮어쓰기 방지 (_2, _3 자동 부여)")
        self.chk_prevent_overwrite.setChecked(True)
        self.chk_prevent_overwrite.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        f_out.addRow(self.chk_prevent_overwrite)

        self.chk_dump_raw_ir = QCheckBox("무보정 Raw RGB+IR 덤프 함께 저장")
        self.chk_dump_raw_ir.setChecked(False)
        self.chk_dump_raw_ir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.chk_dump_raw_ir.setToolTip("저장 폴더 하위 ir_raw_dumps/에 무보정 16-bit RGB/IR TIFF 및 진단 JSON을 함께 기록합니다.")
        f_out.addRow(self.chk_dump_raw_ir)

        self._sync_jpg_quality_enabled()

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
        chosen = QFileDialog.getExistingDirectory(self, "저장 폴더 선택", str(start))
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
                "저장 폴더 열기 실패",
                f"저장 폴더를 생성하거나 열 수 없습니다:\n{target}\n\n{exc}",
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
        return f"[카운터] 다음 시작 번호 자동 증가: {start} → {next_num} ({count}프레임)"
