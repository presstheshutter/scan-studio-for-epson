# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure geometry, AABB calculation, and rotated RGB/IR crop helpers for FrameBox."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Optional, Sequence

import cv2
import numpy as np

from .esci2 import mm_to_epson_px
from .i18n import tr
from .models import FrameBox, ScanResult
from .view_transform import disp_delta_to_bed_delta_mm, normalize_view_rotation_deg


class ScanCoordinateError(ValueError):
    """Raised when a requested scan window or rotated frame AABB violates hardware bounds."""


MIN_FRAME_SIZE_MM: float = 2.0
MIN_SCAN_WINDOW_PX: int = 16


def validate_scan_window_mm(
    x_mm: float,
    y_mm: float,
    w_mm: float,
    h_mm: float,
    area_w_mm: float,
    area_h_mm: float,
    *,
    option_unit: str = "tpu",
    edge_tol_mm: float = 0.05,
) -> tuple[float, float, float, float]:
    """Validate an axis-aligned scan window (x, y, w, h) against physical unit bounds."""
    vals = (float(x_mm), float(y_mm), float(w_mm), float(h_mm), float(area_w_mm), float(area_h_mm))
    if not all(math.isfinite(v) for v in vals):
        raise ScanCoordinateError(
            tr("geom.nan_coords", unit=option_unit, x=x_mm, y=y_mm, w=w_mm, h=h_mm, aw=area_w_mm, ah=area_h_mm)
        )
    x, y, w, h, aw, ah = vals
    if x == 0.0:
        x = 0.0
    if y == 0.0:
        y = 0.0
    tol = max(0.0, float(edge_tol_mm))
    if x < -tol or y < -tol or w <= 0.0 or h <= 0.0:
        raise ScanCoordinateError(
            tr("geom.out_of_range", unit=option_unit, x=x, y=y, w=w, h=h, aw=aw, ah=ah)
        )
    if x + w > aw + tol or y + h > ah + tol:
        raise ScanCoordinateError(
            tr("geom.exceeds_bounds", unit=option_unit.upper(), x=x, y=y, w=w, h=h, x1=x + w, y1=y + h, aw=aw, ah=ah)
        )
    bx = max(0.0, x)
    by = max(0.0, y)
    bw = min(w, max(0.0, aw - bx))
    bh = min(h, max(0.0, ah - by))
    if bw <= 0.0 or bh <= 0.0:
        raise ScanCoordinateError(
            tr("geom.too_small_area", unit=option_unit, x=x, y=y, w=w, h=h, cx=bx, cy=by, cw=bw, ch=bh)
        )
    return (bx, by, bw, bh)


