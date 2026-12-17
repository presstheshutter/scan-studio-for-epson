# SPDX-License-Identifier: GPL-3.0-or-later
"""Tab 2 develop preview canvas with interactive straighten / horizon line drag tool."""
from __future__ import annotations

import math
from typing import Optional

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from .theme import MONO_FONT, UI_FONT

_MIN_DRAG_PX = 8.0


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


class PreviewZoomBar(QWidget):
    """Compact zoom control bar (맞춤 / - / + / 1:1 / %) for Tab 2 DevelopPreviewCanvas."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self.btn_fit = QPushButton("맞춤")
        self.btn_fit.setToolTip("화면에 맞추기 (더블클릭)")
        self.btn_out = QPushButton("-")
        self.btn_out.setFixedWidth(26)
        self.btn_out.setToolTip("축소 (마우스 휠)")
        self.btn_in = QPushButton("+")
        self.btn_in.setFixedWidth(26)
        self.btn_in.setToolTip("확대 (마우스 휠)")
        self.btn_1to1 = QPushButton("1:1")
        self.btn_1to1.setToolTip("원본 픽셀 1:1 보기")
        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setMinimumWidth(42)
        self.lbl_zoom.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_zoom.setStyleSheet("color: #94a3b8; font-weight: bold;")

        for w in (self.btn_fit, self.btn_out, self.btn_in, self.btn_1to1, self.lbl_zoom):
            row.addWidget(w)

    def set_zoom_label(self, zoom: float) -> None:
        self.lbl_zoom.setText(f"{int(round(float(zoom) * 100.0))}%")


class DevelopPreviewCanvas(QWidget):
    """Aspect-preserving preview canvas supporting zoom/pan and interactive straighten drag."""

    straightenAngleChosen = pyqtSignal(float)
    zoomChanged = pyqtSignal(float)

    def __init__(self, placeholder_text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumSize(420, 340)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMouseTracking(True)

        self._pixmap: Optional[QPixmap] = None
        self._last_pix_size: Optional[tuple[int, int]] = None
        self._placeholder_text: str = placeholder_text
        self._straighten_mode: bool = False
        self._drag_start: Optional[QPointF] = None
        self._drag_curr: Optional[QPointF] = None
        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(0.0, 0.0)
        self._pan_dragging: bool = False
        self._pan_last_pos: QPointF = QPointF()

    def _sync_cursor(self) -> None:
        if self._straighten_mode:
            self.setCursor(Qt.CrossCursor)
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

    def set_pixmap(self, pix: Optional[QPixmap]) -> None:
        if pix is None or pix.isNull():
            self._pixmap = None
            self._last_pix_size = None
            self._reset_zoom_pan()
        else:
            new_sz = (int(pix.width()), int(pix.height()))
            self._pixmap = pix
            if self._last_pix_size != new_sz:
                self._last_pix_size = new_sz
                self._reset_zoom_pan()
            else:
                self._sync_cursor()
        self.update()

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

    def zoom_by(self, factor: float, anchor: Optional[QPointF] = None) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        old_z = self._zoom
        new_z = max(1.0, min(8.0, old_z * float(factor)))
        if new_z <= 1.001:
            self.set_zoom_fit()
            return
        if abs(new_z - old_z) < 1e-4:
            return
        pad = 8.0
        avail_w = max(1.0, float(self.width()) - 2.0 * pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * pad)
        pw, ph = max(1.0, float(self._pixmap.width())), max(1.0, float(self._pixmap.height()))
        fit_scale = min(avail_w / pw, avail_h / ph)
        if anchor is not None:
            center_base = QPointF(pad + avail_w * 0.5, pad + avail_h * 0.5)
            old_center = center_base + self._pan
            ratio = new_z / old_z
            new_pan = (anchor - center_base) - (anchor - old_center) * ratio
        else:
            new_pan = self._pan * (new_z / old_z)
        self._zoom = new_z
        self._pan = self._clamp_pan(new_pan, pw * fit_scale * new_z, ph * fit_scale * new_z)
        self._sync_cursor()
        self.zoomChanged.emit(self._zoom)
        self.update()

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

    @staticmethod
    def _clamp_to_image(pt: QPointF, rect: QRectF) -> QPointF:
        return QPointF(max(rect.left(), min(rect.right(), pt.x())), max(rect.top(), min(rect.bottom(), pt.y())))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#101318"))

        img_rect = self._image_rect()
        if self._pixmap is None:
            p.setPen(QColor("#7d8798"))
            p.setFont(QFont(UI_FONT, 10))
            p.drawText(img_rect, Qt.AlignCenter | Qt.TextWordWrap, self._placeholder_text)
            return

        p.drawPixmap(img_rect.toRect(), self._pixmap)
        if not self._straighten_mode:
            return

        p.setPen(QPen(QColor(250, 204, 21, 70), 1.0, Qt.DotLine))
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
                "수평/수직 기준선을 드래그하세요 (Esc 취소)",
                QPointF(img_rect.center().x(), img_rect.top() + 18.0),
                QColor("#38bdf8"),
            )

    def _draw_pill(self, p: QPainter, text: str, center: QPointF, fg: QColor) -> None:
        font = QFont(MONO_FONT, 9, QFont.Bold)
        p.setFont(font)
        w = QFontMetricsF(font).horizontalAdvance(text) + 14.0
        h = 20.0
        x = max(6.0, min(float(self.width()) - w - 6.0, center.x() - w * 0.5))
        y = max(6.0, min(float(self.height()) - h - 6.0, center.y() - h * 0.5))
        rect = QRectF(x, y, w, h)
        p.setPen(QPen(fg, 1.0))
        p.setBrush(QColor(15, 23, 42, 220))
        p.drawRoundedRect(rect, 4.0, 4.0)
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
        if self._straighten_mode and self._pixmap is not None and event.button() == Qt.LeftButton:
            pt = self._clamp_to_image(QPointF(event.pos()), self._image_rect())
            self._drag_start = pt
            self._drag_curr = pt
            self.setFocus()
            self.update()
            event.accept()
            return
        if not self._straighten_mode and self._zoom > 1.001 and self._pixmap is not None and event.button() == Qt.LeftButton:
            self._pan_dragging = True
            self._pan_last_pos = QPointF(event.pos())
            self._sync_cursor()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._straighten_mode and self._drag_start is not None:
            self._drag_curr = self._clamp_to_image(QPointF(event.pos()), self._image_rect())
            self.update()
            event.accept()
            return
        if self._pan_dragging:
            pos = QPointF(event.pos())
            delta = pos - self._pan_last_pos
            self._pan_last_pos = pos
            rect = self._image_rect()
            self._pan = self._clamp_pan(self._pan + delta, rect.width(), rect.height())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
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
