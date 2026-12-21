# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure geometry, AABB calculation, and rotated RGB/IR crop helpers for FrameBox."""
from __future__ import annotations

from dataclasses import replace
import math
from typing import Optional

import cv2
import numpy as np

from .esci2 import mm_to_epson_px
from .models import FrameBox, ScanResult


def normalize_angle_deg(deg: float) -> float:
    """Normalize an angle into (-180.0, 180.0], converting -0.0 to 0.0."""
    val = (float(deg) + 180.0) % 360.0 - 180.0
    if val <= -180.0:
        val += 360.0
    if abs(val) < 1e-9:
        return 0.0
    return val


def frame_center_mm(box: FrameBox) -> tuple[float, float]:
    """Return the frame center (cx_mm, cy_mm) in bed coordinates."""
    return (float(box.x_mm) + float(box.w_mm) * 0.5, float(box.y_mm) + float(box.h_mm) * 0.5)


def frame_corners_mm(box: FrameBox) -> list[tuple[float, float]]:
    """Return rotated frame corners [TL, TR, BR, BL] in bed space (+rotation_deg CW)."""
    cx, cy = frame_center_mm(box)
    hw = float(box.w_mm) * 0.5
    hh = float(box.h_mm) * 0.5
    rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    rad = math.radians(rot)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    local_corners = ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
    return [
        (cx + lx * cos_a - ly * sin_a, cy + lx * sin_a + ly * cos_a)
        for lx, ly in local_corners
    ]


def compute_rotated_aabb_mm(
    box: FrameBox,
    bed_w_mm: float,
    bed_h_mm: float,
    dpi: int,
    margin_mm: Optional[float] = None,
) -> tuple[float, float, float, float]:
    """Compute a bed-clamped axis-aligned bounding box (x, y, w, h) enclosing a rotated FrameBox."""
    cx, cy = frame_center_mm(box)
    w = float(box.w_mm)
    h = float(box.h_mm)
    rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    rad = math.radians(rot)
    abs_cos = abs(math.cos(rad))
    abs_sin = abs(math.sin(rad))
    aabb_w = w * abs_cos + h * abs_sin
    aabb_h = w * abs_sin + h * abs_cos
    if margin_mm is None:
        m = max(0.5, 4.0 * 25.4 / max(100, int(dpi)))
    else:
        m = max(0.0, float(margin_mm))

    bw = max(1.0, float(bed_w_mm))
    bh = max(1.0, float(bed_h_mm))
    x0 = max(0.0, cx - aabb_w * 0.5 - m)
    y0 = max(0.0, cy - aabb_h * 0.5 - m)
    x1 = min(bw, cx + aabb_w * 0.5 + m)
    y1 = min(bh, cy + aabb_h * 0.5 + m)
    return (x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))


