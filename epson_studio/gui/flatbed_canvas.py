# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive 2D flatbed TPU preview canvas & holder presets for Epson Perfection V-Series."""
from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QSizePolicy, QWidget

from ..models import FrameBox
from .theme import MONO_FONT, UI_FONT


def build_epson_holder_preset(
    preset_key: str,
    bed_w_mm: float = 149.0,
    bed_h_mm: float = 247.0,
) -> list[FrameBox]:
    """Generate 2D FrameBox layouts for Epson Perfection V700/V850 film holders."""
    key = str(preset_key).strip().lower()
    bw = max(40.0, float(bed_w_mm))
    bh = max(40.0, float(bed_h_mm))
    boxes: list[FrameBox] = []

    def _add_grid(cols: int, rows: int, fw: float, fh: float, x0: float, y0: float, dx: float, dy: float) -> None:
        idx = 1
        for c in range(cols):
            for r in range(rows):
                bx = x0 + c * dx
                by = y0 + r * dy
                w_fit = min(fw, bw - bx)
                h_fit = min(fh, bh - by)
                if w_fit >= 8.0 and h_fit >= 8.0:
                    boxes.append(
                        FrameBox(
                            index=idx,
                            x_mm=round(bx, 2),
                            y_mm=round(by, 2),
                            w_mm=round(w_fit, 2),
                            h_mm=round(h_fit, 2),
                            enabled=True,
                        )
                    )
                    idx += 1

    if key == "v700_35mm_12":
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    elif key == "v700_120_6x6":
        _add_grid(cols=2, rows=3, fw=56.0, fh=56.0, x0=12.0, y0=16.0, dx=66.0, dy=72.0)
    elif key == "v700_120_6x7":
        _add_grid(cols=1, rows=3, fw=56.0, fh=70.0, x0=46.0, y0=12.0, dx=66.0, dy=78.0)
    elif key == "v700_4x5_2":
        _add_grid(cols=1, rows=2, fw=100.0, fh=118.0, x0=24.0, y0=5.0, dx=110.0, dy=120.0)
    elif key == "v700_slide_12":
        _add_grid(cols=3, rows=4, fw=36.0, fh=24.0, x0=14.0, y0=20.0, dx=42.0, dy=54.0)
    else:
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    return boxes


