# SPDX-License-Identifier: GPL-3.0-or-later
"""Automatic frame-edge detection and snapping on Epson flatbed overview images."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Optional

import cv2
import numpy as np

from .frame_geometry import MIN_FRAME_SIZE_MM, clamp_rotated_move_mm, frame_center_mm, frame_corners_mm
from .models import FrameBox


@dataclass(frozen=True)
class AutoFitResult:
    """Result summary returned by auto_fit_frame_box / auto_fit_frames."""

    box: FrameBox
    changed: bool
    reason: str
    detected_edges: tuple[bool, bool, bool, bool] = (False, False, False, False)


def _clone_box(box: FrameBox) -> FrameBox:
    return FrameBox(
        index=int(box.index),
        x_mm=float(box.x_mm),
        y_mm=float(box.y_mm),
        w_mm=float(box.w_mm),
        h_mm=float(box.h_mm),
        enabled=bool(box.enabled),
        rotation_deg=float(getattr(box, "rotation_deg", 0.0) or 0.0),
    )


def _to_luminance_f32(img: np.ndarray) -> np.ndarray:
    """Convert uint8/uint16/float RGB or gray image to float32 luminance in [0.0, 1.0]."""
    arr = np.asarray(img)
    if arr.dtype == np.uint16:
        scale = np.float32(1.0 / 65535.0)
    elif arr.dtype == np.uint8:
        scale = np.float32(1.0 / 255.0)
    else:
        scale = np.float32(1.0)
    if arr.ndim == 2:
        lum = arr.astype(np.float32) * scale
    else:
        rgb = arr[..., :3].astype(np.float32) * scale
        lum = np.float32(0.299) * rgb[..., 0] + np.float32(0.587) * rgb[..., 1] + np.float32(0.114) * rgb[..., 2]
    return np.clip(lum, np.float32(0.0), np.float32(1.0))


def _gaussian_1d(arr: np.ndarray, sigma: float) -> np.ndarray:
    """Smooth a 1D float32 array with an odd Gaussian kernel using edge replication."""
    n = int(arr.size)
    if n < 3 or sigma <= 0.15:
        return arr.astype(np.float32, copy=True)
    ksize = max(3, int(round(sigma * 6.0)) | 1)
    if ksize > n * 2 - 1:
        ksize = max(3, (n * 2 - 1) | 1)
    blurred = cv2.GaussianBlur(
        arr.astype(np.float32).reshape(1, n),
        (ksize, 1),
        sigmaX=float(sigma),
        sigmaY=0.0,
        borderType=cv2.BORDER_REPLICATE,
    )
    return blurred.reshape(n)


def _morph_1d_close_open(mask: np.ndarray, ksize: int) -> np.ndarray:
    """Apply light 1D morphological closing then opening to a boolean mask."""
    k = max(1, min(11, int(ksize)))
    if k <= 1 or mask.size < 3:
        return mask.copy()
    u8 = (mask.astype(np.uint8) * 255).reshape(1, -1)
    kernel = np.ones((1, k), dtype=np.uint8)
    u8 = cv2.morphologyEx(u8, cv2.MORPH_CLOSE, kernel)
    u8 = cv2.morphologyEx(u8, cv2.MORPH_OPEN, kernel)
    return (u8.reshape(-1) > 127)


def _parabolic_peak_offset(vals: np.ndarray, idx: int) -> float:
    """Sub-pixel parabolic peak refinement in (-0.5, 0.5)."""
    if idx <= 0 or idx >= vals.size - 1:
        return 0.0
    y0 = float(vals[idx - 1])
    y1 = float(vals[idx])
    y2 = float(vals[idx + 1])
    denom = y0 - 2.0 * y1 + y2
    if abs(denom) < 1e-6:
        return 0.0
    return max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))


def _refine_edge_with_gradient(
    edge_idx: int,
    grad: np.ndarray,
    med_lum: np.ndarray,
    interior_med: float,
    *,
    is_start: bool,
    search_rad: int,
    min_grad: float = 0.012,
) -> float:
    """Snap a coarse run boundary to the strongest matching-sign gradient peak."""
    n = int(grad.size)
    if n < 3:
        return float(edge_idx)
    if is_start:
        b_idx = max(0, edge_idx - 1)
        barrier_is_dark = float(med_lum[b_idx]) < interior_med
        sign = 1.0 if barrier_is_dark else -1.0
    else:
        b_idx = min(n - 1, edge_idx + 1)
        barrier_is_dark = float(med_lum[b_idx]) < interior_med
        sign = -1.0 if barrier_is_dark else 1.0

    lo = max(0, edge_idx - search_rad)
    hi = min(n - 1, edge_idx + search_rad)
    window = grad[lo : hi + 1] * np.float32(sign)
    if window.size == 0:
        return float(edge_idx)
    rel_best = int(np.argmax(window))
    peak_val = float(window[rel_best])
    if peak_val < min_grad:
        return float(edge_idx)
    abs_best = lo + rel_best
    offset = _parabolic_peak_offset(grad * np.float32(sign), abs_best)
    return max(0.0, min(float(n - 1), float(abs_best) + offset))


def _detect_axis_edges(
    patch_lum: np.ndarray,
    patch_valid: np.ndarray,
    orig_start_px: float,
    orig_end_px: float,
    band_start_px: int,
    band_end_px: int,
    ppm: float,
    *,
    axis: int,
    film_type: str,
    option_unit: str,
) -> tuple[float, float, bool, bool]:
    """Detect film-to-barrier boundaries along axis (0=X/horizontal, 1=Y/vertical)."""
    if axis == 0:
        # Columns vary along X; rows are the orthogonal band.
        r0 = max(0, min(patch_lum.shape[0] - 1, int(band_start_px)))
        r1 = max(r0 + 1, min(patch_lum.shape[0], int(band_end_px)))
        band_lum = patch_lum[r0:r1, :].T  # (N_axis, N_band)
        band_val = patch_valid[r0:r1, :].T
    else:
        # Rows vary along Y; columns are the orthogonal band.
        c0 = max(0, min(patch_lum.shape[1] - 1, int(band_start_px)))
        c1 = max(c0 + 1, min(patch_lum.shape[1], int(band_end_px)))
        band_lum = patch_lum[:, c0:c1]  # (N_axis, N_band)
        band_val = patch_valid[:, c0:c1]

    n_axis = int(band_lum.shape[0])
    if n_axis < 6:
        return orig_start_px, orig_end_px, False, False

    valid_bool = band_val > 0.5
    valid_frac = valid_bool.mean(axis=1).astype(np.float32)
    valid_ok = valid_frac >= 0.5

    if not np.any(valid_ok):
        return orig_start_px, orig_end_px, False, False

    med_lum = np.zeros(n_axis, dtype=np.float32)
    p20_lum = np.zeros(n_axis, dtype=np.float32)
    p80_lum = np.zeros(n_axis, dtype=np.float32)
    all_valid_rows = np.all(valid_bool, axis=1)
    if np.any(all_valid_rows):
        pcts = np.percentile(band_lum[all_valid_rows], [20.0, 50.0, 80.0], axis=1)
        p20_lum[all_valid_rows] = pcts[0].astype(np.float32)
        med_lum[all_valid_rows] = pcts[1].astype(np.float32)
        p80_lum[all_valid_rows] = pcts[2].astype(np.float32)
    for i in np.flatnonzero(valid_ok & ~all_valid_rows):
        vals = band_lum[i, valid_bool[i]]
        if vals.size > 0:
            p20_v, med_v, p80_v = np.percentile(vals, [20.0, 50.0, 80.0])
            p20_lum[i] = float(p20_v)
            med_lum[i] = float(med_v)
            p80_lum[i] = float(p80_v)
    iqr = np.maximum(np.float32(0.0), p80_lum - p20_lum)

    smooth_lum = _gaussian_1d(med_lum, sigma=max(1.0, 0.25 * ppm))
    grad = np.gradient(smooth_lum).astype(np.float32)

    orig_span = max(2.0, float(orig_end_px - orig_start_px))
    mid0 = max(0, min(n_axis - 1, int(round(orig_start_px + 0.25 * orig_span))))
    mid1 = max(mid0 + 1, min(n_axis, int(round(orig_end_px - 0.25 * orig_span))))
    mid_valid = valid_ok[mid0:mid1]
    if not np.any(mid_valid):
        return orig_start_px, orig_end_px, False, False

    mid_med = med_lum[mid0:mid1][mid_valid]
    mid_iqr = iqr[mid0:mid1][mid_valid]
    mid_film_like = (mid_med > 0.035) & (mid_med < 0.85)
    if np.any(mid_film_like):
        interior_med = float(np.median(mid_med[mid_film_like]))
        interior_iqr = float(np.median(mid_iqr[mid_film_like]))
    else:
        interior_med = float(np.median(mid_med))
        interior_iqr = float(np.median(mid_iqr))

    is_barrier = (~valid_ok) | (med_lum <= 0.025)

    ft = str(film_type or "color_negative").strip().lower()
    opt = str(option_unit or "tpu").strip().lower()

    bg_dark = float(np.percentile(med_lum[valid_ok], 5.0))
    if bg_dark < 0.08 and interior_med > bg_dark + 0.04:
        dark_thr = max(0.030, min(0.14, bg_dark + 0.30 * min(0.30, interior_med - bg_dark)))
        is_barrier |= (med_lum <= dark_thr)

    if opt == "flatbed":
        is_barrier |= (med_lum >= 0.85) & (iqr <= 0.04)
        is_barrier |= (med_lum <= 0.08) & (iqr <= 0.04)
    else:
        # Bare glass light leak in TPU modes.
        is_barrier |= (med_lum >= 0.85)
        if ft in ("color_negative", "bw_negative"):
            cand = (
                valid_ok
                & (med_lum < 0.85)
                & (med_lum > interior_med + 0.04)
                & (iqr <= max(0.035, 0.28 * interior_iqr))
            )
            min_cand = max(2, int(round(0.6 * ppm)))
            if int(np.count_nonzero(cand)) >= min_cand:
                rebate_lum = float(np.percentile(med_lum[cand], 70.0))
                if rebate_lum > interior_med + 0.045:
                    is_rebate = (
                        valid_ok
                        & (med_lum >= rebate_lum - 0.030)
                        & (med_lum < 0.85)
                        & (iqr <= max(0.040, 0.32 * interior_iqr))
                    )
                    is_barrier |= is_rebate

    is_film = _morph_1d_close_open(~is_barrier, ksize=max(1, int(round(0.4 * ppm))))
    # Re-enforce out-of-bed pixels as non-film after closing.
    is_film &= valid_ok

    # Find contiguous True runs and pick the one with largest overlap with original frame span.
    padded = np.concatenate(([False], is_film, [False]))
    starts = np.flatnonzero(padded[1:] & ~padded[:-1])
    ends = np.flatnonzero(~padded[1:] & padded[:-1]) - 1
    if starts.size == 0:
        return orig_start_px, orig_end_px, False, False

    best_ov = 0.0
    best_pair: Optional[tuple[int, int]] = None
    for ra, rb in zip(starts.tolist(), ends.tolist()):
        ov = max(0.0, min(float(rb + 1), orig_end_px) - max(float(ra), orig_start_px))
        if ov > best_ov:
            best_ov = ov
            best_pair = (ra, rb)

    if best_pair is None or best_ov < 0.25 * orig_span:
        return orig_start_px, orig_end_px, False, False

    ra, rb = best_pair
    found_a = ra > 0
    found_b = rb < (n_axis - 1)
    search_rad = max(2, int(round(1.2 * ppm)))

    edge_a = (
        _refine_edge_with_gradient(ra, grad, med_lum, interior_med, is_start=True, search_rad=search_rad)
        if found_a
        else float(orig_start_px)
    )
    edge_b = (
        _refine_edge_with_gradient(rb, grad, med_lum, interior_med, is_start=False, search_rad=search_rad)
        if found_b
        else float(orig_end_px)
    )
    if found_a and found_b and edge_b <= edge_a + 1.0:
        return orig_start_px, orig_end_px, False, False
    return edge_a, edge_b, found_a, found_b


def auto_fit_frame_box(
    overview_rgb: np.ndarray,
    box: FrameBox,
    bed_w_mm: float,
    bed_h_mm: float,
    *,
    film_type: str = "color_negative",
    inset_mm: float = 0.4,
    option_unit: str = "tpu",
    search_pad_frac: float = 0.25,
    min_scale: float = 0.50,
    max_scale: float = 1.30,
) -> AutoFitResult:
    """Detect film edges around box on overview_rgb and snap it cleanly inside the borders."""
    orig = _clone_box(box)
    if overview_rgb is None or overview_rgb.size == 0 or overview_rgb.ndim not in (2, 3):
        return AutoFitResult(box=orig, changed=False, reason="invalid_image")

    w0 = float(orig.w_mm)
    h0 = float(orig.h_mm)
    bw = max(1.0, float(bed_w_mm))
    bh = max(1.0, float(bed_h_mm))
    if w0 < MIN_FRAME_SIZE_MM or h0 < MIN_FRAME_SIZE_MM:
        return AutoFitResult(box=orig, changed=False, reason="invalid_image")

    lum = _to_luminance_f32(overview_rgb)
    img_h, img_w = lum.shape[:2]
    if img_h < 16 or img_w < 16:
        return AutoFitResult(box=orig, changed=False, reason="invalid_image")

    ppm_x = float(img_w) / bw
    ppm_y = float(img_h) / bh
    ppm_avg = 0.5 * (ppm_x + ppm_y)

    pad_x = max(4.0, min(14.0, w0 * float(search_pad_frac)))
    pad_y = max(4.0, min(14.0, h0 * float(search_pad_frac)))
    pw_mm = w0 + 2.0 * pad_x
    ph_mm = h0 + 2.0 * pad_y

    dst_w = max(24, int(round(pw_mm * ppm_x)))
    dst_h = max(24, int(round(ph_mm * ppm_y)))

    cx_mm, cy_mm = frame_center_mm(orig)
    rot = float(orig.rotation_deg)
    px = cx_mm / bw * float(img_w) - 0.5
    py = cy_mm / bh * float(img_h) - 0.5

    mat = cv2.getRotationMatrix2D((px, py), rot, 1.0)
    mat[0, 2] += (dst_w - 1) * 0.5 - px
    mat[1, 2] += (dst_h - 1) * 0.5 - py

    patch_lum = cv2.warpAffine(
        lum,
        mat,
        (dst_w, dst_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0.0,
    )
    ones = np.ones((img_h, img_w), dtype=np.float32)
    patch_valid = cv2.warpAffine(
        ones,
        mat,
        (dst_w, dst_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0.0,
    )

    center_x_px = (dst_w - 1) * 0.5
    center_y_px = (dst_h - 1) * 0.5
    orig_l_px = center_x_px - (w0 * 0.5) * ppm_x
    orig_r_px = center_x_px + (w0 * 0.5) * ppm_x
    orig_t_px = center_y_px - (h0 * 0.5) * ppm_y
    orig_b_px = center_y_px + (h0 * 0.5) * ppm_y

    # Pass 1: X edges using central 60% of original Y span.
    y_band_lo = int(round(orig_t_px + 0.20 * (orig_b_px - orig_t_px)))
    y_band_hi = int(round(orig_b_px - 0.20 * (orig_b_px - orig_t_px)))
    xl_px, xr_px, found_l, found_r = _detect_axis_edges(
        patch_lum,
        patch_valid,
        orig_l_px,
        orig_r_px,
        y_band_lo,
        y_band_hi,
        ppm_x,
        axis=0,
        film_type=film_type,
        option_unit=option_unit,
    )

    # Pass 1: Y edges using central 70% of Pass-1 X span (if detected) else central 60% of original X span.
    if found_l or found_r:
        bx0 = xl_px if found_l else orig_l_px
        bx1 = xr_px if found_r else orig_r_px
        x_band_lo = int(round(bx0 + 0.15 * (bx1 - bx0)))
        x_band_hi = int(round(bx1 - 0.15 * (bx1 - bx0)))
    else:
        x_band_lo = int(round(orig_l_px + 0.20 * (orig_r_px - orig_l_px)))
        x_band_hi = int(round(orig_r_px - 0.20 * (orig_r_px - orig_l_px)))
    yt_px, yb_px, found_t, found_b = _detect_axis_edges(
        patch_lum,
        patch_valid,
        orig_t_px,
        orig_b_px,
        x_band_lo,
        x_band_hi,
        ppm_y,
        axis=1,
        film_type=film_type,
        option_unit=option_unit,
    )

    # Pass 2: re-run X if Y shifted by more than 1.5 mm.
    y_moved_mm = max(
        abs(yt_px - orig_t_px) / max(1e-6, ppm_y) if found_t else 0.0,
        abs(yb_px - orig_b_px) / max(1e-6, ppm_y) if found_b else 0.0,
    )
    if y_moved_mm > 1.5:
        by0 = yt_px if found_t else orig_t_px
        by1 = yb_px if found_b else orig_b_px
        y_band2_lo = int(round(by0 + 0.15 * (by1 - by0)))
        y_band2_hi = int(round(by1 - 0.15 * (by1 - by0)))
        xl_px, xr_px, found_l, found_r = _detect_axis_edges(
            patch_lum,
            patch_valid,
            orig_l_px,
            orig_r_px,
            y_band2_lo,
            y_band2_hi,
            ppm_x,
            axis=0,
            film_type=film_type,
            option_unit=option_unit,
        )

    any_raw_edge_found = found_l or found_r or found_t or found_b
    if not any_raw_edge_found:
        return AutoFitResult(box=orig, changed=False, reason="unchanged_no_edge")

    inset = max(0.0, min(5.0, float(inset_mm)))
    l_mm = ((xl_px - center_x_px) / ppm_x + inset) if found_l else (-w0 * 0.5)
    r_mm = ((xr_px - center_x_px) / ppm_x - inset) if found_r else (w0 * 0.5)
    t_mm = ((yt_px - center_y_px) / ppm_y + inset) if found_t else (-h0 * 0.5)
    b_mm = ((yb_px - center_y_px) / ppm_y - inset) if found_b else (h0 * 0.5)

    # Defensive clamping per axis.
    min_w = max(MIN_FRAME_SIZE_MM, w0 * float(min_scale))
    max_w = min(bw, w0 * float(max_scale))
    new_w = r_mm - l_mm
    shift_lx = 0.5 * (l_mm + r_mm)
    if (found_l or found_r) and not (min_w <= new_w <= max_w and abs(shift_lx) <= w0 * 0.45):
        l_mm, r_mm = -w0 * 0.5, w0 * 0.5
        found_l = found_r = False

    min_h = max(MIN_FRAME_SIZE_MM, h0 * float(min_scale))
    max_h = min(bh, h0 * float(max_scale))
    new_h = b_mm - t_mm
    shift_ly = 0.5 * (t_mm + b_mm)
    if (found_t or found_b) and not (min_h <= new_h <= max_h and abs(shift_ly) <= h0 * 0.45):
        t_mm, b_mm = -h0 * 0.5, h0 * 0.5
        found_t = found_b = False

    if not (found_l or found_r or found_t or found_b):
        return AutoFitResult(box=orig, changed=False, reason="clamped_rejected")

    new_w = r_mm - l_mm
    new_h = b_mm - t_mm
    shift_lx = 0.5 * (l_mm + r_mm)
    shift_ly = 0.5 * (t_mm + b_mm)

    rad = math.radians(rot)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    ncx = cx_mm + shift_lx * cos_a - shift_ly * sin_a
    ncy = cy_mm + shift_lx * sin_a + shift_ly * cos_a

    if abs(rot) < 1e-4:
        x0 = max(0.0, ncx - new_w * 0.5)
        y0 = max(0.0, ncy - new_h * 0.5)
        x1 = min(bw, ncx + new_w * 0.5)
        y1 = min(bh, ncy + new_h * 0.5)
        final_w = x1 - x0
        final_h = y1 - y0
        if not (min_w <= final_w <= max_w and min_h <= final_h <= max_h):
            return AutoFitResult(box=orig, changed=False, reason="clamped_rejected")
        cand = FrameBox(
            index=orig.index,
            x_mm=round(x0, 2),
            y_mm=round(y0, 2),
            w_mm=round(final_w, 2),
            h_mm=round(final_h, 2),
            enabled=orig.enabled,
            rotation_deg=orig.rotation_deg,
        )
    else:
        cand = FrameBox(
            index=orig.index,
            x_mm=round(ncx - new_w * 0.5, 2),
            y_mm=round(ncy - new_h * 0.5, 2),
            w_mm=round(new_w, 2),
            h_mm=round(new_h, 2),
            enabled=orig.enabled,
            rotation_deg=orig.rotation_deg,
        )
        tol = 0.05
        corners = frame_corners_mm(cand)
        if any(cx_k < -tol or cy_k < -tol or cx_k > bw + tol or cy_k > bh + tol for cx_k, cy_k in corners):
            clamped_x, clamped_y = clamp_rotated_move_mm(cand, 0.0, 0.0, bw, bh)
            cand.x_mm = clamped_x
            cand.y_mm = clamped_y
            corners = frame_corners_mm(cand)
            if any(cx_k < -tol or cy_k < -tol or cx_k > bw + tol or cy_k > bh + tol for cx_k, cy_k in corners):
                return AutoFitResult(box=orig, changed=False, reason="clamped_rejected")

    _ = ppm_avg
    max_delta = max(
        abs(cand.x_mm - orig.x_mm),
        abs(cand.y_mm - orig.y_mm),
        abs(cand.w_mm - orig.w_mm),
        abs(cand.h_mm - orig.h_mm),
    )
    if max_delta < 0.05:
        return AutoFitResult(
            box=orig,
            changed=False,
            reason="unchanged_minor",
            detected_edges=(found_l, found_r, found_t, found_b),
        )
    return AutoFitResult(
        box=cand,
        changed=True,
        reason="fitted",
        detected_edges=(found_l, found_r, found_t, found_b),
    )


def auto_fit_frames(
    overview_rgb: np.ndarray,
    frames: list[FrameBox],
    bed_w_mm: float,
    bed_h_mm: float,
    *,
    target_indices: Optional[Iterable[int]] = None,
    film_type: str = "color_negative",
    inset_mm: float = 0.4,
    option_unit: str = "tpu",
) -> tuple[list[FrameBox], list[AutoFitResult]]:
    """Run auto_fit_frame_box across all frames or a specified subset of list indices."""
    targets = None if target_indices is None else {int(i) for i in target_indices}
    fitted: list[FrameBox] = []
    results: list[AutoFitResult] = []
    for idx, box in enumerate(frames):
        if targets is not None and idx not in targets:
            cloned = _clone_box(box)
            fitted.append(cloned)
            results.append(AutoFitResult(box=cloned, changed=False, reason="unchanged_no_edge"))
            continue
        res = auto_fit_frame_box(
            overview_rgb,
            box,
            bed_w_mm,
            bed_h_mm,
            film_type=film_type,
            inset_mm=inset_mm,
            option_unit=option_unit,
        )
        fitted.append(res.box)
        results.append(res)
    return fitted, results
