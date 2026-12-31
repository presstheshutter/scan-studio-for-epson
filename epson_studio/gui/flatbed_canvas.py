# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive 2D flatbed TPU preview canvas & holder presets for Epson Perfection V-Series."""
from __future__ import annotations

import math
from typing import Iterable, Optional

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QCursor, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import QMenu, QScrollArea, QSizePolicy, QWidget

from ..frame_autofit import AutoFitResult, auto_fit_frames as run_auto_fit_frames
from ..frame_geometry import (
    MIN_FRAME_SIZE_MM,
    clamp_rotated_move_mm,
    compute_rotated_resize_box,
    normalize_angle_deg,
)
from ..i18n import tr
from ..models import FrameBox
from ..processing import apply_frame_orientation
from ..view_transform import (
    bed_box_to_disp_mm,
    disp_delta_to_bed_delta_mm,
    disp_point_to_bed_mm,
    display_dims_mm,
    normalize_view_rotation_deg,
)
from .flatbed_canvas_paint import paint_flatbed_canvas
from .holder_presets import build_epson_holder_preset
from .theme import MONO_FONT, UI_FONT

__all__ = ["FlatbedCanvasWidget", "build_epson_holder_preset"]


class FlatbedCanvasWidget(QWidget):
    """2D flatbed TPU preview canvas supporting multi-select, drag, 8-handle resize, and batch rotation."""

    frameSelected = pyqtSignal(int)
    selectionChanged = pyqtSignal(object)
    frameDoubleClicked = pyqtSignal(int)
    framesChanged = pyqtSignal()
    deleteRequested = pyqtSignal()
    renumberRequested = pyqtSignal()
    zoomChanged = pyqtSignal(float)

    _HANDLE_PX = 8.0
    _MIN_SIZE_MM = MIN_FRAME_SIZE_MM
    _ROT_STEM_PX = 20.0
    _ROT_KNOB_R = 5.0
    _ROT_HIT_PX = 10.0
    _FLIP_H_RESIZE_MODE = {
        "left": "right",
        "right": "left",
        "tl": "tr",
        "tr": "tl",
        "bl": "br",
        "br": "bl",
    }

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(320, 320)

        self.bed_width_mm: float = 149.0
        self.bed_height_mm: float = 246.0
        self._has_custom_area_label: bool = False
        self._area_label: str = tr("canvas.default_area_label")
        self._sub_rect_mm: Optional[tuple[float, float]] = None
        self._optics_badge_text: str = ""
        self._optics_badge_accent: str = "#38bdf8"
        self._view_rotation_deg: int = 270
        self._flip_horizontal: bool = False
        self._raw_u8: Optional[np.ndarray] = None
        self._pixmap: Optional[QPixmap] = None
        self.frames: list[FrameBox] = []
        self.selected_idx: int = -1
        self.selected_indices: set[int] = set()
        self._frame_annotations: dict[int, str] = {}

        self._zoom: float = 1.0
        self._drag_mode: Optional[str] = None
        self._drag_start_px = QPointF()
        self._drag_orig_box: Optional[FrameBox] = None
        self._drag_orig_boxes: dict[int, FrameBox] = {}
        self._drag_moved: bool = False
        self._new_box_anchor_mm: Optional[QPointF] = None
        self._new_box_curr_mm: Optional[QPointF] = None

    def view_rotation_deg(self) -> int:
        return self._view_rotation_deg

    def set_view_rotation_deg(self, deg: int) -> None:
        val = normalize_view_rotation_deg(deg)
        if val == self._view_rotation_deg:
            return
        self._view_rotation_deg = val
        self._rebuild_pixmap()
        self._update_zoom_size()
        self.update()

    def set_view_orientation(self, rot_deg: int, flip_horizontal: bool) -> None:
        new_rot = normalize_view_rotation_deg(rot_deg)
        new_flip = bool(flip_horizontal)
        if new_rot == self._view_rotation_deg and new_flip == self._flip_horizontal:
            return
        rot_changed = new_rot != self._view_rotation_deg
        self._view_rotation_deg = new_rot
        self._flip_horizontal = new_flip
        self._rebuild_pixmap()
        if rot_changed:
            self._update_zoom_size()
        self.update()

    def is_landscape(self) -> bool:
        return self._view_rotation_deg in (90, 270)

    def set_landscape(self, enabled: bool) -> None:
        self.set_view_rotation_deg(270 if enabled else 0)

    def is_flip_horizontal(self) -> bool:
        return self._flip_horizontal

    def set_flip_horizontal(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self._flip_horizontal:
            return
        self._flip_horizontal = val
        self._rebuild_pixmap()
        self.update()

    def _visual_rot_deg(self, box: FrameBox) -> float:
        rot = float(box.rotation_deg)
        return -rot if self._flip_horizontal else rot

    def _rebuild_pixmap(self) -> None:
        if self._raw_u8 is None or self._raw_u8.size == 0:
            self._pixmap = None
            return
        disp = apply_frame_orientation(
            self._raw_u8,
            rotation_deg=self._view_rotation_deg,
            flip_horizontal=self._flip_horizontal,
        )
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
        self._raw_u8 = None if (rgb_u8 is None or rgb_u8.size == 0) else np.ascontiguousarray(rgb_u8, dtype=np.uint8)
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
        self.selected_indices = {self.selected_idx} if self.selected_idx >= 0 else set()
        self.update()
        self.framesChanged.emit()
        self.frameSelected.emit(self.selected_idx)
        self.selectionChanged.emit(self.get_selected_indices())

    def auto_fit_frames(
        self,
        overview_rgb: np.ndarray,
        *,
        target_indices: Optional[Iterable[int]] = None,
        film_type: str = "color_negative",
        inset_mm: float = 0.4,
        option_unit: str = "tpu",
    ) -> list[AutoFitResult]:
        """Auto-fit all or selected frames to detected film borders on overview_rgb."""
        prev_sel = self.get_selected_indices()
        prev_primary = self.selected_idx
        fitted_boxes, results = run_auto_fit_frames(
            overview_rgb,
            self.frames,
            self.bed_width_mm,
            self.bed_height_mm,
            target_indices=target_indices,
            film_type=film_type,
            inset_mm=inset_mm,
            option_unit=option_unit,
        )
        self.frames = fitted_boxes
        self.selected_indices = {i for i in prev_sel if 0 <= i < len(self.frames)}
        if 0 <= prev_primary < len(self.frames):
            self.selected_idx = prev_primary
        elif self.selected_indices:
            self.selected_idx = max(self.selected_indices)
        else:
            self.selected_idx = -1
        if any(r.changed for r in results):
            self.framesChanged.emit()
        self.update()
        return results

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
        raw_lbl = str(area_label or "").strip()
        self._has_custom_area_label = bool(raw_lbl)
        self._area_label = raw_lbl or tr("canvas.default_area_label")
        self.bed_width_mm, self.bed_height_mm = max(20.0, float(w_mm)), max(20.0, float(h_mm))
        self._sub_rect_mm = (
            (float(sub_rect_mm[0]), float(sub_rect_mm[1]))
            if sub_rect_mm is not None and len(sub_rect_mm) == 2 and sub_rect_mm[0] > 0 and sub_rect_mm[1] > 0
            else None
        )
        self._update_zoom_size()
        self.update()

    def retranslate_ui(self) -> None:
        if not self._has_custom_area_label:
            self._area_label = tr("canvas.default_area_label")
        self.update()

    def get_selected_indices(self) -> list[int]:
        valid = {int(i) for i in self.selected_indices if 0 <= int(i) < len(self.frames)}
        if 0 <= self.selected_idx < len(self.frames):
            valid.add(self.selected_idx)
        return sorted(valid)

    def set_selected_indices(self, indices: Iterable[int], primary_idx: Optional[int] = None) -> None:
        valid = sorted({int(i) for i in indices if 0 <= int(i) < len(self.frames)})
        self.selected_indices = set(valid)
        if primary_idx is not None and int(primary_idx) in self.selected_indices:
            self.selected_idx = int(primary_idx)
        elif self.selected_idx in self.selected_indices:
            pass
        elif valid:
            self.selected_idx = valid[-1]
        else:
            self.selected_idx = -1
        self.update()
        self.frameSelected.emit(self.selected_idx)
        self.selectionChanged.emit(valid)

    def select_frame(self, idx: int) -> None:
        if -1 <= idx < len(self.frames):
            self.selected_idx = idx
            self.selected_indices = {idx} if idx >= 0 else set()
            self.update()
            self.frameSelected.emit(idx)
            self.selectionChanged.emit(self.get_selected_indices())

    def toggle_frame_selection(self, idx: int) -> None:
        if not (0 <= idx < len(self.frames)):
            return
        cur = set(self.get_selected_indices())
        if idx in cur:
            cur.remove(idx)
            new_primary = self.selected_idx if self.selected_idx in cur else (max(cur) if cur else -1)
        else:
            cur.add(idx)
            new_primary = idx
        self.set_selected_indices(cur, primary_idx=new_primary)

    def zoom_level(self) -> float:
        return self._zoom

    def _disp_dims_mm(self) -> tuple[float, float]:
        return display_dims_mm(self.bed_width_mm, self.bed_height_mm, self._view_rotation_deg)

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

    def _resolve_zoom_anchor_vp(
        self,
        scroll: Optional[QScrollArea],
        anchor_viewport_pos: Optional[QPointF],
    ) -> Optional[QPointF]:
        if scroll is None:
            return None
        vp = scroll.viewport()
        vp_rect = QRectF(vp.rect())
        if anchor_viewport_pos is not None:
            pt = QPointF(anchor_viewport_pos)
            return pt if vp_rect.contains(pt) else None
        if vp.isVisible() and (vp.underMouse() or self.underMouse()):
            local = QPointF(vp.mapFromGlobal(QCursor.pos()))
            return local if vp_rect.contains(local) else None
        return None

    def zoom_at(self, new_scale: float, anchor_viewport_pos: Optional[QPointF] = None) -> None:
        new_z = max(1.0, min(6.0, float(new_scale)))
        if abs(new_z - self._zoom) < 1e-4:
            return
        scroll = self._find_scroll_area()
        anchor_vp = self._resolve_zoom_anchor_vp(scroll, anchor_viewport_pos)
        old_bed = self._bed_rect()
        u_frac = 0.0
        v_frac = 0.0
        target_vp_x = 0.0
        target_vp_y = 0.0
        if scroll is not None:
            hbar = scroll.horizontalScrollBar()
            vbar = scroll.verticalScrollBar()
            old_hx, old_vy = float(hbar.value()), float(vbar.value())
            if anchor_vp is not None:
                old_cx = anchor_vp.x() + old_hx
                old_cy = anchor_vp.y() + old_vy
                u_frac = (old_cx - old_bed.left()) / max(1.0, old_bed.width())
                v_frac = (old_cy - old_bed.top()) / max(1.0, old_bed.height())
                target_vp_x, target_vp_y = anchor_vp.x(), anchor_vp.y()
            else:
                # Pointer outside viewport: anchor image top-left (0, 0).
                u_frac, v_frac = 0.0, 0.0
                target_vp_x = old_bed.left() - old_hx
                target_vp_y = old_bed.top() - old_vy

        self._zoom = new_z
        self._update_zoom_size()
        if scroll is not None:
            hbar = scroll.horizontalScrollBar()
            vbar = scroll.verticalScrollBar()
            if new_z <= 1.001:
                hbar.setValue(0)
                vbar.setValue(0)
            else:
                new_bed = self._bed_rect()
                new_cx = new_bed.left() + u_frac * new_bed.width()
                new_cy = new_bed.top() + v_frac * new_bed.height()
                new_hx = int(round(new_cx - target_vp_x))
                new_vy = int(round(new_cy - target_vp_y))
                hbar.setValue(max(hbar.minimum(), min(hbar.maximum(), new_hx)))
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), new_vy)))
        self.update()
        self.zoomChanged.emit(self._zoom)

    def zoom_by(self, factor: float, anchor_viewport_pos: Optional[QPointF] = None) -> None:
        self.zoom_at(self._zoom * float(factor), anchor_viewport_pos=anchor_viewport_pos)

    def set_zoom(self, zoom: float) -> None:
        self.zoom_at(zoom, anchor_viewport_pos=None)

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
            scroll = self._find_scroll_area()
            vp_pos = (
                QPointF(self.mapTo(scroll.viewport(), event.pos()))
                if scroll is not None
                else QPointF(event.pos())
            )
            self.zoom_by(1.15 if delta > 0 else (1.0 / 1.15), anchor_viewport_pos=vp_pos)
            event.accept()
            return
        super().wheelEvent(event)

    def _bed_rect(self) -> QRectF:
        margin_l, margin_t, margin_r, margin_b = 36.0, 24.0, 16.0, 14.0
        avail_w = max(80.0, self.width() - margin_l - margin_r)
        avail_h = max(80.0, self.height() - margin_t - margin_b)
        dw, dh = self._disp_dims_mm()
        scale = min(avail_w / max(1.0, dw), avail_h / max(1.0, dh))
        bw, bh = dw * scale, dh * scale
        return QRectF(margin_l + (avail_w - bw) * 0.5, margin_t + (avail_h - bh) * 0.5, bw, bh)

    def _box_to_rect(self, box: FrameBox, bed: QRectF) -> QRectF:
        dw, dh = self._disp_dims_mm()
        su = bed.width() / max(1.0, dw)
        sv = bed.height() / max(1.0, dh)
        u0, v0, du, dv = bed_box_to_disp_mm(
            box.x_mm,
            box.y_mm,
            box.w_mm,
            box.h_mm,
            self.bed_width_mm,
            self.bed_height_mm,
            self._view_rotation_deg,
            self._flip_horizontal,
        )
        return QRectF(bed.left() + u0 * su, bed.top() + v0 * sv, du * su, dv * sv)

    def _px_to_mm(self, pt: QPointF, bed: QRectF) -> QPointF:
        dw, dh = self._disp_dims_mm()
        u_disp = (pt.x() - bed.left()) * dw / max(1.0, bed.width())
        v_disp = (pt.y() - bed.top()) * dh / max(1.0, bed.height())
        x_mm, y_mm = disp_point_to_bed_mm(
            u_disp,
            v_disp,
            self.bed_width_mm,
            self.bed_height_mm,
            self._view_rotation_deg,
            self._flip_horizontal,
        )
        return QPointF(max(0.0, min(self.bed_width_mm, x_mm)), max(0.0, min(self.bed_height_mm, y_mm)))

    def _box_geom_px(self, box: FrameBox, bed: QRectF) -> tuple[QPointF, float, float]:
        rect = self._box_to_rect(box, bed)
        return rect.center(), rect.width() * 0.5, rect.height() * 0.5

    @staticmethod
    def _to_local_px(pos: QPointF, center: QPointF, rot_deg: float) -> QPointF:
        dx, dy = pos.x() - center.x(), pos.y() - center.y()
        if abs(rot_deg) < 1e-4:
            return QPointF(dx, dy)
        rad = math.radians(rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        return QPointF(dx * c + dy * s, -dx * s + dy * c)

    @staticmethod
    def _from_local_px(lx: float, ly: float, center: QPointF, rot_deg: float) -> QPointF:
        if abs(rot_deg) < 1e-4:
            return QPointF(center.x() + lx, center.y() + ly)
        rad = math.radians(rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        return QPointF(center.x() + lx * c - ly * s, center.y() + lx * s + ly * c)

    def _rot_knob_px(self, box: FrameBox, bed: QRectF) -> QPointF:
        center, _, hh = self._box_geom_px(box, bed)
        return self._from_local_px(0.0, -(hh + self._ROT_STEM_PX), center, self._visual_rot_deg(box))

    def _cursor_for_mode(self, mode: Optional[str], rot_deg: float, in_bed: bool) -> Qt.CursorShape:
        if mode == "rotate":
            return Qt.ClosedHandCursor if self._drag_mode == "rotate" else Qt.OpenHandCursor
        if mode == "move":
            return Qt.SizeAllCursor
        base_angles = {
            "left": 0.0, "right": 0.0, "tl": 45.0, "br": 45.0,
            "top": 90.0, "bottom": 90.0, "tr": 135.0, "bl": 135.0,
        }
        if mode in base_angles:
            ang = (base_angles[mode] + rot_deg) % 180.0
            sector = int((ang + 22.5) // 45.0) % 4
            return (Qt.SizeHorCursor, Qt.SizeFDiagCursor, Qt.SizeVerCursor, Qt.SizeBDiagCursor)[sector]
        return Qt.CrossCursor if in_bed else Qt.ArrowCursor

    def _hit_test(self, pos: QPointF) -> tuple[int, Optional[str]]:
        bed = self._bed_rect()
        h = self._HANDLE_PX
        sel_list = self.get_selected_indices()
        knob_order = []
        if 0 <= self.selected_idx < len(self.frames):
            knob_order.append(self.selected_idx)
        knob_order.extend(i for i in sel_list if i != self.selected_idx)
        for idx in knob_order:
            kp = self._rot_knob_px(self.frames[idx], bed)
            if math.hypot(pos.x() - kp.x(), pos.y() - kp.y()) <= self._ROT_HIT_PX:
                return idx, "rotate"

        sel_set = set(sel_list)
        order = [i for i in range(len(self.frames)) if i not in sel_set]
        order.extend(i for i in sel_list if i != self.selected_idx)
        if 0 <= self.selected_idx < len(self.frames):
            order.append(self.selected_idx)

        for idx in reversed(order):
            box = self.frames[idx]
            center, hw, hh = self._box_geom_px(box, bed)
            lp = self._to_local_px(pos, center, self._visual_rot_deg(box))
            lx, ly = lp.x(), lp.y()
            if abs(lx) > hw + h or abs(ly) > hh + h:
                continue
            on_l, on_r = abs(lx + hw) <= h, abs(lx - hw) <= h
            on_t, on_b = abs(ly + hh) <= h, abs(ly - hh) <= h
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
            if abs(lx) <= hw and abs(ly) <= hh:
                return idx, "move"
        return -1, None

    @staticmethod
    def _clone_box(o: FrameBox) -> FrameBox:
        return FrameBox(o.index, o.x_mm, o.y_mm, o.w_mm, o.h_mm, o.enabled, o.rotation_deg)

    def paintEvent(self, event) -> None:
        paint_flatbed_canvas(self, QPainter(self))

    def mousePressEvent(self, event) -> None:
        pos = QPointF(event.pos())
        idx, mode = self._hit_test(pos)
        if event.button() == Qt.RightButton:
            if idx >= 0:
                self.frames[idx].enabled = not self.frames[idx].enabled
                if idx not in self.get_selected_indices():
                    self.select_frame(idx)
                self.framesChanged.emit()
                self.update()
            elif self.frames:
                menu = QMenu(self)
                act_renum = menu.addAction(tr("canvas.menu_renumber"))
                act_renum.triggered.connect(self.renumberRequested.emit)
                menu.exec_(event.globalPos())
            return
        if event.button() != Qt.LeftButton:
            return

        ctrl_down = bool(event.modifiers() & Qt.ControlModifier)
        if ctrl_down:
            if idx >= 0 and mode != "rotate":
                self.toggle_frame_selection(idx)
                return
            if idx < 0:
                return

        if idx >= 0 and mode is not None:
            cur_sel = self.get_selected_indices()
            if mode == "rotate":
                new_sel = set(cur_sel)
                new_sel.add(idx)
                if new_sel != set(cur_sel) or self.selected_idx != idx:
                    self.set_selected_indices(new_sel, primary_idx=idx)
                snap_indices = self.get_selected_indices()
            elif mode == "move" and idx in cur_sel and len(cur_sel) > 1:
                if self.selected_idx != idx:
                    self.set_selected_indices(cur_sel, primary_idx=idx)
                snap_indices = cur_sel
            else:
                self.select_frame(idx)
                snap_indices = [idx]
            self._drag_mode = mode
            self._drag_start_px = pos
            self._drag_moved = False
            self._drag_orig_boxes = {i: self._clone_box(self.frames[i]) for i in snap_indices if 0 <= i < len(self.frames)}
            self._drag_orig_box = self._drag_orig_boxes.get(idx)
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
            du_screen_mm = (pos.x() - self._drag_start_px.x()) * dw / max(1.0, bed.width())
            du_mm = -du_screen_mm if self._flip_horizontal else du_screen_mm
            dv_mm = (pos.y() - self._drag_start_px.y()) * dh / max(1.0, bed.height())
            dx_mm, dy_mm = disp_delta_to_bed_delta_mm(
                du_screen_mm, dv_mm, self._view_rotation_deg, self._flip_horizontal
            )
            orig = self._drag_orig_box
            if self._drag_mode == "rotate":
                center, _, _ = self._box_geom_px(orig, bed)
                screen_deg = math.degrees(math.atan2(pos.x() - center.x(), -(pos.y() - center.y())))
                screen_deg = (
                    round(screen_deg / 15.0) * 15.0
                    if (event.modifiers() & Qt.ShiftModifier)
                    else round(screen_deg, 1)
                )
                target_deg = normalize_angle_deg(-screen_deg if self._flip_horizontal else screen_deg)
                delta_deg = normalize_angle_deg(target_deg - float(orig.rotation_deg))
                for i, ob in self._drag_orig_boxes.items():
                    if 0 <= i < len(self.frames):
                        self.frames[i].rotation_deg = (
                            target_deg if i == self.selected_idx else normalize_angle_deg(float(ob.rotation_deg) + delta_deg)
                        )
                self._drag_moved = True
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
                return
            if self._drag_mode == "move":
                if len(self._drag_orig_boxes) > 1:
                    if abs(du_mm) > 0.1 or abs(dv_mm) > 0.1:
                        self._drag_moved = True
                    for i, ob in self._drag_orig_boxes.items():
                        if 0 <= i < len(self.frames):
                            self.frames[i].x_mm, self.frames[i].y_mm = clamp_rotated_move_mm(
                                ob, dx_mm, dy_mm, self.bed_width_mm, self.bed_height_mm
                            )
                else:
                    box = self.frames[self.selected_idx]
                    box.x_mm, box.y_mm = clamp_rotated_move_mm(orig, dx_mm, dy_mm, self.bed_width_mm, self.bed_height_mm)
                    self._drag_moved = True
            else:
                resize_mode = (
                    self._FLIP_H_RESIZE_MODE.get(self._drag_mode, self._drag_mode)
                    if self._flip_horizontal
                    else self._drag_mode
                )
                box = self.frames[self.selected_idx]
                box.x_mm, box.y_mm, box.w_mm, box.h_mm = compute_rotated_resize_box(
                    orig, resize_mode, du_mm, dv_mm, self.is_landscape(),
                    self.bed_width_mm, self.bed_height_mm, self._MIN_SIZE_MM,
                    view_rotation_deg=self._view_rotation_deg,
                )
                self._drag_moved = True
            self.update()
            return

        hover_idx, hover_mode = self._hit_test(pos)
        hover_rot = self._visual_rot_deg(self.frames[hover_idx]) if 0 <= hover_idx < len(self.frames) else 0.0
        self.setCursor(self._cursor_for_mode(hover_mode, hover_rot, bed.contains(pos)))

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
                self.selected_indices = {self.selected_idx}
                self.framesChanged.emit()
                self.frameSelected.emit(self.selected_idx)
                self.selectionChanged.emit(self.get_selected_indices())
        elif self._drag_mode == "move" and len(self._drag_orig_boxes) > 1 and not self._drag_moved:
            if 0 <= self.selected_idx < len(self.frames):
                self.select_frame(self.selected_idx)
        elif self._drag_mode and self._drag_orig_box:
            self.framesChanged.emit()
        self._drag_mode = None
        self._drag_orig_box = None
        self._drag_orig_boxes = {}
        self._drag_moved = False
        self._new_box_anchor_mm = None
        self._new_box_curr_mm = None
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and event.modifiers() == Qt.NoModifier:
            idx, mode = self._hit_test(QPointF(event.pos()))
            if idx >= 0 and mode == "rotate":
                cur_sel = self.get_selected_indices()
                if idx in cur_sel and len(cur_sel) > 1:
                    for i in cur_sel:
                        self.frames[i].rotation_deg = 0.0
                else:
                    self.frames[idx].rotation_deg = 0.0
                    self.select_frame(idx)
                self.framesChanged.emit()
                self.update()
                return
        # Treat all other rapid clicks (resize handles, frame body, right-click toggle, Ctrl+click)
        # as normal press events so frame adjustments never drop drags or jump to Tab 2.
        self.mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.get_selected_indices():
            self.deleteRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