def validate_rotated_frame_scan_window(
    box: FrameBox,
    area_w_mm: float,
    area_h_mm: float,
    dpi: int,
    *,
    option_unit: str = "tpu",
    margin_mm: Optional[float] = None,
    max_aabb_ratio: float = 2.0,
    edge_tol_mm: float = 0.05,
) -> tuple[float, float, float, float]:
    """Validate a FrameBox (and its rotated AABB when rotation_deg != 0) before sending FS W."""
    vals = (float(box.x_mm), float(box.y_mm), float(box.w_mm), float(box.h_mm), float(area_w_mm), float(area_h_mm))
    if not all(math.isfinite(v) for v in vals) or box.w_mm <= 0.0 or box.h_mm <= 0.0:
        raise ScanCoordinateError(
            tr(
                "geom.bad_box",
                idx=box.index,
                x=box.x_mm,
                y=box.y_mm,
                w=box.w_mm,
                h=box.h_mm,
                rot=getattr(box, "rotation_deg", 0.0),
            )
        )
    if float(box.w_mm) < MIN_FRAME_SIZE_MM - 1e-4 or float(box.h_mm) < MIN_FRAME_SIZE_MM - 1e-4:
        raise ScanCoordinateError(
            tr("geom.below_min_mm", idx=box.index, w=box.w_mm, h=box.h_mm, min_mm=MIN_FRAME_SIZE_MM)
        )

    def _check_min_px(win: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        w_px = mm_to_epson_px(win[2], dpi)
        h_px = mm_to_epson_px(win[3], dpi)
        if w_px < MIN_SCAN_WINDOW_PX or h_px < MIN_SCAN_WINDOW_PX:
            raise ScanCoordinateError(
                tr("geom.below_min_px", idx=box.index, w_px=w_px, h_px=h_px, min_px=MIN_SCAN_WINDOW_PX, dpi=dpi)
            )
        return win

    rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(rot) < 1e-4:
        return _check_min_px(
            validate_scan_window_mm(
                box.x_mm,
                box.y_mm,
                box.w_mm,
                box.h_mm,
                area_w_mm,
                area_h_mm,
                option_unit=option_unit,
                edge_tol_mm=edge_tol_mm,
            )
        )

    tol = max(0.0, float(edge_tol_mm))
    corners = frame_corners_mm(box)
    bad_corners = [
        (round(cx_k, 2), round(cy_k, 2))
        for cx_k, cy_k in corners
        if cx_k < -tol or cy_k < -tol or cx_k > area_w_mm + tol or cy_k > area_h_mm + tol
    ]
    if bad_corners:
        raise ScanCoordinateError(
            tr(
                "geom.rot_out_of_bounds",
                idx=box.index,
                rot=rot,
                unit=option_unit.upper(),
                corners=bad_corners,
                aw=area_w_mm,
                ah=area_h_mm,
            )
        )

    ax, ay, aw, ah = compute_rotated_aabb_mm(box, area_w_mm, area_h_mm, dpi, margin_mm=margin_mm)
    rad = math.radians(rot)
    abs_cos = abs(math.cos(rad))
    abs_sin = abs(math.sin(rad))
    tight_w = float(box.w_mm) * abs_cos + float(box.h_mm) * abs_sin
    tight_h = float(box.w_mm) * abs_sin + float(box.h_mm) * abs_cos
    if aw < tight_w - tol or ah < tight_h - tol:
        raise ScanCoordinateError(
            tr(
                "geom.rot_aabb_clamped",
                idx=box.index,
                rot=rot,
                aw=aw,
                ah=ah,
                tw=tight_w,
                th=tight_h,
                x=box.x_mm,
                y=box.y_mm,
                w=box.w_mm,
                h=box.h_mm,
            )
        )

    orig_area = float(box.w_mm) * float(box.h_mm)
    aabb_area = aw * ah
    max_orig_side = max(float(box.w_mm), float(box.h_mm))
    ratio_limit = float(max_aabb_ratio)
    if (
        aabb_area > orig_area * ratio_limit
        or aw > max_orig_side * ratio_limit
        or ah > max_orig_side * ratio_limit
    ):
        raise ScanCoordinateError(
            tr(
                "geom.rot_aabb_oversized",
                idx=box.index,
                rot=rot,
                w=box.w_mm,
                h=box.h_mm,
                aw=aw,
                ah=ah,
                ratio=aabb_area / max(1e-6, orig_area),
                limit=ratio_limit,
            )
        )

    return _check_min_px(
        validate_scan_window_mm(
            ax,
            ay,
            aw,
            ah,
            area_w_mm,
            area_h_mm,
            option_unit=option_unit,
            edge_tol_mm=edge_tol_mm,
        )
    )


def normalize_angle_deg(deg: float) -> float:
    """Normalize an angle into (-180.0, 180.0], converting -0.0 to 0.0."""
    val = (float(deg) + 180.0) % 360.0 - 180.0
    if val <= -180.0:
        val += 360.0
    if abs(val) < 1e-9:
        return 0.0
    return val


def preview_base_rotation_deg(landscape: bool) -> int:
    """Return clockwise base rotation matching Tab 1 preview mode (가로=270°, 세로=0°)."""
    return 270 if bool(landscape) else 0


def compute_effective_rotation_deg(
    user_rotation_deg: int,
    landscape: bool = True,
    preview_flip_horizontal: bool = False,
    *,
    base_rotation_deg: Optional[int] = None,
) -> int:
    """Combine Tab 1 preview base rotation/mirror with user 90°/180°/270° frame rotation."""
    base = (
        normalize_view_rotation_deg(base_rotation_deg)
        if base_rotation_deg is not None
        else preview_base_rotation_deg(landscape)
    )
    user = int(user_rotation_deg)
    return ((base - user) if bool(preview_flip_horizontal) else (base + user)) % 360


def compute_effective_flip_horizontal(
    user_flip_horizontal: bool,
    preview_flip_horizontal: bool = False,
) -> bool:
    """Combine Tab 1 base horizontal mirror with per-frame flip_horizontal via XOR."""
    return bool(preview_flip_horizontal) ^ bool(user_flip_horizontal)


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
    min_size_mm: float = MIN_FRAME_SIZE_MM,
    view_rotation_deg: Optional[int] = None,
) -> tuple[float, float, float, float]:
    """Resize a (possibly rotated) FrameBox along its local screen axes while keeping the opposite edge fixed."""
    rot = float(getattr(orig, "rotation_deg", 0.0) or 0.0)
    vrot = (
        normalize_view_rotation_deg(view_rotation_deg)
        if view_rotation_deg is not None
        else (270 if landscape else 0)
    )
    scr_l = "left" in mode or mode in ("tl", "bl")
    scr_r = "right" in mode or mode in ("tr", "br")
    scr_t = "top" in mode or mode in ("tl", "tr")
    scr_b = "bottom" in mode or mode in ("bl", "br")

    if abs(rot) < 1e-4:
        dx_mm, dy_mm = disp_delta_to_bed_delta_mm(du_mm, dv_mm, vrot, flip_h=False)
        left, right = float(orig.x_mm), float(orig.x_mm + orig.w_mm)
        top, bottom = float(orig.y_mm), float(orig.y_mm + orig.h_mm)
        if vrot == 90:
            adj_l, adj_r, adj_t, adj_b = scr_t, scr_b, scr_r, scr_l
        elif vrot == 180:
            adj_l, adj_r, adj_t, adj_b = scr_r, scr_l, scr_b, scr_t
        elif vrot == 270:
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
    swapped = vrot in (90, 270)
    disp_w = float(orig.h_mm) if swapped else float(orig.w_mm)
    disp_h = float(orig.w_mm) if swapped else float(orig.h_mm)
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
    shift_dx, shift_dy = disp_delta_to_bed_delta_mm(shift_du, shift_dv, vrot, flip_h=False)
    ncx = cx0 + shift_dx
    ncy = cy0 + shift_dy
    new_w, new_h = (new_disp_h, new_disp_w) if swapped else (new_disp_w, new_disp_h)

    ncx = max(0.0, min(float(bed_w_mm), ncx))
    ncy = max(0.0, min(float(bed_h_mm), ncy))
    return (
        round(ncx - new_w * 0.5, 2),
        round(ncy - new_h * 0.5, 2),
        round(new_w, 2),
        round(new_h, 2),
    )


