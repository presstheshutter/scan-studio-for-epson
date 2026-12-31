# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 2 develop preview canvas: zoom/pan, straighten, Split-Wipe, Hold-BEFORE, clipping & RGB HUD."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from ..i18n import tr
from .theme import BG_CANVAS, MONO_FONT, TEXT_SECONDARY, UI_FONT

_MIN_DRAG_PX = 8.0
_SPLIT_HIT_PX = 14.0


def compute_straighten_delta_deg(dx: float, dy: float, max_abs_deg: float = 15.0) -> Optional[float]:
    """Compute signed CW rotation delta (deg) to align a segment horizontally or vertically.

    In screen coordinates (+x right, +y down), returns None if drag length < _MIN_DRAG_PX.
    """
    fx, fy = float(dx), float(dy)
    if math.hypot(fx, fy) < _MIN_DRAG_PX:
        return None
    if abs(fx) >= abs(fy):
        if fx < 0.0:
            fx, fy = -fx, -fy
        delta = -math.degrees(math.atan2(fy, fx))
    else:
        if fy < 0.0:
            fx, fy = -fx, -fy
        delta = math.degrees(math.atan2(fx, fy))
    lim = abs(float(max_abs_deg))
    return round(max(-lim, min(lim, delta)), 1)


def _build_clipping_overlay_pixmap(qimg: Optional[QImage]) -> Optional[QPixmap]:
    """Build an RGBA clipping mask QPixmap (blue shadows <=3, red highlights >=252)."""
    if qimg is None or qimg.isNull():
        return None
    rgb_img = qimg.convertToFormat(QImage.Format_RGB888)
    w, h = rgb_img.width(), rgb_img.height()
    if w <= 0 or h <= 0:
        return None
    bpl = rgb_img.bytesPerLine()
    ptr = rgb_img.bits()
    ptr.setsize(h * bpl)
    buf = np.frombuffer(ptr, dtype=np.uint8).reshape((h, bpl))
    arr = buf[:, : w * 3].reshape((h, w, 3))
    luma = (
        0.299 * arr[..., 0].astype(np.float32)
        + 0.587 * arr[..., 1].astype(np.float32)
        + 0.114 * arr[..., 2].astype(np.float32)
    )
    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    hi = luma >= 252.0
    lo = luma <= 3.0
    overlay[hi] = (235, 75, 75, 180)
    overlay[lo] = (65, 135, 235, 180)
    ov_contig = np.ascontiguousarray(overlay, dtype=np.uint8)
    ov_qimg = QImage(ov_contig.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
    return QPixmap.fromImage(ov_qimg)


class PreviewZoomBar(QWidget):
    """Compact zoom control bar (맞춤 / - / + / 1:1 / %) for Tab 2 DevelopPreviewCanvas."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)

        self.btn_fit = QPushButton(tr("preview.fit"))
        self.btn_fit.setToolTip(tr("preview.fit_tip"))
        self.btn_fit.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self.btn_out = QPushButton("−")
        self.btn_out.setFixedWidth(24)
        self.btn_out.setStyleSheet("padding: 3px 0; font-size: 11px;")
        self.btn_out.setToolTip(tr("preview.zoom_out_tip"))
        self.btn_in = QPushButton("+")
        self.btn_in.setFixedWidth(24)
        self.btn_in.setStyleSheet("padding: 3px 0; font-size: 11px;")
        self.btn_in.setToolTip(tr("preview.zoom_in_tip"))
        self.btn_1to1 = QPushButton("1:1")
        self.btn_1to1.setStyleSheet("padding: 3px 6px; font-size: 11px;")
        self.btn_1to1.setToolTip(tr("preview.one_to_one_tip"))
        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setFixedWidth(40)
        self.lbl_zoom.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_zoom.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-family: '{MONO_FONT}'; font-size: 11px;"
        )

        for w in (self.btn_fit, self.btn_out, self.btn_in, self.btn_1to1, self.lbl_zoom):
            row.addWidget(w)

    def retranslate_ui(self) -> None:
        self.btn_fit.setText(tr("preview.fit"))
        self.btn_fit.setToolTip(tr("preview.fit_tip"))
        self.btn_out.setToolTip(tr("preview.zoom_out_tip"))
        self.btn_in.setToolTip(tr("preview.zoom_in_tip"))
        self.btn_1to1.setToolTip(tr("preview.one_to_one_tip"))

    def set_zoom_label(self, zoom: float) -> None:
        self.lbl_zoom.setText(f"{int(round(float(zoom) * 100.0))}%")


class DevelopPreviewCanvas(QWidget):
    """Aspect-preserving Neutral Grey preview canvas with zoom/pan, straighten, Split-Wipe, Hold-BEFORE, clipping & RGB HUD."""

    straightenAngleChosen = pyqtSignal(float)
    zoomChanged = pyqtSignal(float)

    def __init__(self, placeholder_text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumSize(380, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMouseTracking(True)

        self._pixmap: Optional[QPixmap] = None
        self._display_qimage: Optional[QImage] = None
        self._before_pixmap: Optional[QPixmap] = None
        self._clipping_pixmap: Optional[QPixmap] = None
        self._clipping_dirty: bool = True
        self._last_pix_size: Optional[tuple[int, int]] = None
        self._placeholder_text: str = placeholder_text

        self._straighten_mode: bool = False
        self._drag_start: Optional[QPointF] = None
        self._drag_curr: Optional[QPointF] = None

        self._split_mode: bool = False
        self._split_ratio: float = 0.5
        self._split_dragging: bool = False

        self._hold_before: bool = False
        self._clipping_enabled: bool = False
        self._hover_hud_text: Optional[str] = None

        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(0.0, 0.0)
        self._pan_dragging: bool = False
        self._pan_last_pos: QPointF = QPointF()

    def _sync_cursor(self) -> None:
        if self._straighten_mode:
            self.setCursor(Qt.CrossCursor)
        elif self._split_dragging:
            self.setCursor(Qt.SplitHCursor)
        elif self._pan_dragging:
            self.setCursor(Qt.ClosedHandCursor)
        elif self._zoom > 1.001 and self._pixmap is not None:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    def _reset_zoom_pan(self) -> None:
        changed = abs(self._zoom - 1.0) > 1e-4 or self._pan != QPointF(0.0, 0.0)
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._pan_dragging = False
        self._sync_cursor()
        if changed:
            self.zoomChanged.emit(self._zoom)

    def set_display_image(self, qimg: Optional[QImage]) -> None:
        """Store QImage directly for zero-copy pixel readout HUD and clipping mask."""
        self._display_qimage = qimg if (qimg is not None and not qimg.isNull()) else None
        self._clipping_dirty = True
        if self._clipping_enabled:
            self._ensure_clipping_pixmap()

    def set_pixmap(self, pix: Optional[QPixmap]) -> None:
        if pix is None or pix.isNull():
            self._pixmap = None
            self._display_qimage = None
            self._clipping_pixmap = None
            self._clipping_dirty = True
            self._hover_hud_text = None
            self._last_pix_size = None
            self._reset_zoom_pan()
        else:
            new_sz = (int(pix.width()), int(pix.height()))
            self._pixmap = pix
            self._clipping_dirty = True
            if self._last_pix_size != new_sz:
                self._last_pix_size = new_sz
                self._reset_zoom_pan()
            else:
                self._sync_cursor()
        self.update()

    def set_before_pixmap(self, pix: Optional[QPixmap]) -> None:
        """Set neutral BEFORE preview pixmap used by Split-Wipe and Space-hold comparison."""
        self._before_pixmap = pix if (pix is not None and not pix.isNull()) else None
        if self._split_mode or self._hold_before:
            self.update()

    def is_split_mode(self) -> bool:
        return self._split_mode

    def split_ratio(self) -> float:
        return self._split_ratio

    def set_split_mode(self, enabled: bool) -> None:
        self._split_mode = bool(enabled)
        self._split_dragging = False
        if self._split_mode:
            self._straighten_mode = False
        self._sync_cursor()
        self.update()

    def set_split_ratio(self, ratio: float) -> None:
        self._split_ratio = max(0.05, min(0.95, float(ratio)))
        self.update()

    def is_hold_before(self) -> bool:
        return self._hold_before

    def set_hold_before(self, active: bool) -> None:
        val = bool(active)
        if val != self._hold_before:
            self._hold_before = val
            self.update()

    def is_clipping_overlay(self) -> bool:
        return self._clipping_enabled

    def set_clipping_overlay(self, enabled: bool) -> None:
        self._clipping_enabled = bool(enabled)
        if self._clipping_enabled:
            self._ensure_clipping_pixmap()
        self.update()

    def _ensure_clipping_pixmap(self) -> None:
        if not self._clipping_dirty:
            return
        self._clipping_dirty = False
        qimg = self._display_qimage
        if (qimg is None or qimg.isNull()) and self._pixmap is not None and not self._pixmap.isNull():
            qimg = self._pixmap.toImage()
            self._display_qimage = qimg
        self._clipping_pixmap = _build_clipping_overlay_pixmap(qimg)

    def set_placeholder_text(self, text: str) -> None:
        self._placeholder_text = str(text or "")
        self.update()

    def is_straighten_mode(self) -> bool:
        return self._straighten_mode

    def set_straighten_mode(self, enabled: bool) -> None:
        self._straighten_mode = bool(enabled)
        self._drag_start = None
        self._drag_curr = None
        self._pan_dragging = False
        self._split_dragging = False
        self._sync_cursor()
        self.update()

    def zoom_level(self) -> float:
        return self._zoom

    def set_zoom_fit(self) -> None:
        self._reset_zoom_pan()
        self.update()

    def set_zoom_one_to_one(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        pad = 8.0
        avail_w = max(1.0, float(self.width()) - 2.0 * pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * pad)
        pw, ph = max(1.0, float(self._pixmap.width())), max(1.0, float(self._pixmap.height()))
        fit_scale = min(avail_w / pw, avail_h / ph)
        target = max(1.0, min(8.0, 1.0 / max(1e-4, fit_scale)))
        self._zoom = target
        self._pan = QPointF(0.0, 0.0)
        self._sync_cursor()
        self.zoomChanged.emit(self._zoom)
        self.update()

    def _clamp_pan(self, pan: QPointF, dw: float, dh: float) -> QPointF:
        avail_w = max(1.0, float(self.width()) - 16.0)
        avail_h = max(1.0, float(self.height()) - 16.0)
        max_x = max(0.0, (dw - avail_w) * 0.5 + 40.0)
        max_y = max(0.0, (dh - avail_h) * 0.5 + 40.0)
        return QPointF(max(-max_x, min(max_x, pan.x())), max(-max_y, min(max_y, pan.y())))

    def _resolve_zoom_anchor_vp(self, anchor_viewport_pos: Optional[QPointF]) -> Optional[QPointF]:
        rect = QRectF(self.rect())
        if anchor_viewport_pos is not None:
            pt = QPointF(anchor_viewport_pos)
            return pt if rect.contains(pt) else None
        if self.isVisible() and self.underMouse():
            local = QPointF(self.mapFromGlobal(QCursor.pos()))
            return local if rect.contains(local) else None
        return None

    def zoom_at(self, new_scale: float, anchor_viewport_pos: Optional[QPointF] = None) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        old_z = self._zoom
        new_z = max(1.0, min(8.0, float(new_scale)))
        if new_z <= 1.001:
            self.set_zoom_fit()
            return
        if abs(new_z - old_z) < 1e-4:
            return
        old_rect = self._image_rect()
        pad = 8.0
        avail_w = max(1.0, float(self.width()) - 2.0 * pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * pad)
        pw, ph = max(1.0, float(self._pixmap.width())), max(1.0, float(self._pixmap.height()))
        fit_scale = min(avail_w / pw, avail_h / ph)
        new_dw, new_dh = pw * fit_scale * new_z, ph * fit_scale * new_z
        center_base = QPointF(pad + avail_w * 0.5, pad + avail_h * 0.5)
        resolved_anchor = self._resolve_zoom_anchor_vp(anchor_viewport_pos)
        if resolved_anchor is not None:
            u_frac = (resolved_anchor.x() - old_rect.left()) / max(1.0, old_rect.width())
            v_frac = (resolved_anchor.y() - old_rect.top()) / max(1.0, old_rect.height())
            target_x, target_y = resolved_anchor.x(), resolved_anchor.y()
        else:
            # Pointer outside canvas: anchor image top-left (0, 0).
            u_frac, v_frac = 0.0, 0.0
            target_x, target_y = old_rect.left(), old_rect.top()
        new_cx = target_x + (0.5 - u_frac) * new_dw
        new_cy = target_y + (0.5 - v_frac) * new_dh
        new_pan = QPointF(new_cx - center_base.x(), new_cy - center_base.y())
        self._zoom = new_z
        self._pan = self._clamp_pan(new_pan, new_dw, new_dh)
        self._sync_cursor()
        self.zoomChanged.emit(self._zoom)
        self.update()

    def zoom_by(self, factor: float, anchor: Optional[QPointF] = None) -> None:
        self.zoom_at(self._zoom * float(factor), anchor_viewport_pos=anchor)

    def _image_rect(self) -> QRectF:
        pad = 8.0
        avail_w = max(1.0, float(self.width()) - 2.0 * pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * pad)
        if self._pixmap is None or self._pixmap.isNull():
            return QRectF(pad, pad, avail_w, avail_h)
        pw, ph = max(1.0, float(self._pixmap.width())), max(1.0, float(self._pixmap.height()))
        scale = min(avail_w / pw, avail_h / ph) * self._zoom
        dw, dh = pw * scale, ph * scale
        pan = self._clamp_pan(self._pan, dw, dh) if self._zoom > 1.001 else QPointF(0.0, 0.0)
        cx = pad + avail_w * 0.5 + pan.x()
        cy = pad + avail_h * 0.5 + pan.y()
        return QRectF(cx - dw * 0.5, cy - dh * 0.5, dw, dh)

    def pixel_at_pos(self, pos: QPointF) -> Optional[tuple[int, int, int, int, int, int]]:
        """Map widget pos to source image (x, y, r, g, b, luma) for live pixel HUD readout."""
        if self._pixmap is None or self._pixmap.isNull():
            return None
        rect = self._image_rect()
        if rect.width() <= 0 or rect.height() <= 0 or not rect.contains(pos):
            return None
        qimg = self._display_qimage
        if (qimg is None or qimg.isNull()) and self._pixmap is not None:
            qimg = self._pixmap.toImage()
            self._display_qimage = qimg
        if qimg is None or qimg.isNull():
            return None
        ix = max(0, min(qimg.width() - 1, int(((pos.x() - rect.left()) / rect.width()) * qimg.width())))
        iy = max(0, min(qimg.height() - 1, int(((pos.y() - rect.top()) / rect.height()) * qimg.height())))
        col = qimg.pixelColor(ix, iy)
        r, g, b = col.red(), col.green(), col.blue()
        luma = int(round(0.299 * r + 0.587 * g + 0.114 * b))
        return (ix, iy, r, g, b, luma)

    @staticmethod
    def _clamp_to_image(pt: QPointF, rect: QRectF) -> QPointF:
        return QPointF(max(rect.left(), min(rect.right(), pt.x())), max(rect.top(), min(rect.bottom(), pt.y())))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor(BG_CANVAS))

        img_rect = self._image_rect()
        if self._pixmap is None:
            p.setPen(QColor("#7a7a7a"))
            p.setFont(QFont(UI_FONT, 10))
            p.drawText(img_rect, Qt.AlignCenter | Qt.TextWordWrap, self._placeholder_text)
            return

        dst = img_rect.toRect()
        if self._hold_before and self._before_pixmap is not None:
            p.drawPixmap(dst, self._before_pixmap)
            self._draw_pill(
                p,
                tr("preview.hold_before"),
                QPointF(float(self.width()) - 96.0, 20.0),
                QColor("#141414"),
                bg=QColor(224, 224, 224, 235),
                border=QColor("#ffffff"),
            )
        elif self._split_mode and self._before_pixmap is not None:
            split_x = img_rect.left() + img_rect.width() * self._split_ratio
            p.drawPixmap(dst, self._pixmap)
            if self._clipping_enabled and self._clipping_pixmap is not None:
                p.drawPixmap(dst, self._clipping_pixmap)
            p.save()
            p.setClipRect(QRectF(img_rect.left(), img_rect.top(), max(0.0, split_x - img_rect.left()), img_rect.height()))
            p.drawPixmap(dst, self._before_pixmap)
            p.restore()
            # Divider line + circular handle
            p.setPen(QPen(QColor("#e0e0e0"), 1.5))
            p.drawLine(QPointF(split_x, img_rect.top()), QPointF(split_x, img_rect.bottom()))
            cy = img_rect.center().y()
            p.setBrush(QColor("#1e1e1e"))
            p.setPen(QPen(QColor("#e0e0e0"), 1.2))
            p.drawEllipse(QPointF(split_x, cy), 9.0, 9.0)
            p.setFont(QFont(MONO_FONT, 7, QFont.Bold))
            p.setPen(QColor("#e0e0e0"))
            p.drawText(QRectF(split_x - 9.0, cy - 9.0, 18.0, 18.0), Qt.AlignCenter, "↔")
            self._draw_pill(p, "BEFORE", QPointF(img_rect.left() + 34.0, img_rect.top() + 16.0), QColor("#e0e0e0"))
            self._draw_pill(p, "AFTER", QPointF(img_rect.right() - 32.0, img_rect.top() + 16.0), QColor("#e0e0e0"))
        else:
            p.drawPixmap(dst, self._pixmap)
            if self._clipping_enabled:
                self._ensure_clipping_pixmap()
                if self._clipping_pixmap is not None:
                    p.drawPixmap(dst, self._clipping_pixmap)

        if self._straighten_mode:
            p.setPen(QPen(QColor(224, 224, 224, 90), 1.0, Qt.DotLine))
            for frac in (1.0 / 3.0, 2.0 / 3.0):
                gx = img_rect.left() + img_rect.width() * frac
                gy = img_rect.top() + img_rect.height() * frac
                p.drawLine(QPointF(gx, img_rect.top()), QPointF(gx, img_rect.bottom()))
                p.drawLine(QPointF(img_rect.left(), gy), QPointF(img_rect.right(), gy))

            if self._drag_start is not None and self._drag_curr is not None:
                p.setPen(QPen(QColor("#facc15"), 2.0, Qt.DashLine))
                p.drawLine(self._drag_start, self._drag_curr)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#facc15"))
                p.drawEllipse(self._drag_start, 3.5, 3.5)
                p.drawEllipse(self._drag_curr, 3.5, 3.5)
                delta = compute_straighten_delta_deg(
                    self._drag_curr.x() - self._drag_start.x(),
                    self._drag_curr.y() - self._drag_start.y(),
                )
                if delta is not None:
                    mid = QPointF(
                        0.5 * (self._drag_start.x() + self._drag_curr.x()),
                        0.5 * (self._drag_start.y() + self._drag_curr.y()) - 18.0,
                    )
                    self._draw_pill(p, f"{delta:+.1f}°", mid, QColor("#facc15"))
            else:
                self._draw_pill(
                    p,
                    tr("preview.straighten_hint"),
                    QPointF(img_rect.center().x(), img_rect.top() + 18.0),
                    QColor("#e0e0e0"),
                )

        if self._hover_hud_text:
            self._draw_hud_bottom_left(p, self._hover_hud_text)

    def _draw_hud_bottom_left(self, p: QPainter, text: str) -> None:
        font = QFont(MONO_FONT, 8)
        p.setFont(font)
        w = QFontMetricsF(font).horizontalAdvance(text) + 14.0
        h = 19.0
        rect = QRectF(8.0, max(8.0, float(self.height()) - h - 8.0), w, h)
        p.setPen(QPen(QColor("#3a3a3a"), 1.0))
        p.setBrush(QColor(20, 20, 20, 225))
        p.drawRoundedRect(rect, 3.0, 3.0)
        p.setPen(QColor("#d4d4d4"))
        p.drawText(rect, Qt.AlignCenter, text)

    def _draw_pill(
        self,
        p: QPainter,
        text: str,
        center: QPointF,
        fg: QColor,
        bg: Optional[QColor] = None,
        border: Optional[QColor] = None,
    ) -> None:
        font = QFont(MONO_FONT, 8, QFont.Bold)
        p.setFont(font)
        w = QFontMetricsF(font).horizontalAdvance(text) + 14.0
        h = 20.0
        x = max(6.0, min(float(self.width()) - w - 6.0, center.x() - w * 0.5))
        y = max(6.0, min(float(self.height()) - h - 6.0, center.y() - h * 0.5))
        rect = QRectF(x, y, w, h)
        p.setPen(QPen(border if border is not None else QColor("#4a4a4a"), 1.0))
        p.setBrush(bg if bg is not None else QColor(20, 20, 20, 215))
        p.drawRoundedRect(rect, 3.0, 3.0)
        p.setPen(fg)
        p.drawText(rect, Qt.AlignCenter, text)

    def wheelEvent(self, event) -> None:
        if self._pixmap is not None:
            delta = event.angleDelta().y()
            if delta != 0:
                self.zoom_by(1.15 if delta > 0 else (1.0 / 1.15), QPointF(event.pos()))
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        pos = QPointF(event.pos())
        if self._straighten_mode and self._pixmap is not None and event.button() == Qt.LeftButton:
            pt = self._clamp_to_image(pos, self._image_rect())
            self._drag_start = pt
            self._drag_curr = pt
            self.setFocus()
            self.update()
            event.accept()
            return
        if (
            self._split_mode
            and not self._hold_before
            and self._before_pixmap is not None
            and self._pixmap is not None
            and event.button() == Qt.LeftButton
        ):
            rect = self._image_rect()
            split_x = rect.left() + rect.width() * self._split_ratio
            if abs(pos.x() - split_x) <= _SPLIT_HIT_PX and rect.top() <= pos.y() <= rect.bottom():
                self._split_dragging = True
                self._sync_cursor()
                event.accept()
                return
        if not self._straighten_mode and self._zoom > 1.001 and self._pixmap is not None and event.button() == Qt.LeftButton:
            self._pan_dragging = True
            self._pan_last_pos = pos
            self._sync_cursor()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = QPointF(event.pos())
        if self._split_dragging and self._pixmap is not None:
            rect = self._image_rect()
            if rect.width() > 0:
                self._split_ratio = max(0.05, min(0.95, (pos.x() - rect.left()) / rect.width()))
                self.update()
            event.accept()
            return
        if self._straighten_mode and self._drag_start is not None:
            self._drag_curr = self._clamp_to_image(pos, self._image_rect())
            self.update()
            event.accept()
            return
        if self._pan_dragging:
            delta = pos - self._pan_last_pos
            self._pan_last_pos = pos
            rect = self._image_rect()
            self._pan = self._clamp_pan(self._pan + delta, rect.width(), rect.height())
            self.update()
            event.accept()
            return

        if self._split_mode and not self._hold_before and self._before_pixmap is not None and self._pixmap is not None:
            rect = self._image_rect()
            split_x = rect.left() + rect.width() * self._split_ratio
            if abs(pos.x() - split_x) <= _SPLIT_HIT_PX and rect.top() <= pos.y() <= rect.bottom():
                self.setCursor(Qt.SplitHCursor)
            else:
                self._sync_cursor()

        px = self.pixel_at_pos(pos)
        new_hud = f"X:{px[0]:03d} Y:{px[1]:03d} · R {px[2]:3d} G {px[3]:3d} B {px[4]:3d} · L {px[5]:3d}" if px else None
        if new_hud != self._hover_hud_text:
            self._hover_hud_text = new_hud
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_hud_text is not None:
            self._hover_hud_text = None
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._split_dragging and event.button() == Qt.LeftButton:
            self._split_dragging = False
            self._sync_cursor()
            event.accept()
            return
        if self._straighten_mode and self._drag_start is not None and event.button() == Qt.LeftButton:
            end_pt = self._clamp_to_image(QPointF(event.pos()), self._image_rect())
            delta = compute_straighten_delta_deg(
                end_pt.x() - self._drag_start.x(),
                end_pt.y() - self._drag_start.y(),
            )
            self.set_straighten_mode(False)
            if delta is not None:
                self.straightenAngleChosen.emit(delta)
            event.accept()
            return
        if self._pan_dragging and event.button() == Qt.LeftButton:
            self._pan_dragging = False
            self._sync_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if not self._straighten_mode and self._pixmap is not None and event.button() == Qt.LeftButton:
            self.set_zoom_fit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._straighten_mode and event.key() == Qt.Key_Escape:
            self.set_straighten_mode(False)
            event.accept()
            return
        super().keyPressEvent(event)
