# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive 2D flatbed TPU preview canvas & holder presets for Epson Perfection V-Series."""
from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QScrollArea, QSizePolicy, QWidget

from ..models import FrameBox
from .holder_presets import build_epson_holder_preset
from .theme import MONO_FONT, UI_FONT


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
        self.bed_height_mm: float = 246.0
        self._area_label: str = "Epson TPU 평판 영역"
        self._sub_rect_mm: Optional[tuple[float, float]] = None
        self._optics_badge_text: str = ""
        self._optics_badge_accent: str = "#38bdf8"
        self._landscape: bool = True
        self._raw_u8: Optional[np.ndarray] = None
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

    def is_landscape(self) -> bool:
        return self._landscape

    def set_landscape(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self._landscape:
            return
        self._landscape = val
        self._rebuild_pixmap()
        self._update_zoom_size()
        self.update()

    def _rebuild_pixmap(self) -> None:
        if self._raw_u8 is None or self._raw_u8.size == 0:
            self._pixmap = None
            return
        disp = np.rot90(self._raw_u8, k=1) if self._landscape else self._raw_u8
        img = np.ascontiguousarray(disp, dtype=np.uint8)
        h, w, c = img.shape
        qimg = QImage(img.data, w, h, w * c, QImage.Format_RGB888).copy()
        self._pixmap = QPixmap.fromImage(qimg)

    def set_bed_image(
        self,
        rgb_u8: Optional[np.ndarray],
        bed_width_mm: float = 149.0,
        bed_height_mm: float = 246.0,
    ) -> None:
        self.bed_width_mm = max(20.0, float(bed_width_mm))
        self.bed_height_mm = max(20.0, float(bed_height_mm))
        if rgb_u8 is None or rgb_u8.size == 0:
            self._raw_u8 = None
        else:
            self._raw_u8 = np.ascontiguousarray(rgb_u8, dtype=np.uint8)
        self._rebuild_pixmap()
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

    def set_optics_badge(self, text: str, accent: str = "#38bdf8") -> None:
        self._optics_badge_text = str(text or "").strip()
        self._optics_badge_accent = str(accent or "#38bdf8").strip() or "#38bdf8"
        self.update()

    def set_bed_area(
        self, area_label: str, w_mm: float, h_mm: float, sub_rect_mm: Optional[tuple[float, float]] = None
    ) -> None:
        self._area_label = str(area_label or "Epson TPU 평판 영역").strip() or "Epson TPU 평판 영역"
        self.bed_width_mm, self.bed_height_mm = max(20.0, float(w_mm)), max(20.0, float(h_mm))
        self._sub_rect_mm = (
            (float(sub_rect_mm[0]), float(sub_rect_mm[1]))
            if sub_rect_mm is not None and len(sub_rect_mm) == 2 and sub_rect_mm[0] > 0 and sub_rect_mm[1] > 0
            else None
        )
        self._update_zoom_size()
        self.update()

    def select_frame(self, idx: int) -> None:
        if -1 <= idx < len(self.frames):
            self.selected_idx = idx
            self.update()
            self.frameSelected.emit(idx)

    def zoom_level(self) -> float:
        return self._zoom

    def _disp_dims_mm(self) -> tuple[float, float]:
        if self._landscape:
            return self.bed_height_mm, self.bed_width_mm
        return self.bed_width_mm, self.bed_height_mm

    def _update_zoom_size(self) -> None:
        if self._zoom <= 1.001:
            self.setMinimumSize(320, 320)
            if self.parentWidget() is not None:
                self.resize(self.parentWidget().size())
        else:
            vp = self.parentWidget().size() if self.parentWidget() is not None else None
            vp_w = max(320, vp.width()) if vp is not None else 560
            vp_h = max(320, vp.height()) if vp is not None else 560
            base_w = max(320, int(round(vp_w * self._zoom)))
            base_h = max(320, int(round(vp_h * self._zoom)))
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

    def _find_scroll_area(self) -> Optional[QScrollArea]:
        w = self.parentWidget()
        for _ in range(4):
            if w is None:
                return None
            if isinstance(w, QScrollArea):
                return w
            w = w.parentWidget()
        return None

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y()
            if delta == 0:
                event.accept()
                return
            old_z = self._zoom
            factor = 1.15 if delta > 0 else (1.0 / 1.15)
            new_z = max(1.0, min(6.0, old_z * factor))
            if abs(new_z - old_z) < 1e-4:
                event.accept()
                return
            scroll = self._find_scroll_area()
            rel_x = event.pos().x() / max(1.0, float(self.width()))
            rel_y = event.pos().y() / max(1.0, float(self.height()))
            vp_pos = self.mapTo(scroll.viewport(), event.pos()) if scroll is not None else None
            self.set_zoom(new_z)
            if scroll is not None and vp_pos is not None:
                scroll.horizontalScrollBar().setValue(int(round(rel_x * self.width() - vp_pos.x())))
                scroll.verticalScrollBar().setValue(int(round(rel_y * self.height() - vp_pos.y())))
            event.accept()
            return
        super().wheelEvent(event)

    def _bed_rect(self) -> QRectF:
        margin_l, margin_t, margin_r, margin_b = 36.0, 24.0, 16.0, 14.0
        avail_w = max(80.0, self.width() - margin_l - margin_r)
        avail_h = max(80.0, self.height() - margin_t - margin_b)
        dw, dh = self._disp_dims_mm()
        scale = min(avail_w / max(1.0, dw), avail_h / max(1.0, dh))
        bw = dw * scale
        bh = dh * scale
        x0 = margin_l + (avail_w - bw) * 0.5
        y0 = margin_t + (avail_h - bh) * 0.5
        return QRectF(x0, y0, bw, bh)

    def _box_to_rect(self, box: FrameBox, bed: QRectF) -> QRectF:
        dw, dh = self._disp_dims_mm()
        su = bed.width() / max(1.0, dw)
        sv = bed.height() / max(1.0, dh)
        if self._landscape:
            u0 = box.y_mm
            du = box.h_mm
            v0 = self.bed_width_mm - (box.x_mm + box.w_mm)
            dv = box.w_mm
            return QRectF(bed.left() + u0 * su, bed.top() + v0 * sv, du * su, dv * sv)
        return QRectF(bed.left() + box.x_mm * su, bed.top() + box.y_mm * sv, box.w_mm * su, box.h_mm * sv)

    def _px_to_mm(self, pt: QPointF, bed: QRectF) -> QPointF:
        dw, dh = self._disp_dims_mm()
        u_mm = (pt.x() - bed.left()) * dw / max(1.0, bed.width())
        v_mm = (pt.y() - bed.top()) * dh / max(1.0, bed.height())
        if self._landscape:
            x_mm = self.bed_width_mm - v_mm
            y_mm = u_mm
        else:
            x_mm = u_mm
            y_mm = v_mm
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
                f"{self._area_label} ({self.bed_width_mm:.1f} × {self.bed_height_mm:.1f} mm)\n"
                "‘평판 전체 프리뷰 스캔’을 실행하거나 홀더 프리셋을 선택하세요.\n"
                "(빈 영역을 드래그해 새 프레임을 직접 추가할 수 있습니다.)",
            )

        p.setPen(QPen(QColor("#334155"), 1.2))
        p.drawRect(bed)

        if self._sub_rect_mm is not None:
            sw, sh = self._sub_rect_mm
            if sw < self.bed_width_mm - 0.5 or sh < self.bed_height_mm - 0.5:
                cw, ch = min(sw, self.bed_width_mm), min(sh, self.bed_height_mm)
                sx, sy = (self.bed_width_mm - cw) * 0.5, (self.bed_height_mm - ch) * 0.5
                sub_r = self._box_to_rect(FrameBox(0, sx, sy, cw, ch), bed)
                p.setPen(QPen(QColor(56, 189, 248, 135), 1.2, Qt.DashLine))
                p.drawRect(sub_r)
                p.setFont(QFont(MONO_FONT, 7))
                p.setPen(QColor(125, 211, 252, 190))
                p.drawText(sub_r.adjusted(5, 3, -4, -3), Qt.AlignLeft | Qt.AlignBottom, f"TPU1 {cw:.0f}×{ch:.0f} mm")

        p.setFont(QFont(MONO_FONT, 8))
        p.setPen(QColor("#94a3b8"))
        dw, dh = self._disp_dims_mm()
        for mm in range(0, int(dw) + 1, 20):
            rx = bed.left() + mm * bed.width() / max(1.0, dw)
            p.drawLine(QPointF(rx, bed.top() - 4), QPointF(rx, bed.top()))
            p.drawText(QRectF(rx - 14, bed.top() - 18, 28, 14), Qt.AlignCenter, str(mm))
        for mm in range(0, int(dh) + 1, 20):
            ry = bed.top() + mm * bed.height() / max(1.0, dh)
            p.drawLine(QPointF(bed.left() - 4, ry), QPointF(bed.left(), ry))
            p.drawText(QRectF(bed.left() - 34, ry - 7, 28, 14), Qt.AlignRight | Qt.AlignVCenter, str(mm))

        for idx, box in enumerate(self.frames):
            rect = self._box_to_rect(box, bed)
            is_sel = idx == self.selected_idx
            border_col = QColor("#64748b") if not box.enabled else (QColor("#38bdf8") if is_sel else QColor("#22c55e"))
            pen = QPen(border_col, 2.2 if is_sel else 1.5)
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
            p.setPen(QPen(QColor("#facc15"), 1.6, Qt.DashLine))
            p.drawRect(self._box_to_rect(FrameBox(0, x0, y0, max(0.5, x1 - x0), max(0.5, y1 - y0)), bed))

        if self._optics_badge_text:
            p.setFont(QFont(UI_FONT, 8, QFont.DemiBold))
            fm = QFontMetricsF(p.font())
            pw = min(max(40.0, bed.width() - 16.0), fm.horizontalAdvance(self._optics_badge_text) + 28.0)
            ph = max(20.0, fm.height() + 6.0)
            pill = QRectF(bed.right() - pw - 8.0, bed.top() + 8.0, pw, ph)
            acc = QColor(self._optics_badge_accent)
            acc = acc if acc.isValid() else QColor("#38bdf8")
            p.setBrush(QColor(15, 23, 42, 215))
            p.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), 195), 1.1))
            p.drawRoundedRect(pill, ph * 0.5, ph * 0.5)
            p.setBrush(acc)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(pill.left() + 10.0, pill.center().y()), 3.2, 3.2)
            p.setBrush(Qt.NoBrush)
            p.setPen(QColor("#f8fafc"))
            txt = fm.elidedText(self._optics_badge_text, Qt.ElideRight, max(12.0, pw - 26.0))
            p.drawText(pill.adjusted(18.0, 0.0, -8.0, 0.0), Qt.AlignVCenter | Qt.AlignLeft, txt)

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
            dw, dh = self._disp_dims_mm()
            du_mm = (pos.x() - self._drag_start_px.x()) * dw / max(1.0, bed.width())
            dv_mm = (pos.y() - self._drag_start_px.y()) * dh / max(1.0, bed.height())
            dx_mm = -dv_mm if self._landscape else du_mm
            dy_mm = du_mm if self._landscape else dv_mm
            orig = self._drag_orig_box
            box = self.frames[self.selected_idx]
            min_sz = self._MIN_SIZE_MM

            if self._drag_mode == "move":
                box.x_mm = round(max(0.0, min(self.bed_width_mm - orig.w_mm, orig.x_mm + dx_mm)), 2)
                box.y_mm = round(max(0.0, min(self.bed_height_mm - orig.h_mm, orig.y_mm + dy_mm)), 2)
            else:
                left, right = orig.x_mm, orig.x_mm + orig.w_mm
                top, bottom = orig.y_mm, orig.y_mm + orig.h_mm
                scr_l = "left" in self._drag_mode or self._drag_mode in ("tl", "bl")
                scr_r = "right" in self._drag_mode or self._drag_mode in ("tr", "br")
                scr_t = "top" in self._drag_mode or self._drag_mode in ("tl", "tr")
                scr_b = "bottom" in self._drag_mode or self._drag_mode in ("bl", "br")
                if self._landscape:
                    adj_l, adj_r, adj_t, adj_b = scr_b, scr_t, scr_l, scr_r
                else:
                    adj_l, adj_r, adj_t, adj_b = scr_l, scr_r, scr_t, scr_b
                if adj_l:
                    left = max(0.0, min(right - min_sz, orig.x_mm + dx_mm))
                if adj_r:
                    right = min(self.bed_width_mm, max(left + min_sz, orig.x_mm + orig.w_mm + dx_mm))
                if adj_t:
                    top = max(0.0, min(bottom - min_sz, orig.y_mm + dy_mm))
                if adj_b:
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
