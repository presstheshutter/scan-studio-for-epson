# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 1 full-height right-rail frame list panel with multi-selection and + / - buttons."""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QItemSelectionModel, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..i18n import tr
from ..models import FrameBox
from ..processing import RenderParams
from .scan_controls_panel import format_frame_list_label
from .theme import MONO_FONT, TEXT_SECONDARY


class FrameListPanelWidget(QGroupBox):
    """Full-height Tab 1 frame list with extended selection and compact + / - header buttons."""

    addRequested = pyqtSignal()
    removeRequested = pyqtSignal()
    checkUnscannedRequested = pyqtSignal()
    renumberRequested = pyqtSignal()
    selectionIndicesChanged = pyqtSignal(object, int)
    itemCheckToggled = pyqtSignal(int, bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(tr("frame_list.group_title"), parent)
        self.setToolTip(tr("frame_list.tooltip"))
        self._busy = False
        self._has_selection = False
        self._last_selected_count = 0
        self._build_ui()

    def _build_ui(self) -> None:
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(5)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(4)

        self.btn_add_frame = QPushButton(tr("frame_list.btn_add"))
        self.btn_add_frame.setToolTip(tr("frame_list.btn_add_tip"))
        self.btn_add_frame.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self.btn_add_frame.clicked.connect(self.addRequested.emit)
        hdr.addWidget(self.btn_add_frame)

        self.btn_remove_frame = QPushButton(tr("frame_list.btn_remove"))
        self.btn_remove_frame.setToolTip(tr("frame_list.btn_remove_tip"))
        self.btn_remove_frame.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self.btn_remove_frame.setEnabled(False)
        self.btn_remove_frame.clicked.connect(self.removeRequested.emit)
        hdr.addWidget(self.btn_remove_frame)

        self.btn_check_unscanned = QPushButton(tr("frame_list.btn_unscanned"))
        self.btn_check_unscanned.setToolTip(tr("frame_list.btn_unscanned_tip"))
        self.btn_check_unscanned.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self.btn_check_unscanned.clicked.connect(self.checkUnscannedRequested.emit)
        hdr.addWidget(self.btn_check_unscanned)

        self.btn_renumber = QPushButton(tr("frame_list.btn_renumber"))
        self.btn_renumber.setToolTip(tr("frame_list.btn_renumber_tip"))
        self.btn_renumber.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_renumber.clicked.connect(self.renumberRequested.emit)
        hdr.addWidget(self.btn_renumber)

        hdr.addStretch(1)
        self.lbl_selection = QLabel(tr("frame_list.selected_count", count=0))
        self.lbl_selection.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_selection.setFont(QFont(MONO_FONT, 8))
        self.lbl_selection.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; padding: 0 2px;")
        hdr.addWidget(self.lbl_selection)
        outer.addLayout(hdr)

        self.frame_list = QListWidget()
        self.frame_list.setFont(QFont(MONO_FONT, 8))
        self.frame_list.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.frame_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frame_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.frame_list.itemSelectionChanged.connect(self._on_list_selection_changed)
        self.frame_list.itemChanged.connect(self._on_list_item_changed)
        outer.addWidget(self.frame_list, stretch=1)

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
        self._last_selected_count = count
        self._has_selection = count > 0
        if count > 1:
            self.lbl_selection.setText(tr("frame_list.selected_count_multi", count=count))
            self.lbl_selection.setStyleSheet("color: #ffffff; border: none; padding: 0 2px; font-weight: bold;")
        else:
            self.lbl_selection.setText(tr("frame_list.selected_count", count=count))
            self.lbl_selection.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; padding: 0 2px;")
        self.btn_remove_frame.setEnabled((not self._busy) and self._has_selection)

    def retranslate_ui(self) -> None:
        self.setTitle(tr("frame_list.group_title"))
        self.setToolTip(tr("frame_list.tooltip"))
        self.btn_add_frame.setText(tr("frame_list.btn_add"))
        self.btn_add_frame.setToolTip(tr("frame_list.btn_add_tip"))
        self.btn_remove_frame.setText(tr("frame_list.btn_remove"))
        self.btn_remove_frame.setToolTip(tr("frame_list.btn_remove_tip"))
        self.btn_check_unscanned.setText(tr("frame_list.btn_unscanned"))
        self.btn_check_unscanned.setToolTip(tr("frame_list.btn_unscanned_tip"))
        self.btn_renumber.setText(tr("frame_list.btn_renumber"))
        self.btn_renumber.setToolTip(tr("frame_list.btn_renumber_tip"))
        if self._last_selected_count > 1:
            self.lbl_selection.setText(tr("frame_list.selected_count_multi", count=self._last_selected_count))
        else:
            self.lbl_selection.setText(tr("frame_list.selected_count", count=self._last_selected_count))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.btn_add_frame.setEnabled(not self._busy)
        self.btn_remove_frame.setEnabled((not self._busy) and self._has_selection)
        self.btn_check_unscanned.setEnabled(not self._busy)
        self.btn_renumber.setEnabled(not self._busy)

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
