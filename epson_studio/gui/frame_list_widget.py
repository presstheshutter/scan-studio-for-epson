# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 1 frame list panel with multi-selection readout and manual add/remove buttons."""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QItemSelectionModel, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from ..models import FrameBox
from ..processing import RenderParams
from .scan_controls_panel import format_frame_list_label
from .theme import MONO_FONT


class FrameListPanelWidget(QGroupBox):
    """Frame list box with extended selection and side + / - frame management buttons."""

    addRequested = pyqtSignal()
    removeRequested = pyqtSignal()
    selectionIndicesChanged = pyqtSignal(object, int)
    itemCheckToggled = pyqtSignal(int, bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            "프레임 목록 (Ctrl+클릭 다중 선택 · 드래그로 새 박스 추가 · 우클릭 포함/제외 · Del 삭제 · 숫자 1~9 CMY·D 보정)",
            parent,
        )
        self._busy = False
        self._has_selection = False
        self._build_ui()

    def _build_ui(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(6)

        self.frame_list = QListWidget()
        self.frame_list.setMaximumHeight(120)
        self.frame_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.frame_list.itemSelectionChanged.connect(self._on_list_selection_changed)
        self.frame_list.itemChanged.connect(self._on_list_item_changed)
        row.addWidget(self.frame_list, stretch=1)

        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(4)

        self.btn_add_frame = QPushButton("+ 프레임 추가")
        self.btn_add_frame.setToolTip("새 스캔 프레임을 수동 추가합니다.")
        self.btn_add_frame.setMinimumWidth(112)
        self.btn_add_frame.clicked.connect(self.addRequested.emit)
        side.addWidget(self.btn_add_frame)

        self.btn_remove_frame = QPushButton("- 프레임 제거")
        self.btn_remove_frame.setToolTip("선택된 프레임(들)을 제거합니다 (Delete).")
        self.btn_remove_frame.setMinimumWidth(112)
        self.btn_remove_frame.setEnabled(False)
        self.btn_remove_frame.clicked.connect(self.removeRequested.emit)
        side.addWidget(self.btn_remove_frame)

        self.lbl_selection = QLabel("선택: 0개")
        self.lbl_selection.setAlignment(Qt.AlignCenter)
        self.lbl_selection.setFont(QFont(MONO_FONT, 8))
        self.lbl_selection.setStyleSheet("color: #94a3b8; border: none; padding: 2px 0;")
        side.addWidget(self.lbl_selection)

        side.addStretch(1)
        row.addLayout(side)

    def _on_list_selection_changed(self) -> None:
        rows = sorted({idx.row() for idx in self.frame_list.selectedIndexes()})
        cur = self.frame_list.currentRow()
        if rows and cur not in rows:
            cur = rows[0]
        elif not rows:
            cur = -1
        self._update_selection_meta(rows)
        self.selectionIndicesChanged.emit(rows, cur)

    def _on_list_item_changed(self, item: QListWidgetItem) -> None:
        row_idx = self.frame_list.row(item)
        if row_idx >= 0:
            self.itemCheckToggled.emit(row_idx, item.checkState() == Qt.Checked)

    def _update_selection_meta(self, rows: list[int]) -> None:
        count = len(rows)
        self._has_selection = count > 0
        if count > 1:
            self.lbl_selection.setText(f"선택: {count}개 (일괄 회전)")
            self.lbl_selection.setStyleSheet("color: #38bdf8; border: none; padding: 2px 0; font-weight: bold;")
        else:
            self.lbl_selection.setText(f"선택: {count}개")
            self.lbl_selection.setStyleSheet("color: #94a3b8; border: none; padding: 2px 0;")
        self.btn_remove_frame.setEnabled((not self._busy) and self._has_selection)

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_add_frame.setEnabled(not self._busy)
        self.btn_remove_frame.setEnabled((not self._busy) and self._has_selection)

    def refresh(
        self,
        frames: list[FrameBox],
        scanned_indices: set[int],
        params_map: dict[int, RenderParams],
        selected_indices: list[int],
        primary_idx: int,
    ) -> None:
        with QSignalBlocker(self.frame_list):
            self.frame_list.clear()
            for box in frames:
                it = QListWidgetItem(
                    format_frame_list_label(box, box.index in scanned_indices, params_map.get(box.index))
                )
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if box.enabled else Qt.Unchecked)
                self.frame_list.addItem(it)
            self._apply_selection_blocked(selected_indices, primary_idx)
        self._update_selection_meta([i for i in selected_indices if 0 <= i < len(frames)])

    def sync_selection(self, selected_indices: list[int], primary_idx: int) -> None:
        with QSignalBlocker(self.frame_list):
            self._apply_selection_blocked(selected_indices, primary_idx)
        count = self.frame_list.count()
        valid = [i for i in selected_indices if 0 <= i < count]
        self._update_selection_meta(valid)

    def _apply_selection_blocked(self, selected_indices: list[int], primary_idx: int) -> None:
        sel_model = self.frame_list.selectionModel()
        count = self.frame_list.count()
        valid = sorted({int(i) for i in selected_indices if 0 <= int(i) < count})
        if sel_model is not None:
            sel_model.clearSelection()
            for row_idx in valid:
                model_idx = self.frame_list.model().index(row_idx, 0)
                sel_model.select(model_idx, QItemSelectionModel.Select | QItemSelectionModel.Rows)
            if 0 <= primary_idx < count:
                model_idx = self.frame_list.model().index(primary_idx, 0)
                sel_model.setCurrentIndex(model_idx, QItemSelectionModel.NoUpdate)
        elif 0 <= primary_idx < count:
            self.frame_list.setCurrentRow(primary_idx)