class FlatbedCanvasWidget(QWidget):
    """2D flatbed TPU preview canvas supporting drag, 8-handle resize, and rubber-band frame creation."""

    frameSelected = pyqtSignal(int)
    frameDoubleClicked = pyqtSignal(int)
    framesChanged = pyqtSignal()
    deleteRequested = pyqtSignal()
    zoomChanged = pyqtSignal(float)

    _HANDLE_PX = 8.0
    _MIN_SIZE_MM = 8.0

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(320, 320)

        self.bed_width_mm: float = 149.0
        self.bed_height_mm: float = 247.0
        self._pixmap: Optional[QPixmap] = None
        self.frames: list[FrameBox] = []
        self.selected_idx: int = -1
        self._frame_annotations: dict[int, str] = {}

        self._zoom: float = 1.0
        self._drag_mode: Optional[str] = None
        self._drag_start_px = QPointF()
        self._drag_orig_box: Optional[FrameBox] = None
        self._new_box_anchor_mm: Optional[QPointF] = None
        self._new_box_curr_mm: Optional[QPointF] = None

    def set_bed_image(
        self,
        rgb_u8: Optional[np.ndarray],
        bed_width_mm: float = 149.0,
        bed_height_mm: float = 247.0,
    ) -> None:
        self.bed_width_mm = max(20.0, float(bed_width_mm))
        self.bed_height_mm = max(20.0, float(bed_height_mm))
        if rgb_u8 is None or rgb_u8.size == 0:
            self._pixmap = None
        else:
            img = np.ascontiguousarray(rgb_u8, dtype=np.uint8)
            h, w, c = img.shape
            qimg = QImage(img.data, w, h, w * c, QImage.Format_RGB888).copy()
            self._pixmap = QPixmap.fromImage(qimg)
        self._update_zoom_size()
        self.update()

    def set_frames(self, frames: list[FrameBox], select_idx: int = -1) -> None:
        self.frames = list(frames)
        if 0 <= select_idx < len(self.frames):
            self.selected_idx = select_idx
        elif self.frames:
            self.selected_idx = min(max(0, self.selected_idx), len(self.frames) - 1)
        else:
            self.selected_idx = -1
        self.update()
        self.framesChanged.emit()
        self.frameSelected.emit(self.selected_idx)

    def set_frame_annotations(self, annotations: dict[int, str]) -> None:
        self._frame_annotations = dict(annotations or {})
        self.update()

    def select_frame(self, idx: int) -> None:
        if -1 <= idx < len(self.frames):
            self.selected_idx = idx
            self.update()
            self.frameSelected.emit(idx)

    def zoom_level(self) -> float:
        return self._zoom

    def _update_zoom_size(self) -> None:
        if self._zoom <= 1.001:
            self.setMinimumSize(320, 320)
            if self.parentWidget() is not None:
                self.resize(self.parentWidget().size())
        else:
            base_h = max(320, int(round(560 * self._zoom)))
            base_w = max(320, int(round(base_h * (self.bed_width_mm / max(1.0, self.bed_height_mm)))))
            self.setMinimumSize(base_w, base_h)
            self.resize(base_w, base_h)

    def set_zoom(self, zoom: float) -> None:
        new_z = max(1.0, min(6.0, float(zoom)))
        if abs(new_z - self._zoom) < 1e-4:
            return
        self._zoom = new_z
        self._update_zoom_size()
        self.update()
        self.zoomChanged.emit(self._zoom)

    def _bed_rect(self) -> QRectF:
        margin_l, margin_t, margin_r, margin_b = 32.0, 24.0, 16.0, 14.0
        avail_w = max(80.0, self.width() - margin_l - margin_r)
        avail_h = max(80.0, self.height() - margin_t - margin_b)
        scale = min(avail_w / max(1.0, self.bed_width_mm), avail_h / max(1.0, self.bed_height_mm))
        bw = self.bed_width_mm * scale
        bh = self.bed_height_mm * scale
        x0 = margin_l + (avail_w - bw) * 0.5
        y0 = margin_t + (avail_h - bh) * 0.5
        return QRectF(x0, y0, bw, bh)

    def _box_to_rect(self, box: FrameBox, bed: QRectF) -> QRectF:
        sx = bed.width() / max(1.0, self.bed_width_mm)
        sy = bed.height() / max(1.0, self.bed_height_mm)
        return QRectF(bed.left() + box.x_mm * sx, bed.top() + box.y_mm * sy, box.w_mm * sx, box.h_mm * sy)

    def _px_to_mm(self, pt: QPointF, bed: QRectF) -> QPointF:
        x_mm = (pt.x() - bed.left()) * self.bed_width_mm / max(1.0, bed.width())
        y_mm = (pt.y() - bed.top()) * self.bed_height_mm / max(1.0, bed.height())
        return QPointF(max(0.0, min(self.bed_width_mm, x_mm)), max(0.0, min(self.bed_height_mm, y_mm)))

    def _hit_test(self, pos: QPointF) -> tuple[int, Optional[str]]:
        bed = self._bed_rect()
        h = self._HANDLE_PX
        order = list(range(len(self.frames)))
        if 0 <= self.selected_idx < len(self.frames):
            order.remove(self.selected_idx)
            order.append(self.selected_idx)

        for idx in reversed(order):
            rect = self._box_to_rect(self.frames[idx], bed)
            if not rect.adjusted(-h, -h, h, h).contains(pos):
                continue
            on_l = abs(pos.x() - rect.left()) <= h
            on_r = abs(pos.x() - rect.right()) <= h
            on_t = abs(pos.y() - rect.top()) <= h
            on_b = abs(pos.y() - rect.bottom()) <= h
            if on_l and on_t:
                return idx, "tl"
            if on_r and on_t:
                return idx, "tr"
            if on_l and on_b:
                return idx, "bl"
            if on_r and on_b:
                return idx, "br"
            if on_l:
                return idx, "left"
            if on_r:
                return idx, "right"
            if on_t:
                return idx, "top"
            if on_b:
                return idx, "bottom"
            if rect.contains(pos):
                return idx, "move"
        return -1, None

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#12151c"))
        bed = self._bed_rect()

        p.fillRect(bed, QColor("#1c212b"))
        if self._pixmap is not None:
            p.drawPixmap(bed.toRect(), self._pixmap)
        else:
            p.setPen(QColor("#64748b"))
            p.setFont(QFont(UI_FONT, 10))
            p.drawText(
                bed,
                Qt.AlignCenter,
                f"Epson TPU 평판 영역 ({self.bed_width_mm:.0f} × {self.bed_height_mm:.0f} mm)\n"
                "‘평판 전체 프리뷰 스캔’을 실행하거나 홀더 프리셋을 선택하세요.\n"
                "(빈 영역을 드래그해 새 프레임을 직접 추가할 수 있습니다.)",
            )

        p.setPen(QPen(QColor("#334155"), 1.2))
        p.drawRect(bed)

        p.setFont(QFont(MONO_FONT, 8))
        p.setPen(QColor("#94a3b8"))
        for mm in range(0, int(self.bed_width_mm) + 1, 20):
            rx = bed.left() + mm * bed.width() / max(1.0, self.bed_width_mm)
            p.drawLine(QPointF(rx, bed.top() - 4), QPointF(rx, bed.top()))
            p.drawText(QRectF(rx - 14, bed.top() - 18, 28, 14), Qt.AlignCenter, str(mm))
        for mm in range(0, int(self.bed_height_mm) + 1, 20):
            ry = bed.top() + mm * bed.height() / max(1.0, self.bed_height_mm)
            p.drawLine(QPointF(bed.left() - 4, ry), QPointF(bed.left(), ry))
            p.drawText(QRectF(2, ry - 7, 26, 14), Qt.AlignRight | Qt.AlignVCenter, str(mm))

        for idx, box in enumerate(self.frames):
            rect = self._box_to_rect(box, bed)
            is_sel = idx == self.selected_idx
            border_col = QColor("#64748b") if not box.enabled else (QColor("#38bdf8") if is_sel else QColor("#22c55e"))
            fill_col = (
                QColor(100, 116, 139, 32)
                if not box.enabled
                else (QColor(56, 189, 248, 42) if is_sel else QColor(34, 197, 94, 28))
            )
            p.fillRect(rect, fill_col)
            pen = QPen(border_col, 2.0 if is_sel else 1.4)
            if not box.enabled:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawRect(rect)

            tag = self._frame_annotations.get(box.index, box.label())
            p.setFont(QFont(MONO_FONT, 8, QFont.Bold))
            fm = QFontMetricsF(p.font())
            tw = fm.horizontalAdvance(tag) + 8
            lbl_rect = QRectF(rect.left() + 2, rect.top() + 2, min(tw, max(24.0, rect.width() - 4)), 16)
            p.fillRect(lbl_rect, QColor(15, 23, 42, 190))
            p.setPen(QColor("#f8fafc") if box.enabled else QColor("#94a3b8"))
            p.drawText(lbl_rect.adjusted(3, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, tag)

        if self._drag_mode == "new" and self._new_box_anchor_mm and self._new_box_curr_mm:
            x0 = min(self._new_box_anchor_mm.x(), self._new_box_curr_mm.x())
            x1 = max(self._new_box_anchor_mm.x(), self._new_box_curr_mm.x())
            y0 = min(self._new_box_anchor_mm.y(), self._new_box_curr_mm.y())
            y1 = max(self._new_box_anchor_mm.y(), self._new_box_curr_mm.y())
            sx = bed.width() / max(1.0, self.bed_width_mm)
            sy = bed.height() / max(1.0, self.bed_height_mm)
            p.setPen(QPen(QColor("#facc15"), 1.6, Qt.DashLine))
            p.drawRect(QRectF(bed.left() + x0 * sx, bed.top() + y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy))

    def mousePressEvent(self, event) -> None:
        pos = QPointF(event.pos())
        idx, mode = self._hit_test(pos)
        if event.button() == Qt.RightButton:
            if idx >= 0:
                self.frames[idx].enabled = not self.frames[idx].enabled
                self.select_frame(idx)
                self.framesChanged.emit()
                self.update()
            return
        if event.button() == Qt.LeftButton:
            if idx >= 0 and mode is not None:
                self.select_frame(idx)
                self._drag_mode = mode
                self._drag_start_px = pos
                o = self.frames[idx]
                self._drag_orig_box = FrameBox(o.index, o.x_mm, o.y_mm, o.w_mm, o.h_mm, o.enabled)
            else:
                bed = self._bed_rect()
                if bed.contains(pos):
                    self._drag_mode = "new"
                    mm_pt = self._px_to_mm(pos, bed)
                    self._new_box_anchor_mm = mm_pt
                    self._new_box_curr_mm = mm_pt

    def mouseMoveEvent(self, event) -> None:
        pos = QPointF(event.pos())
        bed = self._bed_rect()
        if self._drag_mode == "new" and self._new_box_anchor_mm is not None:
            self._new_box_curr_mm = self._px_to_mm(pos, bed)
            self.update()
            return
        if self._drag_mode and self._drag_orig_box and 0 <= self.selected_idx < len(self.frames):
            dx_mm = (pos.x() - self._drag_start_px.x()) * self.bed_width_mm / max(1.0, bed.width())
            dy_mm = (pos.y() - self._drag_start_px.y()) * self.bed_height_mm / max(1.0, bed.height())
            orig = self._drag_orig_box
            box = self.frames[self.selected_idx]
            min_sz = self._MIN_SIZE_MM

            if self._drag_mode == "move":
                box.x_mm = round(max(0.0, min(self.bed_width_mm - orig.w_mm, orig.x_mm + dx_mm)), 2)
                box.y_mm = round(max(0.0, min(self.bed_height_mm - orig.h_mm, orig.y_mm + dy_mm)), 2)
            else:
                left, right = orig.x_mm, orig.x_mm + orig.w_mm
                top, bottom = orig.y_mm, orig.y_mm + orig.h_mm
                if "left" in self._drag_mode or self._drag_mode in ("tl", "bl"):
                    left = max(0.0, min(right - min_sz, orig.x_mm + dx_mm))
                if "right" in self._drag_mode or self._drag_mode in ("tr", "br"):
                    right = min(self.bed_width_mm, max(left + min_sz, orig.x_mm + orig.w_mm + dx_mm))
                if "top" in self._drag_mode or self._drag_mode in ("tl", "tr"):
                    top = max(0.0, min(bottom - min_sz, orig.y_mm + dy_mm))
                if "bottom" in self._drag_mode or self._drag_mode in ("bl", "br"):
                    bottom = min(self.bed_height_mm, max(top + min_sz, orig.y_mm + orig.h_mm + dy_mm))
                box.x_mm = round(left, 2)
                box.w_mm = round(right - left, 2)
                box.y_mm = round(top, 2)
                box.h_mm = round(bottom - top, 2)
            self.update()
            return

        _, hover_mode = self._hit_test(pos)
        cursor_map = {
            "move": Qt.SizeAllCursor,
            "left": Qt.SizeHorCursor,
            "right": Qt.SizeHorCursor,
            "top": Qt.SizeVerCursor,
            "bottom": Qt.SizeVerCursor,
            "tl": Qt.SizeFDiagCursor,
            "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor,
            "bl": Qt.SizeBDiagCursor,
        }
        self.setCursor(cursor_map.get(hover_mode, Qt.CrossCursor if bed.contains(pos) else Qt.ArrowCursor))

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_mode == "new" and self._new_box_anchor_mm and self._new_box_curr_mm:
            x0 = min(self._new_box_anchor_mm.x(), self._new_box_curr_mm.x())
            x1 = max(self._new_box_anchor_mm.x(), self._new_box_curr_mm.x())
            y0 = min(self._new_box_anchor_mm.y(), self._new_box_curr_mm.y())
            y1 = max(self._new_box_anchor_mm.y(), self._new_box_curr_mm.y())
            if (x1 - x0) >= self._MIN_SIZE_MM and (y1 - y0) >= self._MIN_SIZE_MM:
                next_idx = max((f.index for f in self.frames), default=0) + 1
                self.frames.append(
                    FrameBox(next_idx, round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2), True)
                )
                self.selected_idx = len(self.frames) - 1
                self.framesChanged.emit()
                self.frameSelected.emit(self.selected_idx)
        elif self._drag_mode and self._drag_orig_box:
            self.framesChanged.emit()
        self._drag_mode = None
        self._drag_orig_box = None
        self._new_box_anchor_mm = None
        self._new_box_curr_mm = None
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        idx, _ = self._hit_test(QPointF(event.pos()))
        if idx >= 0:
            self.select_frame(idx)
            self.frameDoubleClicked.emit(idx)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_idx >= 0:
            self.deleteRequested.emit()
            return
        super().keyPressEvent(event)
