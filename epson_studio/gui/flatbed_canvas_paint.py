# SPDX-License-Identifier: GPL-3.0-or-later
"""Painter routines for FlatbedCanvasWidget (Neutral Grey, border-only frames, no interior shading)."""
from __future__ import annotations

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen

from ..models import FrameBox
from .theme import BG_BED, BG_CANVAS, MONO_FONT, TEXT_DISABLED, TEXT_PRIMARY, TEXT_SECONDARY, UI_FONT


def paint_flatbed_canvas(canvas, p: QPainter) -> None:
    """Render flatbed preview image, rulers, border-only frames, rotation handles, and badges."""
    p.setRenderHint(QPainter.Antialiasing, True)
    p.fillRect(canvas.rect(), QColor(BG_CANVAS))
    bed = canvas._bed_rect()

    p.fillRect(bed, QColor(BG_BED))
    if canvas._pixmap is not None:
        p.drawPixmap(bed.toRect(), canvas._pixmap)
    else:
        p.setPen(QColor("#787878"))
        p.setFont(QFont(UI_FONT, 10))
        p.drawText(
            bed,
            Qt.AlignCenter,
            f"{canvas._area_label} ({canvas.bed_width_mm:.1f} × {canvas.bed_height_mm:.1f} mm)\n"
            "‘평판 전체 프리뷰 스캔’을 실행하거나 홀더 프리셋을 선택하세요.\n"
            "(빈 영역을 드래그해 새 프레임을 직접 추가할 수 있습니다.)",
        )

    p.setPen(QPen(QColor("#3a3a3a"), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRect(bed)

    if canvas._sub_rect_mm is not None:
        sw, sh = canvas._sub_rect_mm
        if sw < canvas.bed_width_mm - 0.5 or sh < canvas.bed_height_mm - 0.5:
            cw, ch = min(sw, canvas.bed_width_mm), min(sh, canvas.bed_height_mm)
            sx, sy = (canvas.bed_width_mm - cw) * 0.5, (canvas.bed_height_mm - ch) * 0.5
            sub_r = canvas._box_to_rect(FrameBox(0, sx, sy, cw, ch), bed)
            p.setPen(QPen(QColor(224, 224, 224, 130), 1.1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(sub_r)
            p.setFont(QFont(MONO_FONT, 7))
            p.setPen(QColor(224, 224, 224, 185))
            p.drawText(sub_r.adjusted(5, 3, -4, -3), Qt.AlignLeft | Qt.AlignBottom, f"TPU1 {cw:.0f}×{ch:.0f} mm")

    p.setFont(QFont(MONO_FONT, 8))
    p.setPen(QColor("#8a8a8a"))
    dw, dh = canvas._disp_dims_mm()
    vrot = canvas.view_rotation_deg()
    flip_h = canvas.is_flip_horizontal()
    u_inverted = (vrot in (90, 180)) ^ flip_h
    v_inverted = vrot in (180, 270)
    for mm in range(0, int(dw) + 1, 20):
        rx = bed.left() + ((dw - mm) if u_inverted else mm) * bed.width() / max(1.0, dw)
        p.drawLine(QPointF(rx, bed.top() - 4), QPointF(rx, bed.top()))
        p.drawText(QRectF(rx - 14, bed.top() - 18, 28, 14), Qt.AlignCenter, str(mm))
    for mm in range(0, int(dh) + 1, 20):
        ry = bed.top() + ((dh - mm) if v_inverted else mm) * bed.height() / max(1.0, dh)
        p.drawLine(QPointF(bed.left() - 4, ry), QPointF(bed.left(), ry))
        p.drawText(QRectF(bed.left() - 34, ry - 7, 28, 14), Qt.AlignRight | Qt.AlignVCenter, str(mm))

    sel_set = set(canvas.selected_indices)
    if 0 <= canvas.selected_idx < len(canvas.frames):
        sel_set.add(canvas.selected_idx)

    for idx, box in enumerate(canvas.frames):
        center, hw, hh = canvas._box_geom_px(box, bed)
        rot = canvas._visual_rot_deg(box)
        is_primary = idx == canvas.selected_idx
        is_sel = idx in sel_set
        border_col = QColor(TEXT_DISABLED) if not box.enabled else (QColor(TEXT_PRIMARY) if is_sel else QColor("#6ea87d"))
        pen_w = 2.0 if is_primary else (1.7 if is_sel else 1.3)
        pen = QPen(border_col, pen_w)
        if not box.enabled:
            pen.setStyle(Qt.DashLine)

        p.save()
        p.translate(center)
        if abs(rot) >= 1e-4:
            p.rotate(rot)
        # Strict border-only rendering: NEVER fill frame interiors.
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawRect(QRectF(-hw, -hh, hw * 2.0, hh * 2.0))
        if is_sel:
            p.setBrush(QColor("#1e1e1e"))
            p.setPen(QPen(border_col, 1.2))
            for cx_m, cy_m in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
                p.drawRect(QRectF(cx_m - 2.5, cy_m - 2.5, 5.0, 5.0))
            p.setPen(QPen(border_col, 1.2))
            p.drawLine(QPointF(0.0, -hh), QPointF(0.0, -hh - canvas._ROT_STEM_PX))
            is_rotating = canvas._drag_mode == "rotate" and is_primary
            p.setBrush(border_col if is_rotating else QColor("#1e1e1e"))
            p.drawEllipse(QPointF(0.0, -hh - canvas._ROT_STEM_PX), canvas._ROT_KNOB_R, canvas._ROT_KNOB_R)
        p.restore()

        tag = canvas._frame_annotations.get(box.index, box.label())
        p.setFont(QFont(MONO_FONT, 8, QFont.Bold))
        fm = QFontMetricsF(p.font())
        tw = min(
            fm.horizontalAdvance(tag) + 8,
            max(24.0, hw * 2.0 - 4.0) if abs(rot) < 1e-4 else fm.horizontalAdvance(tag) + 8,
        )
        tl = canvas._from_local_px(-hw, -hh, center, rot)
        lx_p = max(bed.left() + 1.0, min(bed.right() - tw - 1.0, tl.x() + 2.0))
        ly_p = max(bed.top() + 1.0, min(bed.bottom() - 17.0, tl.y() + 2.0))
        lbl_rect = QRectF(lx_p, ly_p, tw, 16.0)
        p.fillRect(lbl_rect, QColor(22, 22, 22, 215))
        p.setPen(QColor(TEXT_PRIMARY) if box.enabled else QColor(TEXT_SECONDARY))
        p.drawText(lbl_rect.adjusted(3, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, tag)

        if is_primary and canvas._drag_mode == "rotate":
            kp = canvas._rot_knob_px(box, bed)
            cnt = len(sel_set)
            ang_txt = f"{rot:+.1f}° ({cnt}개)" if cnt > 1 else f"{rot:+.1f}°"
            aw = fm.horizontalAdvance(ang_txt) + 10.0
            ang_rect = QRectF(kp.x() + 10.0, kp.y() - 9.0, aw, 18.0)
            p.fillRect(ang_rect, QColor(22, 22, 22, 230))
            p.setPen(QPen(QColor(TEXT_PRIMARY), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRect(ang_rect)
            p.setPen(QColor("#ffffff"))
            p.drawText(ang_rect, Qt.AlignCenter, ang_txt)

    if canvas._drag_mode == "new" and canvas._new_box_anchor_mm and canvas._new_box_curr_mm:
        x0 = min(canvas._new_box_anchor_mm.x(), canvas._new_box_curr_mm.x())
        x1 = max(canvas._new_box_anchor_mm.x(), canvas._new_box_curr_mm.x())
        y0 = min(canvas._new_box_anchor_mm.y(), canvas._new_box_curr_mm.y())
        y1 = max(canvas._new_box_anchor_mm.y(), canvas._new_box_curr_mm.y())
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#facc15"), 1.5, Qt.DashLine))
        p.drawRect(canvas._box_to_rect(FrameBox(0, x0, y0, max(0.5, x1 - x0), max(0.5, y1 - y0)), bed))

    if canvas._optics_badge_text:
        p.setFont(QFont(UI_FONT, 8, QFont.DemiBold))
        fm = QFontMetricsF(p.font())
        pw = min(max(40.0, bed.width() - 16.0), fm.horizontalAdvance(canvas._optics_badge_text) + 28.0)
        ph = max(20.0, fm.height() + 6.0)
        pill = QRectF(bed.right() - pw - 8.0, bed.top() + 8.0, pw, ph)
        acc = QColor(canvas._optics_badge_accent)
        acc = acc if acc.isValid() else QColor(TEXT_PRIMARY)
        p.setBrush(QColor(22, 22, 22, 225))
        p.setPen(QPen(QColor("#4a4a4a"), 1.0))
        p.drawRoundedRect(pill, 3.0, 3.0)
        p.setBrush(acc)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(pill.left() + 10.0, pill.center().y()), 3.0, 3.0)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor(TEXT_PRIMARY))
        txt = fm.elidedText(canvas._optics_badge_text, Qt.ElideRight, max(12.0, pw - 26.0))
        p.drawText(pill.adjusted(18.0, 0.0, -8.0, 0.0), Qt.AlignVCenter | Qt.AlignLeft, txt)
