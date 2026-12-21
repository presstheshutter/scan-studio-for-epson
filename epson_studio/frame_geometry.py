# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure geometry, AABB calculation, and rotated RGB/IR crop helpers for FrameBox."""
from __future__ import annotations

from dataclasses import replace
import math
from typing import Optional, Sequence

import cv2
import numpy as np

from .esci2 import mm_to_epson_px
from .models import FrameBox, ScanResult


class ScanCoordinateError(ValueError):
    """Raised when a requested scan window or rotated frame AABB violates hardware bounds."""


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
            f"비정상 좌표값(NaN/Inf): unit={option_unit}, req=({x_mm}, {y_mm}, {w_mm}, {h_mm}), "
            f"bounds=({area_w_mm}, {area_h_mm})"
        )
    x, y, w, h, aw, ah = vals
    if x == 0.0:
        x = 0.0
    if y == 0.0:
        y = 0.0
    tol = max(0.0, float(edge_tol_mm))
    if x < -tol or y < -tol or w <= 0.0 or h <= 0.0:
        raise ScanCoordinateError(
            f"스캔 좌표 범위 오류: unit={option_unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm "
            f"(조건: x>=0, y>=0, w>0, h>0, bounds={aw:.2f}×{ah:.2f} mm)"
        )
    if x + w > aw + tol or y + h > ah + tol:
        raise ScanCoordinateError(
            f"스캔 영역이 {option_unit.upper()} 물리 경계를 벗어남: "
            f"req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm, "
            f"end=({x + w:.2f}, {y + h:.2f}) mm > bounds={aw:.2f}×{ah:.2f} mm"
        )
    bx = max(0.0, x)
    by = max(0.0, y)
    bw = min(w, max(0.0, aw - bx))
    bh = min(h, max(0.0, ah - by))
    if bw <= 0.0 or bh <= 0.0:
        raise ScanCoordinateError(
            f"스캔 영역 유효 크기 부족: unit={option_unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm, "
            f"bounds={aw:.2f}×{ah:.2f} mm"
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
            f"F{box.index} 비정상 프레임 크기/좌표: "
            f"({box.x_mm}, {box.y_mm}, {box.w_mm}, {box.h_mm}), unit={option_unit}, "
            f"bounds=({area_w_mm}, {area_h_mm})"
        )

    rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(rot) < 1e-4:
        return validate_scan_window_mm(
            box.x_mm,
            box.y_mm,
            box.w_mm,
            box.h_mm,
            area_w_mm,
            area_h_mm,
            option_unit=option_unit,
            edge_tol_mm=edge_tol_mm,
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
            f"F{box.index} 회전 프레임(∠{rot:+.1f}°)이 {option_unit.upper()} 경계를 벗어나 잘림: "
            f"이탈 꼭짓점={bad_corners}, bounds={area_w_mm:.2f}×{area_h_mm:.2f} mm"
        )

    ax, ay, aw, ah = compute_rotated_aabb_mm(box, area_w_mm, area_h_mm, dpi, margin_mm=margin_mm)
    rad = math.radians(rot)
    abs_cos = abs(math.cos(rad))
    abs_sin = abs(math.sin(rad))
    tight_w = float(box.w_mm) * abs_cos + float(box.h_mm) * abs_sin
    tight_h = float(box.w_mm) * abs_sin + float(box.h_mm) * abs_cos
    if aw < tight_w - tol or ah < tight_h - tol:
        raise ScanCoordinateError(
            f"F{box.index} 회전 AABB 클램핑 잘림 감지(∠{rot:+.1f}°): "
            f"AABB={aw:.2f}×{ah:.2f} mm < 필요={tight_w:.2f}×{tight_h:.2f} mm, "
            f"bounds={area_w_mm:.2f}×{area_h_mm:.2f} mm"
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
            f"F{box.index} 회전 AABB 비정상 확대(∠{rot:+.1f}°): "
            f"원본={box.w_mm:.2f}×{box.h_mm:.2f} mm, AABB={aw:.2f}×{ah:.2f} mm "
            f"(면적비={aabb_area / max(1e-6, orig_area):.2f}x > 한도 {ratio_limit:.2f}x)"
        )

    return validate_scan_window_mm(
        ax,
        ay,
        aw,
        ah,
        area_w_mm,
        area_h_mm,
        option_unit=option_unit,
        edge_tol_mm=edge_tol_mm,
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


def compute_effective_rotation_deg(user_rotation_deg: int, landscape: bool) -> int:
    """Combine Tab 1 preview base rotation with user 90°/180°/270° frame rotation."""
    return (preview_base_rotation_deg(landscape) + int(user_rotation_deg)) % 360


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


def estimate_rgb_frame_bytes(w_mm: float, h_mm: float, dpi: int) -> int:
    """Estimate raw 16-bit linear RGB frame size in bytes."""
    use_dpi = max(100, int(dpi))
    return mm_to_epson_px(w_mm, use_dpi) * mm_to_epson_px(h_mm, use_dpi) * 3 * 2


def plan_two_phase_ir_chunks(
    windows_mm: Sequence[tuple[float, float, float, float]],
    dpi: int,
    *,
    budget_bytes: int = DEFAULT_RGB_BATCH_BUDGET_BYTES,
    max_chunk_frames: int = DEFAULT_MAX_BATCH_CHUNK_FRAMES,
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
        f_bytes = estimate_rgb_frame_bytes(w_mm, h_mm, dpi)
        if cur and (len(cur) >= max_frames or cur_bytes + f_bytes > budget):
            chunks.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(idx)
        cur_bytes += f_bytes
    if cur:
        chunks.append(cur)
    return chunks