def extract_rotated_scan_result(res: ScanResult, box: FrameBox) -> ScanResult:
    """Straighten and center-crop a scanned AABB ScanResult (RGB + optional IR) to the upright FrameBox."""
    rot = normalize_angle_deg(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(rot) < 1e-4:
        return res

    cx, cy = frame_center_mm(box)
    src_h, src_w = res.rgb.shape[:2]
    px = ((cx - float(res.x_mm)) / max(1e-6, float(res.w_mm))) * src_w - 0.5
    py = ((cy - float(res.y_mm)) / max(1e-6, float(res.h_mm))) * src_h - 0.5

    dst_w = mm_to_epson_px(box.w_mm, res.dpi)
    dst_h = mm_to_epson_px(box.h_mm, res.dpi)

    # In Y-down image coords, positive OpenCV angle rotates CCW, cancelling +rot CW tilt on the bed.
    mat = cv2.getRotationMatrix2D((px, py), float(rot), 1.0)
    mat[0, 2] += (dst_w - 1) * 0.5 - px
    mat[1, 2] += (dst_h - 1) * 0.5 - py

    rgb_src = np.ascontiguousarray(res.rgb)
    if rgb_src.dtype == np.uint16:
        warped_rgb = cv2.warpAffine(
            rgb_src.astype(np.float32),
            mat,
            (dst_w, dst_h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        rgb_out = np.clip(np.rint(warped_rgb), 0.0, 65535.0).astype(np.uint16)
    else:
        rgb_out = cv2.warpAffine(
            rgb_src,
            mat,
            (dst_w, dst_h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )

    ir_out: Optional[np.ndarray] = None
    if res.ir is not None and res.ir.size > 0:
        ir_src = np.ascontiguousarray(res.ir)
        if ir_src.dtype == np.uint16:
            warped_ir = cv2.warpAffine(
                ir_src.astype(np.float32),
                mat,
                (dst_w, dst_h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            ir_out = np.clip(np.rint(warped_ir), 0.0, 65535.0).astype(np.uint16)
        else:
            ir_out = cv2.warpAffine(
                ir_src,
                mat,
                (dst_w, dst_h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )

    stitch_info = {**(res.stitch_info or {}), "upright": True, "pre_rotated_deg": round(rot, 2)}
    return replace(
        res,
        rgb=np.ascontiguousarray(rgb_out),
        ir=np.ascontiguousarray(ir_out) if ir_out is not None else None,
        width_px=int(dst_w),
        height_px=int(dst_h),
        x_mm=float(box.x_mm),
        y_mm=float(box.y_mm),
        w_mm=float(box.w_mm),
        h_mm=float(box.h_mm),
        stitch_info=stitch_info,
    )


def clamp_rotated_move_mm(
    orig: FrameBox,
    dx_mm: float,
    dy_mm: float,
    bed_w_mm: float,
    bed_h_mm: float,
) -> tuple[float, float]:
    """Compute clamped (x_mm, y_mm) when moving a possibly rotated FrameBox by (dx_mm, dy_mm)."""
    rot = float(getattr(orig, "rotation_deg", 0.0) or 0.0)
    rad = math.radians(rot)
    abs_cos = abs(math.cos(rad))
    abs_sin = abs(math.sin(rad))
    hw = (float(orig.w_mm) * abs_cos + float(orig.h_mm) * abs_sin) * 0.5
    hh = (float(orig.w_mm) * abs_sin + float(orig.h_mm) * abs_cos) * 0.5

    cx, cy = frame_center_mm(orig)
    ncx = cx + float(dx_mm)
    ncy = cy + float(dy_mm)

    bw = float(bed_w_mm)
    bh = float(bed_h_mm)
    if 2.0 * hw <= bw:
        ncx = max(hw, min(bw - hw, ncx))
    else:
        ncx = max(0.0, min(bw, ncx))
    if 2.0 * hh <= bh:
        ncy = max(hh, min(bh - hh, ncy))
    else:
        ncy = max(0.0, min(bh, ncy))

    return (round(ncx - float(orig.w_mm) * 0.5, 2), round(ncy - float(orig.h_mm) * 0.5, 2))


def compute_rotated_resize_box(
    orig: FrameBox,
    mode: str,
    du_mm: float,
    dv_mm: float,
    landscape: bool,
    bed_w_mm: float,
    bed_h_mm: float,
    min_size_mm: float = 8.0,
) -> tuple[float, float, float, float]:
    """Resize a (possibly rotated) FrameBox along its local screen axes while keeping the opposite edge fixed."""
    rot = float(getattr(orig, "rotation_deg", 0.0) or 0.0)
    scr_l = "left" in mode or mode in ("tl", "bl")
    scr_r = "right" in mode or mode in ("tr", "br")
    scr_t = "top" in mode or mode in ("tl", "tr")
    scr_b = "bottom" in mode or mode in ("bl", "br")

    if abs(rot) < 1e-4:
        dx_mm = -dv_mm if landscape else du_mm
        dy_mm = du_mm if landscape else dv_mm
        left, right = float(orig.x_mm), float(orig.x_mm + orig.w_mm)
        top, bottom = float(orig.y_mm), float(orig.y_mm + orig.h_mm)
        if landscape:
            adj_l, adj_r, adj_t, adj_b = scr_b, scr_t, scr_l, scr_r
        else:
            adj_l, adj_r, adj_t, adj_b = scr_l, scr_r, scr_t, scr_b
        if adj_l:
            left = max(0.0, min(right - min_size_mm, orig.x_mm + dx_mm))
        if adj_r:
            right = min(bed_w_mm, max(left + min_size_mm, orig.x_mm + orig.w_mm + dx_mm))
        if adj_t:
            top = max(0.0, min(bottom - min_size_mm, orig.y_mm + dy_mm))
        if adj_b:
            bottom = min(bed_h_mm, max(top + min_size_mm, orig.y_mm + orig.h_mm + dy_mm))
        return (round(left, 2), round(top, 2), round(right - left, 2), round(bottom - top, 2))

    # Frame dimensions in display axes (u, v)
    disp_w = float(orig.h_mm) if landscape else float(orig.w_mm)
    disp_h = float(orig.w_mm) if landscape else float(orig.h_mm)
    hw0, hh0 = disp_w * 0.5, disp_h * 0.5

    # Rotate display delta (du, dv) into frame-local coords by -rot
    rad = math.radians(rot)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    dlx = du_mm * cos_a + dv_mm * sin_a
    dly = -du_mm * sin_a + dv_mm * cos_a

    l0, r0, t0, b0 = -hw0, hw0, -hh0, hh0
    l1, r1, t1, b1 = l0, r0, t0, b0
    max_span = max(float(bed_w_mm), float(bed_h_mm))
    if scr_l:
        l1 = max(r0 - max_span, min(r0 - min_size_mm, l0 + dlx))
    if scr_r:
        r1 = min(l0 + max_span, max(l0 + min_size_mm, r0 + dlx))
    if scr_t:
        t1 = max(b0 - max_span, min(b0 - min_size_mm, t0 + dly))
    if scr_b:
        b1 = min(t0 + max_span, max(t0 + min_size_mm, b0 + dly))

    new_disp_w = r1 - l1
    new_disp_h = b1 - t1
    shift_lx = (l1 + r1) * 0.5
    shift_ly = (t1 + b1) * 0.5

    # Rotate local center shift back into display coords by +rot
    shift_du = shift_lx * cos_a - shift_ly * sin_a
    shift_dv = shift_lx * sin_a + shift_ly * cos_a

    cx0, cy0 = frame_center_mm(orig)
    if landscape:
        ncx = cx0 - shift_dv
        ncy = cy0 + shift_du
        new_w, new_h = new_disp_h, new_disp_w
    else:
        ncx = cx0 + shift_du
        ncy = cy0 + shift_dv
        new_w, new_h = new_disp_w, new_disp_h

    ncx = max(0.0, min(float(bed_w_mm), ncx))
    ncy = max(0.0, min(float(bed_h_mm), ncy))
    return (
        round(ncx - new_w * 0.5, 2),
        round(ncy - new_h * 0.5, 2),
        round(new_w, 2),
        round(new_h, 2),
    )