def extract_overview_frame_crop(
    overview_rgb: np.ndarray,
    box: FrameBox,
    bed_w_mm: float,
    bed_h_mm: float,
    *,
    inner_margin_frac: float = 0.12,
    out_size: int = 128,
) -> Optional[np.ndarray]:
    """Extract a pre-trimmed, optionally un-rotated interior crop of a FrameBox from an overview image."""
    if overview_rgb is None or overview_rgb.size == 0 or overview_rgb.ndim < 2:
        return None
    h_px, w_px = overview_rgb.shape[:2]
    bw = max(1.0, float(bed_w_mm))
    bh = max(1.0, float(bed_h_mm))
    m_frac = max(0.0, min(0.35, float(inner_margin_frac)))
    target_sz = max(16, int(out_size))

    rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(rot) >= 0.05:
        cx_mm, cy_mm = frame_center_mm(box)
        inner_w_mm = max(0.0, float(box.w_mm) * (1.0 - 2.0 * m_frac))
        inner_h_mm = max(0.0, float(box.h_mm) * (1.0 - 2.0 * m_frac))
        dst_w = int(round(inner_w_mm / bw * w_px))
        dst_h = int(round(inner_h_mm / bh * h_px))
        if dst_w < 4 or dst_h < 4:
            return None
        px = cx_mm / bw * w_px - 0.5
        py = cy_mm / bh * h_px - 0.5
        mat = cv2.getRotationMatrix2D((px, py), rot, 1.0)
        mat[0, 2] += (dst_w - 1) * 0.5 - px
        mat[1, 2] += (dst_h - 1) * 0.5 - py
        src = np.ascontiguousarray(overview_rgb)
        if src.dtype == np.uint16:
            warped = cv2.warpAffine(
                src.astype(np.float32),
                mat,
                (dst_w, dst_h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            crop = np.clip(np.rint(warped), 0.0, 65535.0).astype(np.uint16)
        else:
            crop = cv2.warpAffine(
                src,
                mat,
                (dst_w, dst_h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
        return cv2.resize(crop, (target_sz, target_sz), interpolation=cv2.INTER_AREA)

    mx = float(box.w_mm) * m_frac
    my = float(box.h_mm) * m_frac
    c0 = max(0, min(w_px - 1, int(round((float(box.x_mm) + mx) / bw * w_px))))
    c1 = max(c0 + 1, min(w_px, int(round((float(box.x_mm) + float(box.w_mm) - mx) / bw * w_px))))
    r0 = max(0, min(h_px - 1, int(round((float(box.y_mm) + my) / bh * h_px))))
    r1 = max(r0 + 1, min(h_px, int(round((float(box.y_mm) + float(box.h_mm) - my) / bh * h_px))))
    if (r1 - r0) < 4 or (c1 - c0) < 4:
        return None
    return cv2.resize(overview_rgb[r0:r1, c0:c1], (target_sz, target_sz), interpolation=cv2.INTER_AREA)


DEFAULT_RGB_BATCH_BUDGET_BYTES: int = 700 * 1024 * 1024  # 700 MiB
DEFAULT_MAX_BATCH_CHUNK_FRAMES: int = 12


def estimate_rgb_frame_bytes(w_mm: float, h_mm: float, dpi: int, *, channels: int = 3) -> int:
    """Estimate raw 16-bit linear frame size in bytes (3-channel RGB or 1-channel Grayscale)."""
    use_dpi = max(100, int(dpi))
    ch = max(1, int(channels))
    return mm_to_epson_px(w_mm, use_dpi) * mm_to_epson_px(h_mm, use_dpi) * ch * 2


def plan_two_phase_ir_chunks(
    windows_mm: Sequence[tuple[float, float, float, float]],
    dpi: int,
    *,
    budget_bytes: int = DEFAULT_RGB_BATCH_BUDGET_BYTES,
    max_chunk_frames: int = DEFAULT_MAX_BATCH_CHUNK_FRAMES,
    channels: int = 3,
) -> list[list[int]]:
    """Pack consecutive frame indices into RAM-budgeted chunks for 2-phase (RGB->IR) scanning."""
    if not windows_mm:
        return []
    budget = max(1, int(budget_bytes))
    max_frames = max(1, int(max_chunk_frames))
    chunks: list[list[int]] = []
    cur: list[int] = []
    cur_bytes = 0
    for idx, (_x, _y, w_mm, h_mm) in enumerate(windows_mm):
        f_bytes = estimate_rgb_frame_bytes(w_mm, h_mm, dpi, channels=channels)
        if cur and (len(cur) >= max_frames or cur_bytes + f_bytes > budget):
            chunks.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(idx)
        cur_bytes += f_bytes
    if cur:
        chunks.append(cur)
    return chunks


DEFAULT_STRIP_ONESHOT_BUDGET_BYTES: int = 350 * 1024 * 1024  # 350 MiB
DEFAULT_NON_IR_STRIP_BUDGET_BYTES: int = 120 * 1024 * 1024  # 120 MiB
DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM: float = 115.0  # keep 120 6x6/6x7 non-IR frames per-cut while still grouping 35mm
MAX_ESCI2_PASS_BYTES: int = 0xE000_0000
DEFAULT_STRIP_MIN_FILL_RATIO: float = 0.60
DEFAULT_STRIP_MIN_X_OVERLAP: float = 0.65
DEFAULT_STRIP_MAX_WIDTH_GROWTH: float = 1.25


@dataclass(frozen=True)
class StripScanGroup:
    """One vertical-strip scan pass covering 1 or more X-aligned frame windows."""

    frame_positions: list[int]
    union_window_mm: tuple[float, float, float, float]


def plan_vertical_strip_groups(
    windows_mm: Sequence[tuple[float, float, float, float]],
    dpi: int,
    area_w_mm: float,
    area_h_mm: float,
    *,
    option_unit: str = "tpu",
    budget_bytes: int = DEFAULT_STRIP_ONESHOT_BUDGET_BYTES,
    min_fill_ratio: float = DEFAULT_STRIP_MIN_FILL_RATIO,
    channels: int = 3,
    max_height_mm: Optional[float] = None,
) -> list[StripScanGroup]:
    """Group X-aligned consecutive frames into RAM-budgeted vertical one-shot strip passes."""
    if not windows_mm:
        return []
    eff_budget = max(1, min(int(budget_bytes), MAX_ESCI2_PASS_BYTES))

    # 1. Bucket frames into X-aligned vertical columns preserving first-seen order.
    columns: list[list[object]] = []  # [col_x0, col_x1, list[int]]
    for idx, (x, _y, w, _h) in enumerate(windows_mm):
        x0 = float(x)
        x1 = x0 + float(w)
        matched = False
        for col in columns:
            cx0 = float(col[0])  # type: ignore[arg-type]
            cx1 = float(col[1])  # type: ignore[arg-type]
            col_w = max(1e-6, cx1 - cx0)
            ov_x = min(cx1, x1) - max(cx0, x0)
            merged_w = max(cx1, x1) - min(cx0, x0)
            if (
                ov_x >= min(col_w, float(w)) * DEFAULT_STRIP_MIN_X_OVERLAP
                and merged_w <= max(col_w, float(w)) * DEFAULT_STRIP_MAX_WIDTH_GROWTH
            ):
                col[0] = min(cx0, x0)
                col[1] = max(cx1, x1)
                col[2].append(idx)  # type: ignore[union-attr]
                matched = True
                break
        if not matched:
            columns.append([x0, x1, [idx]])

    # 2. Within each column (sorted top-to-bottom), greedily merge within RAM/fill/bounds limits.
    groups: list[StripScanGroup] = []
    for _cx0, _cx1, pos_list in columns:
        sorted_pos = sorted(pos_list, key=lambda i: float(windows_mm[i][1]))  # type: ignore[arg-type]
        cur_pos: list[int] = []
        cur_area = 0.0
        cur_win: Optional[tuple[float, float, float, float]] = None

        for pos in sorted_pos:
            fx, fy, fw, fh = (float(v) for v in windows_mm[pos])
            f_area = max(0.0, fw * fh)
            if not cur_pos or cur_win is None:
                cur_pos = [pos]
                cur_area = f_area
                cur_win = (fx, fy, fw, fh)
                continue

            ux0 = min(cur_win[0], fx)
            uy0 = min(cur_win[1], fy)
            ux1 = max(cur_win[0] + cur_win[2], fx + fw)
            uy1 = max(cur_win[1] + cur_win[3], fy + fh)
            uw = ux1 - ux0
            uh = uy1 - uy0
            union_area = max(1e-6, uw * uh)
            est_bytes = estimate_rgb_frame_bytes(uw, uh, dpi, channels=channels)
            fill_ok = ((cur_area + f_area) / union_area) >= float(min_fill_ratio)
            height_ok = (max_height_mm is None) or (uh <= float(max_height_mm))

            valid_win: Optional[tuple[float, float, float, float]] = None
            if est_bytes <= eff_budget and fill_ok and height_ok:
                try:
                    valid_win = validate_scan_window_mm(
                        ux0, uy0, uw, uh, area_w_mm, area_h_mm, option_unit=option_unit
                    )
                except ScanCoordinateError:
                    valid_win = None

            if valid_win is not None:
                cur_pos.append(pos)
                cur_area += f_area
                cur_win = valid_win
            else:
                groups.append(StripScanGroup(frame_positions=cur_pos, union_window_mm=cur_win))
                cur_pos = [pos]
                cur_area = f_area
                cur_win = (fx, fy, fw, fh)

        if cur_pos and cur_win is not None:
            groups.append(StripScanGroup(frame_positions=cur_pos, union_window_mm=cur_win))

    return groups


def slice_scan_result_from_strip(
    strip_res: ScanResult,
    child_window_mm: tuple[float, float, float, float],
) -> ScanResult:
    """Slice an owned contiguous child ScanResult (RGB + optional IR) from a vertical strip scan."""
    fx, fy, fw, fh = (float(v) for v in child_window_mm)
    strip_h, strip_w = strip_res.rgb.shape[:2]
    px_per_mm_x = strip_w / max(1e-6, float(strip_res.w_mm))
    px_per_mm_y = strip_h / max(1e-6, float(strip_res.h_mm))

    c0 = max(0, min(strip_w - 2, int(round((fx - float(strip_res.x_mm)) * px_per_mm_x))))
    r0 = max(0, min(strip_h - 1, int(round((fy - float(strip_res.y_mm)) * px_per_mm_y))))
    target_w = max(2, mm_to_epson_px(fw, strip_res.dpi) & ~1)
    target_h = max(1, mm_to_epson_px(fh, strip_res.dpi))

    c1 = min(strip_w, c0 + target_w)
    if c1 - c0 < 2:
        c0 = max(0, c1 - 2)
    r1 = min(strip_h, r0 + target_h)
    if r1 <= r0:
        r0 = max(0, r1 - 1)

    sub_rgb = np.ascontiguousarray(strip_res.rgb[r0:r1, c0:c1].copy())
    sub_ir: Optional[np.ndarray] = None
    if strip_res.ir is not None and strip_res.ir.size > 0:
        sub_ir = np.ascontiguousarray(strip_res.ir[r0:r1, c0:c1].copy())

    ax = float(strip_res.x_mm) + c0 / px_per_mm_x
    ay = float(strip_res.y_mm) + r0 / px_per_mm_y
    aw = (c1 - c0) / px_per_mm_x
    ah = (r1 - r0) / px_per_mm_y
    return replace(
        strip_res,
        rgb=sub_rgb,
        ir=sub_ir,
        width_px=int(c1 - c0),
        height_px=int(r1 - r0),
        x_mm=ax,
        y_mm=ay,
        w_mm=aw,
        h_mm=ah,
    )
