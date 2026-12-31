# SPDX-License-Identifier: GPL-3.0-or-later
"""Reusable Neutral Grey studio UI widgets: ElidedLabel, SegmentedButtonBar, FilmstripBar, CompactLogMirror."""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEvent, QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFont, QPixmap, QTextOption
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from .theme import (
    BG_CONTROL,
    BG_CONTROL_ACTIVE,
    BG_CONTROL_HOVER,
    BG_INPUT,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_HAIRLINE,
    MONO_FONT,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)


class ElidedLabel(QLabel):
    """Single-line label that elides long text without expanding its parent layout."""

    def __init__(
        self,
        text: str = "",
        elide_mode: Qt.TextElideMode = Qt.ElideRight,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._full_text = str(text or "")
        self._elide_mode = elide_mode
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self._apply_elided_text()

    def fullText(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_elided_text()

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        return QSize(0, max(sh.height(), self.fontMetrics().height() + 2))

    def minimumSizeHint(self) -> QSize:
        sh = super().minimumSizeHint()
        return QSize(0, max(sh.height(), self.fontMetrics().height() + 2))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elided_text()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._apply_elided_text()

    def _apply_elided_text(self) -> None:
        single_line = " ".join(self._full_text.splitlines()).strip()
        avail = max(0, self.contentsRect().width())
        if avail > 0 and single_line:
            shown = self.fontMetrics().elidedText(single_line, self._elide_mode, avail)
        else:
            shown = single_line
        super().setText(shown)
        self.setToolTip(self._full_text if shown != single_line else "")


class SegmentedButtonBar(QFrame):
    """Flat hairline-bordered segmented toggle bar with Neutral Grey active highlight."""

    valueChanged = pyqtSignal(str)

    def __init__(
        self,
        items: list[tuple[str, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._items = list(items)
        self._value = self._items[0][1] if self._items else ""
        self.buttons: dict[str, QPushButton] = {}
        self.setObjectName("segmentedBar")
        self.setStyleSheet(
            f"QFrame#segmentedBar {{ background-color: {BG_CONTROL}; "
            f"border: 1px solid {BORDER_CONTROL}; border-radius: 3px; }}"
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        for idx, (label, val) in enumerate(self._items):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setCursor(Qt.PointingHandCursor)
            left_bd = f"border-left: 1px solid {BORDER_CONTROL};" if idx > 0 else "border-left: none;"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: transparent; border: none; {left_bd} "
                f"border-radius: 0px; padding: 3px 9px; color: {TEXT_SECONDARY}; font-size: 11px; font-weight: normal; }}"
                f"QPushButton:hover {{ background-color: {BG_CONTROL_HOVER}; color: {TEXT_PRIMARY}; }}"
                f"QPushButton:checked {{ background-color: {BG_CONTROL_ACTIVE}; color: #ffffff; font-weight: bold; }}"
            )
            btn.clicked.connect(lambda _=False, v=val: self._on_clicked(v))
            row.addWidget(btn)
            self.buttons[val] = btn

        self._sync_checked()

    def _on_clicked(self, val: str) -> None:
        if val == self._value:
            self._sync_checked()
            return
        self._value = val
        self._sync_checked()
        self.valueChanged.emit(val)

    def _sync_checked(self) -> None:
        for val, btn in self.buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(val == self._value)

    def current_value(self) -> str:
        return self._value

    def set_value(self, value: str, emit: bool = False) -> None:
        if value not in self.buttons:
            return
        changed = value != self._value
        self._value = value
        self._sync_checked()
        if emit and changed:
            self.valueChanged.emit(value)

    def set_labels(self, labels: dict[str, str]) -> None:
        """Update button display texts by item value without emitting signals."""
        for val, text in labels.items():
            btn = self.buttons.get(val)
            if btn is not None:
                btn.setText(str(text))


class _FilmstripTile(QFrame):
    """Individual thumbnail tile inside FilmstripBarWidget."""

    clicked = pyqtSignal(int)

    def __init__(self, frame_idx: int, modified: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.frame_idx = int(frame_idx)
        self._modified = bool(modified)
        self._selected = False
        self.setFixedSize(80, 68)
        self.setCursor(Qt.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 2)
        lay.setSpacing(2)

        self._lbl_thumb = QLabel()
        self._lbl_thumb.setFixedSize(72, 46)
        self._lbl_thumb.setAlignment(Qt.AlignCenter)
        self._lbl_thumb.setStyleSheet("background-color: #161616; border: none; color: #5c5c5c; font-size: 10px;")
        self._lbl_thumb.setText(f"F{frame_idx}")
        lay.addWidget(self._lbl_thumb, alignment=Qt.AlignHCenter)

        self._lbl_cap = QLabel()
        self._lbl_cap.setAlignment(Qt.AlignCenter)
        self._lbl_cap.setFont(QFont(MONO_FONT, 8))
        lay.addWidget(self._lbl_cap)

        self._apply_style()

    def set_thumbnail(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        scaled = pixmap.scaled(72, 46, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._lbl_thumb.setPixmap(scaled)

    def set_modified(self, modified: bool) -> None:
        self._modified = bool(modified)
        self._apply_style()

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._apply_style()

    def _apply_style(self) -> None:
        cap = f"F{self.frame_idx} •" if self._modified else f"F{self.frame_idx}"
        self._lbl_cap.setText(cap)
        if self._selected:
            self.setStyleSheet(
                "QFrame { background-color: #2c2c2c; border: 1px solid #e0e0e0; border-radius: 3px; }"
            )
            self._lbl_cap.setStyleSheet("color: #ffffff; border: none; background: transparent; font-weight: bold;")
        else:
            self.setStyleSheet(
                "QFrame { background-color: #1b1b1b; border: 1px solid #333333; border-radius: 3px; }"
                "QFrame:hover { border-color: #6a6a6a; background-color: #232323; }"
            )
            self._lbl_cap.setStyleSheet(f"color: {TEXT_SECONDARY}; border: none; background: transparent;")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.frame_idx)
            event.accept()
            return
        super().mousePressEvent(event)


class FilmstripBarWidget(QFrame):
    """Slim horizontal scrollable thumbnail strip for Tab 2 frame switching."""

    frameSelected = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("filmstripBar")
        self.setFixedHeight(84)
        self.setStyleSheet(
            f"QFrame#filmstripBar {{ background-color: {BG_PANEL}; border-top: 1px solid {BORDER_HAIRLINE}; }}"
        )
        self._tiles: dict[int, _FilmstripTile] = {}
        self._thumbs: dict[int, QPixmap] = {}
        self._selected_idx: Optional[int] = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setStyleSheet("background: transparent;")

        self._strip_host = QWidget()
        self._strip_host.setStyleSheet("background: transparent;")
        self._strip_lay = QHBoxLayout(self._strip_host)
        self._strip_lay.setContentsMargins(0, 0, 0, 0)
        self._strip_lay.setSpacing(6)
        self._strip_lay.addStretch(1)

        self._scroll.setWidget(self._strip_host)
        outer.addWidget(self._scroll)

    def set_frames(
        self,
        frame_ids: list[int],
        selected_idx: Optional[int],
        modified_map: Optional[dict[int, bool]] = None,
    ) -> None:
        ids = [int(i) for i in frame_ids]
        mods = modified_map or {}
        if list(self._tiles.keys()) == ids:
            for fid, tile in self._tiles.items():
                tile.set_modified(bool(mods.get(fid, False)))
                tile.set_selected(fid == selected_idx)
            self._selected_idx = selected_idx
            return

        while self._strip_lay.count() > 0:
            item = self._strip_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._tiles.clear()

        for fid in ids:
            tile = _FilmstripTile(fid, modified=bool(mods.get(fid, False)), parent=self._strip_host)
            if fid in self._thumbs:
                tile.set_thumbnail(self._thumbs[fid])
            tile.set_selected(fid == selected_idx)
            tile.clicked.connect(self.frameSelected.emit)
            self._tiles[fid] = tile
            self._strip_lay.addWidget(tile)

        self._strip_lay.addStretch(1)
        self._selected_idx = selected_idx

    def set_frame_thumbnail(self, frame_idx: int, pixmap: QPixmap) -> None:
        fid = int(frame_idx)
        if pixmap.isNull():
            return
        self._thumbs[fid] = pixmap.scaled(72, 46, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        tile = self._tiles.get(fid)
        if tile is not None:
            tile.set_thumbnail(self._thumbs[fid])

    def set_frame_modified(self, frame_idx: int, modified: bool) -> None:
        tile = self._tiles.get(int(frame_idx))
        if tile is not None:
            tile.set_modified(modified)

    def set_selected(self, frame_idx: Optional[int]) -> None:
        self._selected_idx = int(frame_idx) if frame_idx is not None else None
        for fid, tile in self._tiles.items():
            tile.set_selected(fid == self._selected_idx)

    def clear(self) -> None:
        self._thumbs.clear()
        self.set_frames([], None)


class CompactLogMirrorWidget(QFrame):
    """Compact status line and word-wrapped log mirror for Tab 2 Pro Lab right rail."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("compactLogMirror")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumWidth(0)
        self.setStyleSheet(
            f"QFrame#compactLogMirror {{ background-color: transparent; border-top: 1px solid {BORDER_HAIRLINE}; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(4)

        self._lbl_hdr = QLabel(tr("common.log_mirror_title"))
        self._lbl_hdr.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; font-weight: bold; border: none;")
        lay.addWidget(self._lbl_hdr)

        self._is_default_status = True
        self.lbl_status = ElidedLabel(tr("common.idle"))
        self.lbl_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; border: none;")
        lay.addWidget(self.lbl_status)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log_box.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.log_box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log_box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.log_box.setMinimumWidth(0)
        self.log_box.setMinimumHeight(70)
        self.log_box.setFont(QFont(MONO_FONT, 9))
        self.log_box.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {BG_INPUT}; border: 1px solid {BORDER_HAIRLINE}; "
            f"border-radius: 3px; color: #b4b4b4; padding: 3px; }}"
        )
        lay.addWidget(self.log_box, stretch=1)

    def set_status(self, msg: str) -> None:
        self._is_default_status = False
        self.lbl_status.setText(str(msg or ""))

    def retranslate_ui(self) -> None:
        self._lbl_hdr.setText(tr("common.log_mirror_title"))
        if self._is_default_status:
            self.lbl_status.setText(tr("common.idle"))

    def append_log(self, msg: str) -> None:
        self.log_box.appendPlainText(str(msg or ""))

    def set_log_lines(self, lines: list[str]) -> None:
        self.log_box.setPlainText("\n".join(str(line) for line in lines))
        sb = self.log_box.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())
