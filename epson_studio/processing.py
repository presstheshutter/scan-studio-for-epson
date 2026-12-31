# SPDX-License-Identifier: GPL-3.0-or-later
"""Film image processing pipeline: C-41 negative orange-mask inversion, B&W/Slide, IR dust removal & sharpening."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Optional
import cv2
import numpy as np
from PIL import Image

from .i18n import tr


# Stage 1 pooled IR->VIS registration defaults at 4000 DPI
_DEFAULT_REG_D_ROW0 = 0.0584
_DEFAULT_REG_A_R = 0.2110
_DEFAULT_REG_D_COL = -0.4071

# Stage 1 pooled 4x4 high-pass C-41 dye IR crosstalk coefficients
_DEFAULT_CROSSTALK_COEFFS = (0.04722, -0.00881, 0.00630)
_DEFAULT_CROSSTALK_R_ONLY = 0.04235

# Step 2 v3/v4 oriented ridge detection constants
V3_RIDGE_ANGLES: tuple[int, ...] = (-10, -5, 0, 5, 10)
V4_RIDGE_ANGLES_FINE: tuple[int, ...] = (-40, -30, -20, -10, -5, 0, 5, 10, 20, 30, 40)
V4_RIDGE_ANGLES_WIDE: tuple[int, ...] = (-30, -15, 0, 15, 30)
V3_CLIP_LO: float = -0.015
V3_CLIP_HI: float = 0.085
V3_CLIP_SPAN: float = 0.100
V3_ZERO_U8: int = int(round((0.0 - V3_CLIP_LO) * 255.0 / V3_CLIP_SPAN))  # 38
_REF_IR_NOISE_BASE_ABS: float = 0.0048


def _is_positive_film(film_type: str) -> bool:
    """Return True for positive/slide film types ('positive' or 'slide_positive')."""
    return str(film_type).strip().lower() in ("positive", "slide_positive")


@dataclass
class RenderParams:
    """User-adjustable non-destructive film developing parameters."""
    film_type: str = "color_negative"  # "color_negative", "bw_negative", "positive"
    exposure_ev: float = 0.0           # -2.5 .. +2.5
    contrast: float = 1.0              # 0.5 .. 1.8
    temperature: float = 0.0           # -50 .. +50 (blue <-> amber)
    tint: float = 0.0                  # -50 .. +50 (green <-> magenta)
    black_clip_pct: float = 0.1        # 0.0 .. 3.0 (%)
    white_clip_pct: float = 0.1        # 0.0 .. 3.0 (%)
    saturation: float = 1.0            # 0.0 .. 2.0
    sharpness: float = 0.0             # 0.0 .. 1.5
    ir_dust_removal: bool = True
    ir_sensitivity: float = 0.55       # 0.1 .. 1.0
    rotation_deg: int = 0              # 0, 90, 180, 270
    fine_rotation_deg: float = 0.0     # -15.0 .. +15.0 (0.1 deg steps, positive = clockwise)
    rotation_crop_mode: str = "black_fill"  # "black_fill" | "auto_crop"
    flip_horizontal: bool = False
    cmy_c: int = 0                     # Noritsu Cyan CC steps (-50 .. +50; +C lowers R, -C raises R)
    cmy_m: int = 0                     # Noritsu Magenta CC steps (-50 .. +50; +M lowers G, -M raises G)
    cmy_y: int = 0                     # Noritsu Yellow CC steps (-50 .. +50; +Y lowers B, -Y raises B)
    cmy_d: int = 0                     # Noritsu Density steps (-50 .. +50; -D brighter, +D darker)
    locked_calibration: Optional[dict[str, Any]] = None  # Optional roll/strip-wide locked base/density/WB calibration
    slide_auto_levels: bool = True     # Slide: per-frame percentile auto-levels (GUI defaults OFF; bypassed when ICC active)
    icc_profile_path: Optional[str] = None  # Slide: scanner input ICC (IT8 calibrated) applied on linear post-IR RGB
    icc_output_space: str = "sRGB"     # "sRGB" | "AdobeRGB" | "Display P3"
    icc_embed_profile: bool = True     # Embed output-space ICC into exported TIFF/JPEG
    linear_raw_mode: bool = False      # Slide: return pure linear RGB (IT8 target capture / external profiling)


def append_scan_debug_log(func_name: str, details: dict) -> None:
    """Append structured diagnostic log entry to logs/scan_debug.log without raising."""
    try:
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            log_dir = os.path.expanduser("~/Library/Logs/ScanStudioForEpson")
        else:
            if getattr(sys, "frozen", False):
                base_dir = os.path.dirname(os.path.abspath(sys.executable))
            else:
                base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            log_dir = os.path.join(base_dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "scan_debug.log")
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        ts_ms = f"{ts}.{int((time.time() % 1) * 1000):03d}"
        lines = [f"[{ts_ms}] FUNC: {func_name}"]
        for k, v in details.items():
            lines.append(f"  - {k}: {v}")
        lines.append("-" * 60)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass


def compute_raw_ir_stats(ir: Optional[np.ndarray]) -> dict:
    """Compute summary statistics and saturation/zero ratios for a raw IR array."""
    if ir is None or ir.size == 0:
        return {"present": False}

    flat = ir.ravel()
    sample = flat[::4] if flat.size > 2_000_000 else flat
    p1, p5, p50, p95, p99 = np.percentile(sample, [1.0, 5.0, 50.0, 95.0, 99.0])

    sat_thresh = 65532 if ir.dtype == np.uint16 else 254
    total = float(ir.size)
    sat_ratio = float(np.count_nonzero(ir >= sat_thresh)) / total
    zero_ratio = float(np.count_nonzero(ir == 0)) / total

    sample_f = sample.astype(np.float32)
    return {
        "present": True,
        "shape": [int(ir.shape[0]), int(ir.shape[1])],
        "dtype": str(ir.dtype),
        "min": int(np.min(ir)),
        "p1": round(float(p1), 2),
        "p5": round(float(p5), 2),
        "p50": round(float(p50), 2),
        "p95": round(float(p95), 2),
        "p99": round(float(p99), 2),
        "max": int(np.max(ir)),
        "mean": round(float(np.mean(sample_f)), 2),
        "std": round(float(np.std(sample_f)), 2),
        "sat_ratio": round(sat_ratio, 6),
        "zero_ratio": round(zero_ratio, 6),
    }


def _subpixel_peak_1d(v_minus: float, v_center: float, v_plus: float) -> float:
    denom = 2.0 * (v_minus - 2.0 * v_center + v_plus)
    if abs(denom) < 1e-12:
        return 0.0
    offset = (v_minus - v_plus) / denom
    return float(np.clip(offset, -0.5, 0.5))


def _estimate_and_align_ir(
    raw_rgb: np.ndarray,
    raw_ir: np.ndarray,
    dpi: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Step 1: Stratified 0.25x defect candidate NCC + linear d_row(r) fit + cv2.warpAffine (IR -> VIS)."""
    H, W = raw_ir.shape[:2]
    scale = float(dpi) / 4000.0
    is_u16 = raw_ir.dtype == np.uint16
    q_step = max(1, min(H, W) // 64)
    ir_q_med = float(np.median(raw_ir[::q_step, ::q_step]))
    v700_ir_mode = (ir_q_med >= 62000.0) if is_u16 else (ir_q_med >= 62000.0 / 257.0)

    d_row0_def = 0.0 if v700_ir_mode else (_DEFAULT_REG_D_ROW0 * scale)
    a_r_def = 0.0 if v700_ir_mode else _DEFAULT_REG_A_R
    d_col_def = 0.0 if v700_ir_mode else (_DEFAULT_REG_D_COL * scale)

    reg_info: dict[str, Any] = {
        "d_row0": round(d_row0_def, 4),
        "a_r_per_1k": round(a_r_def, 4),
        "d_col": round(d_col_def, 4),
        "n_candidates": 0,
        "n_inliers": 0,
        "reg_fallback": True,
        "median_ncc": 0.0,
        "v700_ir_mode": bool(v700_ir_mode),
    }

    m = min(min(H, W) // 8, max(8, int(round(200.0 * scale))))
    k_th = max(5, int(round(13.0 * scale)) | 1)
    patch_half = max(8, int(round(20.0 * scale)))
    max_lag = max(4, int(round(12.0 * scale))) if v700_ir_mode else max(2, int(round(6.0 * scale)))
    s_half = patch_half + max_lag
    pad_half = s_half + k_th // 2 + 1
    margin_full = m + pad_half + 2

    use_fallback = (H - 2 * margin_full < 32) or (W - 2 * margin_full < 32) or (min(H, W) < 128)
    d_row0 = d_row0_def
    a_r = a_r_def
    d_col = d_col_def

    if not use_fallback:
        ir_inner = raw_ir[m : H - m, m : W - m]
        ih, iw = ir_inner.shape
        w_025 = max(16, iw // 4)
        h_025 = max(16, ih // 4)
        ir_025 = cv2.resize(ir_inner, (w_025, h_025), interpolation=cv2.INTER_AREA).astype(np.float32)
        floor_025 = 100.0 if raw_ir.dtype == np.uint16 else 1.0
        neg_log_025 = -np.log(np.maximum(ir_025, floor_025))
        el_025 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        th_025 = cv2.morphologyEx(neg_log_025, cv2.MORPH_TOPHAT, el_025)
        th_thr_025 = 0.020 if v700_ir_mode else 0.08
        bin_025 = (th_025 > th_thr_025).astype(np.uint8)

        n_cc, _, stats, centroids = cv2.connectedComponentsWithStats(bin_025, connectivity=8)
        n_col_bands = max(1, min(4, int(round(float(W) / max(1.0, float(H))))))
        per_band_cap = max(8, int(math.ceil(30.0 / float(n_col_bands))))
        bands: list[list[tuple[float, int, int]]] = [[] for _ in range(3 * n_col_bands)]
        band_h = max(1.0, float(H) / 3.0)
        band_w = max(1.0, float(W) / float(n_col_bands))

        for idx in range(1, n_cc):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            bw = int(stats[idx, cv2.CC_STAT_WIDTH])
            bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
            if not (1 <= area <= 30 and bw <= 9 and bh <= 9):
                continue
            if max(bw, bh) / max(1, min(bw, bh)) > 2.5:
                continue
            cx_s, cy_s = float(centroids[idx, 0]), float(centroids[idx, 1])
            r_full = int(round(m + cy_s * 4.0 + 2.0))
            c_full = int(round(m + cx_s * 4.0 + 2.0))
            if not (margin_full <= r_full < H - margin_full and margin_full <= c_full < W - margin_full):
                continue
            iy_s = min(max(int(round(cy_s)), 0), h_025 - 1)
            ix_s = min(max(int(round(cx_s)), 0), w_025 - 1)
            score = float(th_025[iy_s, ix_s])
            br = min(2, max(0, int(r_full / band_h)))
            bc = min(n_col_bands - 1, max(0, int(c_full / band_w)))
            bands[br * n_col_bands + bc].append((score, r_full, c_full))

        candidates: list[tuple[int, int]] = []
        for b_list in bands:
            b_list.sort(key=lambda t: t[0], reverse=True)
            for _, rf, cf in b_list[:per_band_cap]:
                candidates.append((rf, cf))

        if v700_ir_mode and len(candidates) < 6 and ih >= 32 and iw >= 32:
            neg_log_1x = -np.log(np.maximum(ir_inner.astype(np.float32), floor_025))
            el_1x = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
            th_1x = cv2.morphologyEx(neg_log_1x, cv2.MORPH_TOPHAT, el_1x)
            bin_1x = (th_1x > 0.025).astype(np.uint8)
            n_cc1, _, stats1, centroids1 = cv2.connectedComponentsWithStats(bin_1x, connectivity=8)
            cand_1x: list[tuple[float, int, int]] = []
            for idx in range(1, n_cc1):
                area = int(stats1[idx, cv2.CC_STAT_AREA])
                bw = int(stats1[idx, cv2.CC_STAT_WIDTH])
                bh = int(stats1[idx, cv2.CC_STAT_HEIGHT])
                if not (2 <= area <= 120 and bw <= 24 and bh <= 24):
                    continue
                cx_s, cy_s = float(centroids1[idx, 0]), float(centroids1[idx, 1])
                r_full = int(round(m + cy_s))
                c_full = int(round(m + cx_s))
                if not (margin_full <= r_full < H - margin_full and margin_full <= c_full < W - margin_full):
                    continue
                iy_s = min(max(int(round(cy_s)), 0), ih - 1)
                ix_s = min(max(int(round(cx_s)), 0), iw - 1)
                cand_1x.append((float(th_1x[iy_s, ix_s]), r_full, c_full))
            cand_1x.sort(key=lambda t: t[0], reverse=True)
            seen = set(candidates)
            for _, rf, cf in cand_1x[:24]:
                if (rf, cf) not in seen:
                    candidates.append((rf, cf))
                    seen.add((rf, cf))

        reg_info["n_candidates"] = int(len(candidates))

        min_req = 3 if v700_ir_mode else 8
        if len(candidates) >= min_req:
            red = raw_rgb[..., 0] if raw_rgb.ndim == 3 else raw_rgb
            el_th = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_th, k_th))
            floor_full = 100.0 if raw_ir.dtype == np.uint16 else 1.0
            floor_red = 50.0 if raw_rgb.dtype == np.uint16 else 1.0
            trim = k_th // 2 + 1

            pts_r: list[float] = []
            pts_dr: list[float] = []
            pts_dc: list[float] = []
            pts_ncc: list[float] = []

            for rf, cf in candidates:
                r0, r1 = rf - pad_half, rf + pad_half + 1
                c0, c1 = cf - pad_half, cf + pad_half + 1
                crop_ir = -np.log(np.maximum(raw_ir[r0:r1, c0:c1].astype(np.float32), floor_full))
                crop_r = -np.log(np.maximum(red[r0:r1, c0:c1].astype(np.float32), floor_red))

                th_ir = cv2.morphologyEx(crop_ir, cv2.MORPH_TOPHAT, el_th)
                th_r = cv2.morphologyEx(crop_r, cv2.MORPH_TOPHAT, el_th)

                search_r = th_r[trim:-trim, trim:-trim]
                templ_ir = th_ir[trim + max_lag : -(trim + max_lag), trim + max_lag : -(trim + max_lag)]
                if templ_ir.size == 0 or search_r.shape[0] < templ_ir.shape[0] or search_r.shape[1] < templ_ir.shape[1]:
                    continue
                if float(np.std(templ_ir)) < 1e-6 or float(np.std(search_r)) < 1e-6:
                    continue

                ncc_map = cv2.matchTemplate(search_r, templ_ir, cv2.TM_CCOEFF_NORMED)
                iy_p, ix_p = np.unravel_index(int(np.argmax(ncc_map)), ncc_map.shape)
                pk = float(ncc_map[iy_p, ix_p])
                if pk < 0.45:
                    continue

                nh, nw = ncc_map.shape
                dy_sub = _subpixel_peak_1d(float(ncc_map[iy_p - 1, ix_p]), pk, float(ncc_map[iy_p + 1, ix_p])) if 0 < iy_p < nh - 1 else 0.0
                dx_sub = _subpixel_peak_1d(float(ncc_map[iy_p, ix_p - 1]), pk, float(ncc_map[iy_p, ix_p + 1])) if 0 < ix_p < nw - 1 else 0.0

                d_row_m = float((iy_p + dy_sub) - max_lag)
                d_col_m = float((ix_p + dx_sub) - max_lag)
                pts_r.append(float(rf))
                pts_dr.append(d_row_m)
                pts_dc.append(d_col_m)
                pts_ncc.append(pk)

            if len(pts_r) >= min_req:
                r_arr = np.array(pts_r, dtype=np.float64)
                yr = np.array(pts_dr, dtype=np.float64)
                yc = np.array(pts_dc, dtype=np.float64)
                w_arr = np.sqrt(np.clip(np.array(pts_ncc, dtype=np.float64), 0.1, 1.0))
                rk = (r_arr - (H / 2.0)) / 1000.0
                tol = 0.60 * max(0.5, scale) if v700_ir_mode else (0.40 * max(0.5, scale))

                if len(pts_r) >= 8 and float(np.std(rk)) >= 0.25:
                    X = np.column_stack([np.ones_like(rk), rk])
                    Xw = X * w_arr[:, None]
                    yw = yr * w_arr
                    beta, _, _, _ = np.linalg.lstsq(Xw, yw, rcond=None)
                    res_r = yr - (beta[0] + beta[1] * rk)
                    med_c = float(np.median(yc))
                    inl = (np.abs(res_r) < tol) & (np.abs(yc - med_c) < tol)
                    n_inl = int(np.count_nonzero(inl))
                    if n_inl >= 8 and float(np.std(rk[inl])) >= 0.25:
                        X_i = X[inl] * w_arr[inl, None]
                        y_i = yr[inl] * w_arr[inl]
                        beta2, _, _, _ = np.linalg.lstsq(X_i, y_i, rcond=None)
                        cand_d_row0 = float(beta2[0])
                        cand_a_r = float(np.clip(beta2[1], -0.10, 0.60))
                        cand_d_col = float(np.median(yc[inl]))
                    elif n_inl >= min_req:
                        cand_a_r = a_r_def
                        cand_d_row0 = float(np.median(yr[inl] - cand_a_r * rk[inl]))
                        cand_d_col = float(np.median(yc[inl]))
                    else:
                        cand_d_row0 = float(beta[0])
                        cand_a_r = float(np.clip(beta[1], -0.10, 0.60))
                        cand_d_col = med_c
                        n_inl = len(pts_r)
                else:
                    med_c = float(np.median(yc))
                    med_r = float(np.median(yr))
                    inl = (np.abs(yc - med_c) < tol) & (np.abs(yr - med_r) < tol)
                    n_inl = int(np.count_nonzero(inl))
                    if n_inl >= min_req:
                        cand_a_r = a_r_def
                        cand_d_row0 = float(np.median(yr[inl] - cand_a_r * rk[inl]))
                        cand_d_col = float(np.median(yc[inl]))
                    else:
                        cand_d_row0 = d_row0_def
                        cand_a_r = a_r_def
                        cand_d_col = d_col_def

                max_shift = float(max_lag) if v700_ir_mode else (3.0 * max(0.5, scale))
                if abs(cand_d_row0) <= max_shift and abs(cand_d_col) <= max_shift and n_inl >= min_req:
                    d_row0 = cand_d_row0
                    a_r = cand_a_r
                    d_col = cand_d_col
                    reg_info["reg_fallback"] = False
                    reg_info["n_inliers"] = int(n_inl)
                    reg_info["median_ncc"] = round(float(np.median(pts_ncc)), 4)

    reg_info["d_row0"] = round(float(d_row0), 4)
    reg_info["a_r_per_1k"] = round(float(a_r), 4)
    reg_info["d_col"] = round(float(d_col), 4)

    ir_f32 = raw_ir.astype(np.float32)
    scale_y = 1.0 + (a_r / 1000.0)
    ty = d_row0 - (a_r / 1000.0) * (H / 2.0)
    M = np.array([[1.0, 0.0, d_col], [0.0, scale_y, ty]], dtype=np.float32)
    ir_aligned = cv2.warpAffine(
        ir_f32,
        M,
        (W, H),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return ir_aligned, reg_info


def _compute_valid_film_mask(
    ir_aligned: np.ndarray,
    dpi: int,
    is_u16: bool,
) -> tuple[np.ndarray, np.ndarray, int, float]:
    """Step 2A: Dynamic near-1000-DPI 2D film-border / holder-edge exclusion."""
    H, W = ir_aligned.shape[:2]
    ds = max(1, int(round(4.0 * float(dpi) / 4000.0)))
    hs_b = max(16, H // ds)
    ws_b = max(16, W // ds)
    eff_scale = (float(dpi) / float(ds)) / 1000.0

    if ds > 1:
        ir_s = cv2.resize(ir_aligned, (ws_b, hs_b), interpolation=cv2.INTER_AREA)
    else:
        ir_s = ir_aligned

    cy0, cy1 = hs_b // 4, max(hs_b // 4 + 1, (3 * hs_b) // 4)
    cx0, cx1 = ws_b // 4, max(ws_b // 4 + 1, (3 * ws_b) // 4)
    ir_base = float(np.median(ir_s[cy0:cy1, cx0:cx1]))

    dark_thr = 1000.0 if is_u16 else (1000.0 / 257.0)
    if ir_base < dark_thr:
        return np.zeros((H, W), dtype=bool), np.zeros((hs_b, ws_b), dtype=np.uint8), ds, ir_base

    vs = (ir_s > 0.50 * ir_base).astype(np.uint8)
    k_close = max(3, int(round(7.0 * eff_scale)) | 1)
    k_open = max(3, int(round(5.0 * eff_scale)) | 1)
    k_erode = max(3, int(round(17.0 * eff_scale)) | 1)

    el_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_close, k_close))
    el_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open))
    el_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_erode, k_erode))

    vs = cv2.morphologyEx(vs, cv2.MORPH_CLOSE, el_close)
    vs = cv2.morphologyEx(vs, cv2.MORPH_OPEN, el_open)

    # Fill interior holes (large dust blobs/fibers) not touching frame boundary before inward erosion
    inv_vs = (vs == 0).astype(np.uint8)
    n_holes, hole_lbl = cv2.connectedComponents(inv_vs, connectivity=4)
    if n_holes > 1:
        border_labels = set(np.unique(hole_lbl[0, :]).tolist())
        border_labels.update(np.unique(hole_lbl[-1, :]).tolist())
        border_labels.update(np.unique(hole_lbl[:, 0]).tolist())
        border_labels.update(np.unique(hole_lbl[:, -1]).tolist())
        keep_zero = np.zeros(n_holes, dtype=bool)
        for lbl_id in border_labels:
            if 0 < lbl_id < n_holes:
                keep_zero[lbl_id] = True
        fill_mask = (~keep_zero[hole_lbl]) & (hole_lbl > 0)
        if np.any(fill_mask):
            vs[fill_mask] = 1

    vs = cv2.erode(vs, el_erode, borderType=cv2.BORDER_REPLICATE)

    if ds > 1 or vs.shape != (H, W):
        valid_film_mask = cv2.resize(vs, (W, H), interpolation=cv2.INTER_NEAREST) > 0
    else:
        valid_film_mask = vs > 0

    return valid_film_mask, vs, ds, ir_base


SAFE_STATS_BORDER_MARGIN_FRAC: float = 0.10
SLIDE_STATS_BORDER_MARGIN_FRAC: float = 0.05
POSITIVE_BLACK_FLOOR_MAX_DELTA: float = 0.085
POSITIVE_TONE_GAMMA: float = 1.14
POSITIVE_TOE_KNEE: float = 0.28
POSITIVE_TOE_STRENGTH: float = 0.20
C41_LOCK_HI_PCT: float = 98.5
C41_LOCK_LO_QUANTILE: float = 15.0
C41_LOCK_D_LOW_CAP: float = 0.025
C41_LOCK_EXP_STRIP_WEIGHT: float = 0.45
C41_LOCK_EXP_SCALE_MIN: float = 0.65
C41_LOCK_EXP_SCALE_MAX: float = 1.35


def _compute_film_stats_mask(
    rgb_norm: np.ndarray,
    film_type: str,
    valid_film_mask: Optional[np.ndarray] = None,
) -> tuple[np.ndarray, float]:
    """Build valid film statistics mask excluding black holder borders and bare glass leaks."""
    lum = (
        np.float32(0.299) * rgb_norm[..., 0]
        + np.float32(0.587) * rgb_norm[..., 1]
        + np.float32(0.114) * rgb_norm[..., 2]
    )
    if valid_film_mask is not None and valid_film_mask.shape == lum.shape:
        vm_base = valid_film_mask.astype(bool, copy=False)
    else:
        vm_base = np.ones(lum.shape, dtype=bool)

    total_px = int(lum.size)
    min_valid = max(64, int(total_px * 0.05))
    ft = str(film_type)

    if ft in ("color_negative", "bw_negative"):
        vm_strict = vm_base & (lum > np.float32(0.035)) & (lum < np.float32(0.88))
        if ft == "color_negative":
            vm_c41 = vm_strict & (rgb_norm[..., 0] > rgb_norm[..., 2] * np.float32(1.12))
            if int(np.count_nonzero(vm_c41)) >= min_valid:
                mask = vm_c41
            elif int(np.count_nonzero(vm_strict)) >= min_valid:
                mask = vm_strict
            else:
                vm_mid = vm_base & (lum > np.float32(0.015)) & (lum < np.float32(0.96))
                if int(np.count_nonzero(vm_mid)) >= min_valid:
                    mask = vm_mid
                elif valid_film_mask is not None and int(np.count_nonzero(vm_base)) >= 16:
                    mask = vm_base
                else:
                    vm_loose = (lum > np.float32(0.015)) & (lum < np.float32(0.96))
                    mask = vm_loose if int(np.count_nonzero(vm_loose)) >= 16 else np.ones(lum.shape, dtype=bool)
        else:
            if int(np.count_nonzero(vm_strict)) >= min_valid:
                mask = vm_strict
            else:
                vm_mid = vm_base & (lum > np.float32(0.015)) & (lum < np.float32(0.96))
                if int(np.count_nonzero(vm_mid)) >= min_valid:
                    mask = vm_mid
                elif valid_film_mask is not None and int(np.count_nonzero(vm_base)) >= 16:
                    mask = vm_base
                else:
                    vm_loose = (lum > np.float32(0.015)) & (lum < np.float32(0.96))
                    mask = vm_loose if int(np.count_nonzero(vm_loose)) >= 16 else np.ones(lum.shape, dtype=bool)
    else:
        vm_strict = vm_base & (lum > np.float32(0.025)) & (lum < np.float32(0.92))
        if int(np.count_nonzero(vm_strict)) >= min_valid:
            mask = vm_strict
        else:
            vm_mid = vm_base & (lum > np.float32(0.015)) & (lum < np.float32(0.96))
            if int(np.count_nonzero(vm_mid)) >= min_valid:
                mask = vm_mid
            elif valid_film_mask is not None and int(np.count_nonzero(vm_base)) >= 16:
                mask = vm_base
            else:
                vm_loose = (lum > np.float32(0.015)) & (lum < np.float32(0.96))
                mask = vm_loose if int(np.count_nonzero(vm_loose)) >= 16 else np.ones(lum.shape, dtype=bool)

    return mask, float(np.count_nonzero(mask)) / float(max(1, total_px))


def _compute_stats_roi_bounds(
    src_rgb: Optional[np.ndarray],
    density_f32: Optional[np.ndarray],
    film_type: str,
    margin_frac: float = SAFE_STATS_BORDER_MARGIN_FRAC,
    max_border_frac: float = 0.16,
) -> tuple[int, int, int, int]:
    """Compute central ROI bounds (y0, y1, x0, x1), trimming contiguous unexposed negative borders."""
    if density_f32 is not None:
        H, W = density_f32.shape[:2]
    elif src_rgb is not None and src_rgb.size > 0:
        H, W = src_rgb.shape[:2]
    else:
        return 0, 1, 0, 1

    m_frac = max(0.0, min(0.25, float(margin_frac)))
    mb_frac = max(m_frac, float(max_border_frac))
    base_y0 = int(H * m_frac)
    base_y1 = max(base_y0 + 1, int(H * (1.0 - m_frac)))
    base_x0 = int(W * m_frac)
    base_x1 = max(base_x0 + 1, int(W * (1.0 - m_frac)))
    if film_type not in ("color_negative", "bw_negative") or min(H, W) < 64:
        if _is_positive_film(film_type) and src_rgb is not None and min(H, W) >= 64:
            rgb_3 = np.repeat(src_rgb[..., None], 3, axis=2) if src_rgb.ndim == 2 else src_rgb[..., :3]
            max_dn = 65535.0 if rgb_3.dtype == np.uint16 else (255.0 if rgb_3.dtype == np.uint8 else 1.0)
            cx0, cx1 = int(W * 0.15), max(int(W * 0.15) + 1, int(W * 0.85))
            cy0, cy1 = int(H * 0.15), max(int(H * 0.15) + 1, int(H * 0.85))
            c_step = 4 if min(H, W) >= 1000 else 1

            def _is_slide_border_slice(blk: np.ndarray, axis: int) -> np.ndarray:
                bf = blk.astype(np.float32) / np.float32(max_dn)
                lum_b = 0.299 * bf[..., 0] + 0.587 * bf[..., 1] + 0.114 * bf[..., 2]
                med = np.median(lum_b, axis=axis)
                std = np.std(lum_b, axis=axis)
                is_dark = (med <= 0.030) & (std < 0.030)
                is_glass = (med >= 0.90) & (std < 0.035)
                return is_dark | is_glass

            def _lead(flags: np.ndarray) -> int:
                cnt = 0
                for flag in flags:
                    if not bool(flag):
                        break
                    cnt += 1
                return cnt

            max_y0 = min(base_y1 - 16, int(H * mb_frac))
            min_y1 = max(base_y0 + 16, int(H * (1.0 - mb_frac)))
            max_x0 = min(base_x1 - 16, int(W * mb_frac))
            min_x1 = max(base_x0 + 16, int(W * (1.0 - mb_frac)))
            y0, y1, x0, x1 = base_y0, base_y1, base_x0, base_x1
            pad_y = max(2, int(H * 0.003))
            pad_x = max(2, int(W * 0.003))

            if max_y0 > base_y0:
                n_top = _lead(_is_slide_border_slice(rgb_3[base_y0:max_y0, cx0:cx1:c_step], axis=1))
                if n_top > 0:
                    y0 = min(max_y0, base_y0 + n_top + pad_y)
            if base_y1 > min_y1:
                n_bot = _lead(_is_slide_border_slice(rgb_3[min_y1:base_y1, cx0:cx1:c_step], axis=1)[::-1])
                if n_bot > 0:
                    y1 = max(min_y1, base_y1 - n_bot - pad_y)
            if max_x0 > base_x0:
                n_left = _lead(_is_slide_border_slice(rgb_3[cy0:cy1:c_step, base_x0:max_x0], axis=0))
                if n_left > 0:
                    x0 = min(max_x0, base_x0 + n_left + pad_x)
            if base_x1 > min_x1:
                n_right = _lead(_is_slide_border_slice(rgb_3[cy0:cy1:c_step, min_x1:base_x1], axis=0)[::-1])
                if n_right > 0:
                    x1 = max(min_x1, base_x1 - n_right - pad_x)

            if (y1 - y0) < max(16, int(H * 0.50)) or (x1 - x0) < max(16, int(W * 0.50)):
                return base_y0, base_y1, base_x0, base_x1
            return y0, y1, x0, x1
        return base_y0, base_y1, base_x0, base_x1

    cx0, cx1 = int(W * 0.15), max(int(W * 0.15) + 1, int(W * 0.85))
    cy0, cy1 = int(H * 0.15), max(int(H * 0.15) + 1, int(H * 0.85))
    c_step = 4 if min(H, W) >= 1000 else 1

    if density_f32 is not None:
        def _row_d_stats(r0: int, r1: int) -> tuple[np.ndarray, np.ndarray]:
            dm = density_f32[r0:r1, cx0:cx1:c_step].mean(axis=2)
            return np.median(dm, axis=1), np.std(dm, axis=1)

        def _col_d_stats(c0: int, c1: int) -> tuple[np.ndarray, np.ndarray]:
            dm = density_f32[cy0:cy1:c_step, c0:c1].mean(axis=2)
            return np.median(dm, axis=0), np.std(dm, axis=0)
    else:
        assert src_rgb is not None
        if src_rgb.ndim == 2:
            max_dn = 65535.0 if src_rgb.dtype == np.uint16 else 255.0
            s_step = max(2, c_step * 2)
            sample = src_rgb[base_y0:base_y1:s_step, base_x0:base_x1:s_step].astype(np.float32)
            if sample.size == 0:
                return base_y0, base_y1, base_x0, base_x1
            ref_val = np.float32(max(float(np.percentile(sample, 99.6)), 0.03 * max_dn))

            def _row_d_stats(r0: int, r1: int) -> tuple[np.ndarray, np.ndarray]:
                blk = src_rgb[r0:r1, cx0:cx1:c_step].astype(np.float32)
                dm = -np.log10(np.clip(blk / ref_val, 1e-4, 1.0))
                return np.median(dm, axis=1), np.std(dm, axis=1)

            def _col_d_stats(c0: int, c1: int) -> tuple[np.ndarray, np.ndarray]:
                blk = src_rgb[cy0:cy1:c_step, c0:c1].astype(np.float32)
                dm = -np.log10(np.clip(blk / ref_val, 1e-4, 1.0))
                return np.median(dm, axis=0), np.std(dm, axis=0)
        else:
            rgb_3 = src_rgb[..., :3]
            max_dn = 65535.0 if rgb_3.dtype == np.uint16 else 255.0
            s_step = max(2, c_step * 2)
            sample = rgb_3[base_y0:base_y1:s_step, base_x0:base_x1:s_step].astype(np.float32)
            if sample.size == 0:
                return base_y0, base_y1, base_x0, base_x1
            ref_rgb = np.maximum(np.percentile(sample.reshape(-1, 3), 99.6, axis=0), 0.03 * max_dn).astype(np.float32)

            def _row_d_stats(r0: int, r1: int) -> tuple[np.ndarray, np.ndarray]:
                blk = rgb_3[r0:r1, cx0:cx1:c_step].astype(np.float32)
                dm = -np.log10(np.clip(blk / ref_rgb[None, None, :], 1e-4, 1.0)).mean(axis=2)
                return np.median(dm, axis=1), np.std(dm, axis=1)

            def _col_d_stats(c0: int, c1: int) -> tuple[np.ndarray, np.ndarray]:
                blk = rgb_3[cy0:cy1:c_step, c0:c1].astype(np.float32)
                dm = -np.log10(np.clip(blk / ref_rgb[None, None, :], 1e-4, 1.0)).mean(axis=2)
                return np.median(dm, axis=0), np.std(dm, axis=0)

    def _contiguous_lead(is_gap: np.ndarray) -> int:
        cnt = 0
        for flag in is_gap:
            if not bool(flag):
                break
            cnt += 1
        return cnt

    max_y0 = min(base_y1 - 16, int(H * mb_frac))
    min_y1 = max(base_y0 + 16, int(H * (1.0 - mb_frac)))
    max_x0 = min(base_x1 - 16, int(W * mb_frac))
    min_x1 = max(base_x0 + 16, int(W * (1.0 - mb_frac)))

    y0, y1, x0, x1 = base_y0, base_y1, base_x0, base_x1
    pad_y = max(2, int(H * 0.003))
    pad_x = max(2, int(W * 0.003))

    if max_y0 > base_y0:
        med, std = _row_d_stats(base_y0, max_y0)
        n_top = _contiguous_lead((med < 0.055) & (std < 0.040))
        if n_top > 0:
            y0 = min(max_y0, base_y0 + n_top + pad_y)
    if base_y1 > min_y1:
        med, std = _row_d_stats(min_y1, base_y1)
        n_bot = _contiguous_lead(((med < 0.055) & (std < 0.040))[::-1])
        if n_bot > 0:
            y1 = max(min_y1, base_y1 - n_bot - pad_y)
    if max_x0 > base_x0:
        med, std = _col_d_stats(base_x0, max_x0)
        n_left = _contiguous_lead((med < 0.055) & (std < 0.040))
        if n_left > 0:
            x0 = min(max_x0, base_x0 + n_left + pad_x)
    if base_x1 > min_x1:
        med, std = _col_d_stats(min_x1, base_x1)
        n_right = _contiguous_lead(((med < 0.055) & (std < 0.040))[::-1])
        if n_right > 0:
            x1 = max(min_x1, base_x1 - n_right - pad_x)

    if (y1 - y0) < max(16, int(H * 0.50)) or (x1 - x0) < max(16, int(W * 0.50)):
        return base_y0, base_y1, base_x0, base_x1
    return y0, y1, x0, x1


def _compute_log_density_and_crosstalk(
    raw_rgb: np.ndarray,
    ir_aligned: np.ndarray,
    valid_film_mask: np.ndarray,
    film_type: str,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Step 3: Central-92% intersect valid_film_mask base estimation, cv2.merge/cv2.log density, and C-41 crosstalk."""
    rgb_3 = np.repeat(raw_rgb[..., None], 3, axis=2) if raw_rgb.ndim == 2 else raw_rgb
    H, W = rgb_3.shape[:2]
    is_u16 = rgb_3.dtype == np.uint16
    max_dn = 65535.0 if is_u16 else 255.0

    y0, y1, x0, x1 = _compute_stats_roi_bounds(
        rgb_3, None, film_type=film_type, margin_frac=SAFE_STATS_BORDER_MARGIN_FRAC
    )
    stride = 4 if min(H, W) >= 1000 else 1

    roi_rgb = rgb_3[y0:y1:stride, x0:x1:stride]
    roi_ir = ir_aligned[y0:y1:stride, x0:x1:stride]
    roi_vm = valid_film_mask[y0:y1:stride, x0:x1:stride]

    roi_rgb_f32 = np.clip(roi_rgb.astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
    rv, _ = _compute_film_stats_mask(roi_rgb_f32, film_type=film_type, valid_film_mask=roi_vm)

    min_base_dn = 0.03 * max_dn
    base_rgb_dn = np.empty(3, dtype=np.float32)
    for ch in range(3):
        vals = roi_rgb[..., ch][rv]
        base_rgb_dn[ch] = max(float(np.percentile(vals, 99.6)), min_base_dn)
    base_ir_vals = roi_ir[rv] if np.any(rv) else roi_ir[roi_vm]
    base_ir_dn = max(float(np.percentile(base_ir_vals, 99.6)), min_base_dn)
    base_rgb_norm = (base_rgb_dn / max_dn).astype(np.float32)

    n_lut = 65536 if is_u16 else 256
    dn_grid = np.arange(n_lut, dtype=np.float32)
    planes = []
    for ch in range(3):
        lut_ch = (-np.log10(np.clip(dn_grid / base_rgb_dn[ch], 1e-4, 1.0))).astype(np.float32)
        planes.append(lut_ch[rgb_3[..., ch]])
    D_rgb = cv2.merge(planes)
    del planes

    D_ir = ir_aligned.astype(np.float32, copy=False) * np.float32(1.0 / base_ir_dn)
    np.clip(D_ir, np.float32(1e-4), np.float32(1.0), out=D_ir)
    cv2.log(D_ir, dst=D_ir)
    D_ir *= np.float32(-1.0 / math.log(10.0))

    if _is_positive_film(film_type):
        a_r, a_g, a_b = 0.0, 0.0, 0.0
    else:
        a_r, a_g, a_b = _DEFAULT_CROSSTALK_COEFFS

    if a_r != 0.0 or a_g != 0.0 or a_b != 0.0:
        m_ct = np.array([[a_r, a_g, a_b]], dtype=np.float32)
        ct = cv2.transform(D_rgb, m_ct)
        if ct.ndim == 3:
            ct = ct[..., 0]
        np.maximum(ct, np.float32(0.0), out=ct)
        D_ir -= ct

    return D_rgb, D_ir, base_rgb_norm, base_ir_dn


def _compute_local_bg_trimmed(
    D_ir_clean: np.ndarray,
    vs: np.ndarray,
    ds: int,
    dpi: int,
) -> np.ndarray:
    """Step 2B (v3): Two-pass trimmed normalized-convolution local_bg_D with pass-2 upper=0.020."""
    H, W = D_ir_clean.shape[:2]
    hs_b, ws_b = vs.shape[:2]
    eff_scale = (float(dpi) / float(ds)) / 1000.0
    sig = max(2.0, 6.25 * eff_scale)

    if ds > 1 or D_ir_clean.shape != (hs_b, ws_b):
        d_s = cv2.resize(D_ir_clean, (ws_b, hs_b), interpolation=cv2.INTER_AREA)
    else:
        d_s = D_ir_clean

    vf = vs.astype(np.float32)
    num0 = cv2.GaussianBlur(d_s * vf, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    den0 = cv2.GaussianBlur(vf, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    bg0 = num0 / np.maximum(den0, np.float32(1e-4))

    diff0 = d_s - bg0
    inlier = vf * ((diff0 < 0.020) & (diff0 > -0.015)).astype(np.float32)
    den1 = cv2.GaussianBlur(inlier, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    num1 = cv2.GaussianBlur(d_s * inlier, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    bg1 = np.where(den1 > 0.05, num1 / np.maximum(den1, np.float32(1e-4)), bg0)

    if ds > 1 or bg1.shape != (H, W):
        local_bg_D = cv2.resize(bg1, (W, H), interpolation=cv2.INTER_LINEAR)
    else:
        local_bg_D = bg1

    return local_bg_D.astype(np.float32)


def _compute_local_noise_damp(
    res_D: np.ndarray,
    valid_film_mask: np.ndarray,
    vs: np.ndarray,
    ds: int,
    dpi: int,
) -> tuple[np.ndarray, float, float]:
    """Compute local + global residual noise damping factor map (`damp`, `base_abs`, `global_damp`)."""
    H, W = res_D.shape[:2]
    hs_b, ws_b = vs.shape[:2]
    eff_scale = (float(dpi) / float(ds)) / 1000.0
    st = 2 if min(H, W) >= 1000 else 1

    abs_r = np.minimum(np.abs(res_D[::st, ::st]), np.float32(0.025))
    vfm_st = valid_film_mask[::st, ::st]
    abs_r = np.where(vfm_st, abs_r, np.float32(0.0))
    vf_st = vfm_st.astype(np.float32)

    if abs_r.shape != (hs_b, ws_b):
        abs_s = cv2.resize(abs_r, (ws_b, hs_b), interpolation=cv2.INTER_AREA)
        vf_s = cv2.resize(vf_st, (ws_b, hs_b), interpolation=cv2.INTER_AREA)
    else:
        abs_s = abs_r
        vf_s = vf_st

    sig = max(2.0, 5.0 * eff_scale)
    num_s = cv2.GaussianBlur(abs_s, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    den_s = cv2.GaussianBlur(vf_s, (0, 0), sigmaX=sig, sigmaY=sig, borderType=cv2.BORDER_REPLICATE)
    mean_abs_s = num_s / np.maximum(den_s, np.float32(1e-4))

    vals = mean_abs_s[vf_s > 0.5]
    if vals.size >= 64:
        sub = vals[::4] if vals.size >= 256 else vals
        base_abs = max(float(np.median(sub)), 0.0030)
    else:
        base_abs = 0.0043

    ratio_s = np.clip(mean_abs_s / np.float32(base_abs), np.float32(1.0), np.float32(2.2))
    if ratio_s.shape != (H, W):
        noise_ratio = cv2.resize(ratio_s, (W, H), interpolation=cv2.INTER_LINEAR)
    else:
        noise_ratio = ratio_s

    damp = noise_ratio
    damp -= np.float32(1.12)
    np.maximum(damp, np.float32(0.0), out=damp)
    damp *= np.float32(0.85)
    damp += np.float32(1.0)
    global_damp = float(np.clip(base_abs / _REF_IR_NOISE_BASE_ABS, 1.0, 3.0))
    if global_damp > 1.001:
        damp *= np.float32(global_damp)
    return damp, base_abs, global_damp


def _compute_oriented_ridge_map(
    res_D: np.ndarray,
    valid_film_mask: np.ndarray,
    damp: np.ndarray,
    dpi: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Compute isotropic 2x2 downsampled omnidirectional (0~180 deg) 2-scale (fine + wide) v4 ridge_norm."""
    H, W = res_D.shape[:2]
    scale = float(dpi) / 4000.0
    ds = 2 if min(H, W) >= 1000 else 1
    W2 = max(min(16, W), W // ds)
    H2 = max(min(16, H), H // ds)

    # Scale A: fine / normal scratches (width 1..4px @ 4000 DPI)
    lh_fine = max(3, int(round((13.0 * scale) / float(ds))) | 1)
    shift_fine = max(1, lh_fine // 2)
    flank_dy_fine = max(2, int(round((4.0 * scale) / float(ds))))

    # Scale B: wide / deep scratches (width 5..14px @ 4000 DPI)
    lh_wide = max(5, int(round((17.0 * scale) / float(ds))) | 1)
    shift_wide = max(2, lh_wide // 2)
    flank_dy_wide = max(5, int(round((10.0 * scale) / float(ds))))

    masked = np.where(valid_film_mask, res_D, np.float32(0.0))
    np.clip(masked, np.float32(V3_CLIP_LO), np.float32(V3_CLIP_HI), out=masked)
    masked -= np.float32(V3_CLIP_LO)
    masked *= np.float32(255.0 / V3_CLIP_SPAN)
    masked += np.float32(0.5)
    u8_full = masked.astype(np.uint8)
    del masked

    if ds > 1 or u8_full.shape != (H2, W2):
        u8_ds2 = cv2.resize(u8_full, (W2, H2), interpolation=cv2.INTER_AREA)
    else:
        u8_ds2 = u8_full
    u8_t = np.ascontiguousarray(u8_ds2.T)

    rmap_u8 = np.zeros((H2, W2), dtype=np.uint8)
    rmap_t = np.zeros((W2, H2), dtype=np.uint8)
    zero_i16 = int(V3_ZERO_U8)

    def _process_shear_block(
        block_u8: np.ndarray,
        ang: int,
        s: float,
        lh_val: int,
        shift_val: int,
        flank_dy_val: int,
    ) -> np.ndarray:
        bh_t, bw_t = block_u8.shape[:2]
        if ang != 0:
            pad_y = int(math.ceil(abs(s) * (bw_t * 0.5))) + 2
            cx_t = float(bw_t) * 0.5
            m_fwd = np.array([[1.0, 0.0, 0.0], [s, 1.0, float(pad_y) - s * cx_t]], dtype=np.float32)
            warped = cv2.warpAffine(
                block_u8,
                m_fwd,
                (bw_t, bh_t + 2 * pad_y),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=zero_i16,
            )
        else:
            pad_y = 0
            warped = block_u8

        wh = warped.shape[0]
        bf = cv2.boxFilter(warped, -1, (lh_val, 1), borderType=cv2.BORDER_REPLICATE)

        l_buf = np.empty_like(bf)
        r_buf = np.empty_like(bf)
        if shift_val < bw_t:
            l_buf[:, shift_val:] = bf[:, :-shift_val]
            l_buf[:, :shift_val] = V3_ZERO_U8
            r_buf[:, :-shift_val] = bf[:, shift_val:]
            r_buf[:, -shift_val:] = V3_ZERO_U8
        else:
            l_buf.fill(V3_ZERO_U8)
            r_buf.fill(V3_ZERO_U8)
        split_min = cv2.min(l_buf, r_buf)

        a_buf = np.empty_like(bf)
        b_buf = np.empty_like(bf)
        if flank_dy_val < wh:
            a_buf[flank_dy_val:, :] = bf[:-flank_dy_val, :]
            a_buf[:flank_dy_val, :] = V3_ZERO_U8
            b_buf[:-flank_dy_val, :] = bf[flank_dy_val:, :]
            b_buf[-flank_dy_val:, :] = V3_ZERO_U8
        else:
            a_buf.fill(V3_ZERO_U8)
            b_buf.fill(V3_ZERO_U8)
        flank = cv2.min(a_buf, b_buf)

        flank_pen = (np.maximum(0, flank.astype(np.int16) - zero_i16) * 4) // 5
        corr = np.clip(split_min.astype(np.int16) - flank_pen, 0, 255).astype(np.uint8)

        if ang != 0:
            m_inv = np.array([[1.0, 0.0, 0.0], [-s, 1.0, s * cx_t - float(pad_y)]], dtype=np.float32)
            return cv2.warpAffine(
                corr,
                m_inv,
                (bw_t, bh_t),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
        return corr

    def _run_pass(
        img_u8: np.ndarray,
        acc_u8: np.ndarray,
        ang: int,
        lh_val: int,
        shift_val: int,
        flank_dy_val: int,
    ) -> None:
        iw = img_u8.shape[1]
        s = math.tan(math.radians(float(ang)))
        tile_w = 1024
        if ang == 0 or iw <= tile_w:
            corr_back = _process_shear_block(img_u8, ang, s, lh_val, shift_val, flank_dy_val)
            cv2.max(acc_u8, corr_back, dst=acc_u8)
            return
        tile_ov = max(16, lh_val + shift_val + 8)
        x_cur = 0
        while x_cur < iw:
            x_end = min(iw, x_cur + tile_w)
            px0 = max(0, x_cur - tile_ov)
            px1 = min(iw, x_end + tile_ov)
            corr_tile = _process_shear_block(img_u8[:, px0:px1], ang, s, lh_val, shift_val, flank_dy_val)
            keep0 = x_cur - px0
            keep1 = keep0 + (x_end - x_cur)
            cv2.max(acc_u8[:, x_cur:x_end], corr_tile[:, keep0:keep1], dst=acc_u8[:, x_cur:x_end])
            x_cur = x_end

    for ang in V4_RIDGE_ANGLES_FINE:
        _run_pass(u8_ds2, rmap_u8, ang, lh_fine, shift_fine, flank_dy_fine)
        _run_pass(u8_t, rmap_t, ang, lh_fine, shift_fine, flank_dy_fine)
    for ang in V4_RIDGE_ANGLES_WIDE:
        _run_pass(u8_ds2, rmap_u8, ang, lh_wide, shift_wide, flank_dy_wide)
        _run_pass(u8_t, rmap_t, ang, lh_wide, shift_wide, flank_dy_wide)

    cv2.max(rmap_u8, np.ascontiguousarray(rmap_t.T), dst=rmap_u8)
    del u8_t, rmap_t

    if ds > 1 or rmap_u8.shape != (H, W):
        rmap_full_u8 = cv2.resize(rmap_u8, (W, H), interpolation=cv2.INTER_LINEAR)
    else:
        rmap_full_u8 = rmap_u8

    rmap = rmap_full_u8.astype(np.float32)
    rmap -= np.float32(V3_ZERO_U8)
    rmap *= np.float32(V3_CLIP_SPAN / 255.0)
    rmap /= damp
    ridge_norm = rmap

    meta = {
        "ir_version": "v4",
        "x_ds": ds,
        "ds": ds,
        "Lh": lh_fine,
        "shift": shift_fine,
        "flank_dy": flank_dy_fine,
        "Lh_wide": lh_wide,
        "flank_dy_wide": flank_dy_wide,
        "angles": list(V4_RIDGE_ANGLES_FINE),
        "angles_wide": list(V4_RIDGE_ANGLES_WIDE),
        "zero_u8": V3_ZERO_U8,
    }
    return ridge_norm, meta


def _prepare_ir_analysis_impl(
    rgb: np.ndarray,
    ir: Optional[np.ndarray],
    dpi: int = 4000,
    film_type: str = "color_negative",
    diag: Optional[dict[str, Any]] = None,
    keep_ir_aligned: bool = False,
) -> dict[str, Any]:
    """Internal implementation of sensitivity-invariant high-resolution v3 IR analysis."""
    timings: dict[str, float] = {}

    def _skip(
        reason: str,
        extra: Optional[dict[str, Any]] = None,
        ir_aligned_u8_arr: Optional[np.ndarray] = None,
        ir_aligned_arr: Optional[np.ndarray] = None,
        valid_mask_arr: Optional[np.ndarray] = None,
    ) -> dict[str, Any]:
        d: dict[str, Any] = {"skipped_reason": reason, "film_type": str(film_type), "dpi": int(dpi)}
        if extra:
            d.update(extra)
        if diag is not None:
            diag.update(d)
        res: dict[str, Any] = {
            "skip_reason": reason,
            "dpi": int(dpi),
            "film_type": str(film_type),
            "shape": [int(rgb.shape[0]), int(rgb.shape[1])],
            "ir_aligned_u8": ir_aligned_u8_arr,
            "valid_film_mask": valid_mask_arr,
            "D_rgb": None,
            "base_rgb_norm": None,
            "res_D": None,
            "det_pt": None,
            "ridge_norm": None,
            "ridge_map": None,
            "timings_s": timings,
            "meta": d,
        }
        if keep_ir_aligned:
            res["ir_aligned"] = ir_aligned_arr
        return res

    if ir is None or ir.size == 0:
        return _skip("ir_none_or_low_sensitivity")
    if str(film_type) == "bw_negative":
        return _skip("bw_negative")

    ir_2d = ir[..., 0] if ir.ndim == 3 else ir
    is_u16 = ir_2d.dtype == np.uint16
    H, W = ir_2d.shape[:2]

    ds_quick = max(1, min(H, W) // 64 if min(H, W) < 16 else 4)
    ir_q = ir_2d[::ds_quick, ::ds_quick]
    qh, qw = ir_q.shape
    ir_base_quick = float(
        np.median(
            ir_q[
                qh // 4 : max(qh // 4 + 1, (3 * qh) // 4),
                qw // 4 : max(qw // 4 + 1, (3 * qw) // 4),
            ]
        )
    )
    dark_thr = 1000.0 if is_u16 else (1000.0 / 257.0)
    if ir_base_quick < dark_thr:
        return _skip("dark_leader", {"ir_base_dn": round(ir_base_quick, 2)})

    if ir_2d.shape[:2] != rgb.shape[:2]:
        ir_2d = cv2.resize(ir_2d, (int(rgb.shape[1]), int(rgb.shape[0])), interpolation=cv2.INTER_LINEAR)

    t0 = time.perf_counter()
    ir_aligned, reg_info = _estimate_and_align_ir(rgb, ir_2d, dpi=dpi)
    timings["registration_s"] = round(time.perf_counter() - t0, 4)

    ir_aligned_u8 = (
        (np.clip(ir_aligned, 0, 65535).astype(np.uint16) >> 8).astype(np.uint8)
        if is_u16
        else np.clip(ir_aligned + 0.5, 0, 255).astype(np.uint8)
    )

    t0 = time.perf_counter()
    valid_film_mask, vs, ds, ir_base_dn = _compute_valid_film_mask(ir_aligned, dpi=dpi, is_u16=is_u16)
    timings["border_mask_s"] = round(time.perf_counter() - t0, 4)

    if ir_base_dn < dark_thr or not np.any(valid_film_mask):
        return _skip(
            "dark_leader",
            {"ir_base_dn": round(ir_base_dn, 2), **reg_info},
            ir_aligned_u8_arr=ir_aligned_u8,
            ir_aligned_arr=ir_aligned if keep_ir_aligned else None,
            valid_mask_arr=valid_film_mask,
        )

    t0 = time.perf_counter()
    D_rgb, D_ir_clean, base_rgb_norm, base_ir_dn = _compute_log_density_and_crosstalk(
        rgb, ir_aligned, valid_film_mask, film_type=film_type
    )
    timings["log_density_crosstalk_s"] = round(time.perf_counter() - t0, 4)
    if not keep_ir_aligned:
        del ir_aligned

    t0 = time.perf_counter()
    local_bg_D = _compute_local_bg_trimmed(D_ir_clean, vs=vs, ds=ds, dpi=dpi)
    timings["local_bg_s"] = round(time.perf_counter() - t0, 4)

    t0 = time.perf_counter()
    cv2.subtract(D_ir_clean, local_bg_D, dst=D_ir_clean)
    del local_bg_D
    res_D = D_ir_clean
    scale = float(dpi) / 4000.0
    if scale >= 0.4:
        kh = max(3, int(round(7.0 * scale)) | 1)
        sig_xy = max(0.8, 1.8 * scale)
        res_clipped = np.clip(res_D, np.float32(-0.015), np.float32(0.10))
        res_h = cv2.GaussianBlur(res_clipped, (kh, 1), sigmaX=sig_xy, sigmaY=0.0, borderType=cv2.BORDER_REPLICATE)
        res_v = cv2.GaussianBlur(res_clipped, (1, kh), sigmaX=0.0, sigmaY=sig_xy, borderType=cv2.BORDER_REPLICATE)
        del res_clipped
        cv2.max(res_h, res_v, dst=res_h)
        del res_v
        cv2.max(res_D, res_h, dst=res_h)
        det_pt = res_h
    else:
        det_pt = res_D

    damp, base_abs, global_damp = _compute_local_noise_damp(res_D, valid_film_mask, vs=vs, ds=ds, dpi=dpi)
    if global_damp > 1.001:
        if det_pt is res_D:
            det_pt = det_pt / np.float32(global_damp)
        else:
            det_pt /= np.float32(global_damp)
    ridge_norm, ridge_meta = _compute_oriented_ridge_map(res_D, valid_film_mask, damp=damp, dpi=dpi)
    del damp
    timings["detection_features_s"] = round(time.perf_counter() - t0, 4)

    meta: dict[str, Any] = {
        "rgb_shape": [int(rgb.shape[0]), int(rgb.shape[1]), int(rgb.shape[2]) if rgb.ndim >= 3 else 1],
        "rgb_dtype": str(rgb.dtype),
        "ir_shape": [int(H), int(W)],
        "dpi": int(dpi),
        "film_type": str(film_type),
        "ir_base_dn": round(float(ir_base_dn), 2),
        "base_ir_dn": round(float(base_ir_dn), 2),
        "base_rgb_norm": [round(float(x), 6) for x in base_rgb_norm],
        "valid_film_ratio": round(float(np.count_nonzero(valid_film_mask)) / float(valid_film_mask.size), 6),
        "noise_base_abs": round(float(base_abs), 6),
        "noise_global_damp": round(float(global_damp), 4),
        **reg_info,
        **ridge_meta,
    }
    if diag is not None:
        diag.update(meta)

    analysis: dict[str, Any] = {
        "skip_reason": None,
        "dpi": int(dpi),
        "film_type": str(film_type),
        "shape": [int(H), int(W)],
        "ir_aligned_u8": ir_aligned_u8,
        "valid_film_mask": valid_film_mask,
        "D_rgb": D_rgb,
        "base_rgb_norm": base_rgb_norm,
        "res_D": res_D,
        "det_pt": det_pt,
        "ridge_norm": ridge_norm,
        "ridge_map": ridge_norm,
        "timings_s": timings,
        "meta": meta,
    }
    if keep_ir_aligned:
        analysis["ir_aligned"] = ir_aligned
    return analysis


def prepare_ir_analysis(
    rgb: np.ndarray,
    ir: Optional[np.ndarray],
    dpi: int = 4000,
    film_type: str = "color_negative",
    diag: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Compute sensitivity-invariant high-resolution IR features & v3 ridge map for caching."""
    return _prepare_ir_analysis_impl(
        rgb,
        ir,
        dpi=dpi,
        film_type=film_type,
        diag=diag,
        keep_ir_aligned=False,
    )


def _threshold_hysteresis_v3(
    analysis: dict[str, Any],
    sensitivity: float,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Sensitivity-dependent dual-path (point + oriented ridge) hysteresis thresholding."""
    dpi = int(analysis["dpi"])
    scale = float(dpi) / 4000.0
    valid_film_mask: np.ndarray = analysis["valid_film_mask"]
    res_D: np.ndarray = analysis["res_D"]
    det_pt: np.ndarray = analysis["det_pt"]
    ridge_norm: np.ndarray = analysis["ridge_norm"]
    H, W = res_D.shape[:2]

    sens = float(np.clip(sensitivity, 0.0, 1.0))
    ir_base_dn = float(analysis.get("meta", {}).get("ir_base_dn", 0.0))
    v700_ir_mode = ir_base_dn >= 62000.0

    # Path 1: Point / high-contrast defects
    pt_seed_thr = float(0.1185 - 0.070 * sens)
    if v700_ir_mode:
        pt_seed_thr *= 0.19
    pt_grow_thr = float(0.42 * pt_seed_thr)
    seed_pt = (det_pt > pt_seed_thr) & valid_film_mask
    grow_pt = (det_pt > pt_grow_thr) & valid_film_mask

    n_pt, lbl_pt, stats_pt, _ = cv2.connectedComponentsWithStats(grow_pt.astype(np.uint8), connectivity=8)
    m_pt = np.zeros((H, W), dtype=np.uint8)
    if n_pt > 1:
        areas_pt = stats_pt[:, cv2.CC_STAT_AREA]
        hit_pt = np.zeros(n_pt, dtype=bool)
        sl_pt = lbl_pt[seed_pt]
        if sl_pt.size > 0:
            hit_pt[sl_pt] = True
        keep_pt = hit_pt & (areas_pt >= 2)
        keep_pt[0] = False
        if np.any(keep_pt):
            m_pt = keep_pt[lbl_pt].astype(np.uint8)
    del lbl_pt, stats_pt, seed_pt, grow_pt

    # Path 2: Long / fine / tapering ridge scratches
    if sens >= 0.55:
        ridge_seed_thr = float(np.clip(0.0243 - 0.018 * sens, 0.0063, 0.030))
    else:
        ridge_seed_thr = float(np.clip(0.0144 + 0.032 * (0.55 - sens), 0.0063, 0.035))
    if v700_ir_mode:
        ridge_seed_thr *= 0.55
    ridge_grow_thr = float(0.62 * ridge_seed_thr)
    min_len = max(8, int(round(28.0 * scale)))
    min_area = max(6, int(round(24.0 * scale * scale)))

    seed_r = (ridge_norm > ridge_seed_thr) & valid_film_mask
    grow_r = (ridge_norm > ridge_grow_thr) & valid_film_mask

    n_r, lbl_r, stats_r, _ = cv2.connectedComponentsWithStats(grow_r.astype(np.uint8), connectivity=8)
    m_ridge = np.zeros((H, W), dtype=np.uint8)
    if n_r > 1:
        areas_r = stats_r[:, cv2.CC_STAT_AREA]
        bw_r = stats_r[:, cv2.CC_STAT_WIDTH]
        bh_r = stats_r[:, cv2.CC_STAT_HEIGHT]
        span_r = np.maximum(bw_r, bh_r)
        hit_r = np.zeros(n_r, dtype=bool)
        sl_r = lbl_r[seed_r]
        if sl_r.size > 0:
            hit_r[sl_r] = True
        keep_r = hit_r & (span_r >= min_len) & (areas_r >= min_area)
        keep_r[0] = False
        if np.any(keep_r):
            m_ridge = keep_r[lbl_r].astype(np.uint8)
    del lbl_r, stats_r, seed_r, grow_r

    # Separate adaptive dilation: tight for point dust (m_pt), wider + 3x3 gap-closed for scratches (m_ridge).
    ridge_gated = ((m_ridge > 0) & (res_D > -0.002)).astype(np.uint8)
    any_ridge = bool(np.any(ridge_gated))
    if any_ridge:
        el_close3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        ridge_closed = cv2.morphologyEx(ridge_gated, cv2.MORPH_CLOSE, el_close3)
    else:
        ridge_closed = ridge_gated

    core_r_pt = max(1, int(round(1.5 * scale))) if v700_ir_mode else int(round(1.0 * scale))
    if core_r_pt >= 1:
        k_core_pt = 2 * core_r_pt + 1
        el_pt = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_core_pt, k_core_pt))
        core_pt_bool = (cv2.dilate(m_pt, el_pt) > 0) & valid_film_mask
    else:
        k_core_pt = 1
        core_pt_bool = (m_pt > 0) & valid_film_mask

    core_r_ridge = max(1, int(round((2.4 if v700_ir_mode else 2.0) * scale)))
    k_core_ridge = 2 * core_r_ridge + 1
    if any_ridge:
        el_ridge_core = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_core_ridge, k_core_ridge))
        core_ridge_bool = (cv2.dilate(ridge_closed, el_ridge_core) > 0) & valid_film_mask
    else:
        core_ridge_bool = np.zeros((H, W), dtype=bool)

    core_bool = core_pt_bool | core_ridge_bool

    # Include scratch refraction halos (negative IR residual alongside scratch rims) into final masks
    # so Stage 5 blends out "railroad-track" embossing artifacts instead of discarding them.
    weak_halo_bool = np.zeros((H, W), dtype=bool)
    if any_ridge:
        halo_r = max(2, int(round(3.0 * scale)))
        el_halo = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * halo_r + 1, 2 * halo_r + 1))
        halo_zone = (cv2.dilate(core_ridge_bool.astype(np.uint8), el_halo) > 0) & valid_film_mask
        halo_core_thr = -0.012 if v700_ir_mode else -0.020
        halo_weak_thr = -0.006 if v700_ir_mode else -0.010
        core_bool |= halo_zone & (res_D < halo_core_thr)
        weak_halo_bool = halo_zone & (res_D < halo_weak_thr) & (res_D >= halo_core_thr)

    core_mask = core_bool.astype(np.uint8) * 255
    hyst_mask = ((m_pt > 0) | (ridge_gated > 0)).astype(np.uint8)
    k_core = k_core_pt

    feather_r = max(1, int(round((1.8 if v700_ir_mode else 1.0) * scale)))
    k_feather = 2 * feather_r + 1
    el_feather = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_feather, k_feather))
    defect_bool = ((cv2.dilate(core_bool.astype(np.uint8), el_feather) > 0) | weak_halo_bool) & valid_film_mask
    defect_mask = defect_bool.astype(np.uint8) * 255

    det_meta = {
        "pt_seed_thr": round(pt_seed_thr, 5),
        "pt_grow_thr": round(pt_grow_thr, 5),
        "ridge_seed_thr": round(ridge_seed_thr, 5),
        "ridge_grow_thr": round(ridge_grow_thr, 5),
        "ridge_min_len": int(min_len),
        "ridge_min_area": int(min_area),
        "k_core": int(k_core),
        "k_core_ridge": int(k_core_ridge),
        "k_feather": int(k_feather),
        "v700_ir_mode": bool(v700_ir_mode),
        "pt_hyst_px": int(np.count_nonzero(m_pt)),
        "ridge_hyst_px": int(np.count_nonzero(m_ridge)),
        "hyst_px": int(np.count_nonzero(hyst_mask)),
        "core_px": int(np.count_nonzero(core_mask)),
        "defect_px": int(np.count_nonzero(defect_mask)),
    }
    return defect_mask, core_mask, det_meta


def _build_tight_rois(
    mask_u8: np.ndarray,
    split_thresh: int = 96,
    sub_tile: int = 64,
    slack: int = 8,
    max_merge: int = 160,
    pad: int = 16,
) -> list[tuple[int, int, int, int, int, int, int, int]]:
    """Decompose mask CCs into tight core bboxes + padded ROIs; sub-tile long scratches."""
    H, W = mask_u8.shape[:2]
    n_cc, lbl, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=8)
    if n_cc <= 1:
        return []

    raw_boxes: list[tuple[int, int, int, int]] = []
    for i in range(1, n_cc):
        x = int(stats[i, cv2.CC_STAT_LEFT])
        y = int(stats[i, cv2.CC_STAT_TOP])
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        if max(w, h) <= split_thresh:
            raw_boxes.append((y, y + h, x, x + w))
        else:
            cc_roi = lbl[y : y + h, x : x + w] == i
            for sy0 in range(0, h, sub_tile):
                sy1 = min(h, sy0 + sub_tile)
                for sx0 in range(0, w, sub_tile):
                    sx1 = min(w, sx0 + sub_tile)
                    sub = cc_roi[sy0:sy1, sx0:sx1]
                    if np.any(sub):
                        ys, xs = np.nonzero(sub)
                        raw_boxes.append(
                            (
                                y + sy0 + int(ys.min()),
                                y + sy0 + int(ys.max()) + 1,
                                x + sx0 + int(xs.min()),
                                x + sx0 + int(xs.max()) + 1,
                            )
                        )

    raw_boxes.sort(key=lambda b: (b[0], b[2]))
    merged: list[list[int]] = []
    for ay0, ay1, ax0, ax1 in raw_boxes:
        placed = False
        for b in merged:
            if ay0 <= b[1] + slack and ay1 >= b[0] - slack and ax0 <= b[3] + slack and ax1 >= b[2] - slack:
                ny0 = min(b[0], ay0)
                ny1 = max(b[1], ay1)
                nx0 = min(b[2], ax0)
                nx1 = max(b[3], ax1)
                if max(ny1 - ny0, nx1 - nx0) <= max_merge:
                    b[0], b[1], b[2], b[3] = ny0, ny1, nx0, nx1
                    placed = True
                    break
        if not placed:
            merged.append([ay0, ay1, ax0, ax1])

    rois: list[tuple[int, int, int, int, int, int, int, int]] = []
    for y0, y1, x0, x1 in merged:
        py0 = max(0, y0 - pad)
        py1 = min(H, y1 + pad)
        px0 = max(0, x0 - pad)
        px1 = min(W, x1 + pad)
        rois.append((y0, y1, x0, x1, py0, py1, px0, px1))
    return rois


def _estimate_global_flat_grad_thr(D_rgb: np.ndarray, m_bool: np.ndarray) -> float:
    """Estimate 65th percentile gradient magnitude across 1x-resolution strided 3-row bands."""
    H, W = D_rgb.shape[:2]
    g_channel = D_rgb[..., 1]
    if H < 64:
        gx = cv2.Sobel(g_channel, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(g_channel, cv2.CV_32F, 0, 1, ksize=3)
        gmag = np.hypot(gx, gy)
        clean = ~m_bool
        if np.any(clean):
            return float(np.percentile(gmag[clean], 65.0))
        return 0.05

    step = max(3, H // 80)
    samples: list[np.ndarray] = []
    for r in range(1, H - 1, step):
        strip = g_channel[r - 1 : r + 2, :]
        gx = cv2.Sobel(strip, cv2.CV_32F, 1, 0, ksize=3)[1, :]
        gy = cv2.Sobel(strip, cv2.CV_32F, 0, 1, ksize=3)[1, :]
        gm = np.hypot(gx, gy)
        cm = ~m_bool[r, :]
        if np.any(cm):
            samples.append(gm[cm][::2] if W >= 1000 else gm[cm])
    if not samples:
        return 0.05
    cat = np.concatenate(samples)
    if cat.size == 0:
        return 0.05
    return float(np.percentile(cat, 65.0))


def _restore_density_f32_full_fallback(
    D_rgb: np.ndarray,
    defect_mask: np.ndarray,
    core_mask: Optional[np.ndarray],
    res_D: Optional[np.ndarray],
    valid_film_mask: np.ndarray,
    dpi: int,
    mutate_d_rgb: bool = False,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Full-frame density restoration fallback for unusually dense defect masks."""
    H, W = D_rgb.shape[:2]
    scale = float(dpi) / 4000.0
    m_bool = defect_mask > 0
    t0 = time.perf_counter()

    k_ridge = max(3, int(round(5.0 * scale)) | 1)
    el_ridge = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_ridge, k_ridge))
    near_defect = cv2.dilate(m_bool.astype(np.uint8), el_ridge) > 0
    if res_D is not None:
        inpaint_mask = ((m_bool | ((res_D < -0.012) & near_defect)) & valid_film_mask).astype(np.uint8) * 255
    else:
        inpaint_mask = defect_mask

    dist = cv2.distanceTransform(defect_mask, cv2.DIST_L2, 3)
    max_dist = float(np.max(dist)) if dist.size > 0 else 0.0
    base_r = float(max(2.5, 3.5 * scale))
    inpaint_r = float(max(base_r, min(max_dist * 1.65, 8.5 * scale)))
    D_inp = np.empty_like(D_rgb, dtype=np.float32)
    scale_f32 = np.float32(1000.0)
    inv_scale_f32 = np.float32(1e-3)
    for ch in range(3):
        ch_scaled = np.clip(D_rgb[..., ch], np.float32(0.0), np.float32(4.0)) * scale_f32
        inp_ch = cv2.inpaint(ch_scaled, inpaint_mask, inpaint_r, cv2.INPAINT_TELEA) * inv_scale_f32
        D_inp[..., ch] = np.clip(inp_ch, np.float32(0.0), np.float32(4.0))
    t_inpaint = time.perf_counter() - t0

    t1 = time.perf_counter()
    feather_px = float(max(1.0, 2.0 * scale))
    t_norm = np.clip(dist / max(feather_px, 1e-4), 0.0, 1.0)
    smooth = t_norm * t_norm * (3.0 - 2.0 * t_norm)
    if core_mask is not None:
        alpha = np.where(core_mask > 0, 1.0, smooth).astype(np.float32)
    else:
        alpha = smooth.astype(np.float32)
    alpha[~m_bool] = 0.0
    t_feather = time.perf_counter() - t1

    t2 = time.perf_counter()
    n_m = int(np.count_nonzero(m_bool))
    D_out = D_rgb if mutate_d_rgb else D_rgb.copy()
    if n_m > 0:
        hp = cv2.boxFilter(D_rgb, -1, (3, 3), borderType=cv2.BORDER_REPLICATE)
        cv2.absdiff(D_rgb, hp, hp)
        gx = cv2.Sobel(D_rgb[..., 1], cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(D_rgb[..., 1], cv2.CV_32F, 0, 1, ksize=3)
        gmag = np.hypot(gx, gy)
        clean_pixels = ~m_bool
        if np.any(clean_pixels):
            g_samp = gmag[clean_pixels]
            if g_samp.size > 200_000:
                g_samp = g_samp[::4]
            g_thr = float(np.percentile(g_samp, 65.0))
            clean_flat = clean_pixels & (gmag <= g_thr)
        else:
            clean_flat = np.zeros((H, W), dtype=bool)
        if not np.any(clean_flat):
            clean_flat = clean_pixels

        hp[~clean_flat] = 0.0
        cf_f32 = clean_flat.astype(np.float32)
        if min(H, W) >= 256:
            hs_g, ws_g = max(16, H // 4), max(16, W // 4)
            hp_s = cv2.resize(hp, (ws_g, hs_g), interpolation=cv2.INTER_AREA)
            cf_s = cv2.resize(cf_f32, (ws_g, hs_g), interpolation=cv2.INTER_AREA)
            num_g = cv2.boxFilter(hp_s, -1, (7, 7), normalize=False, borderType=cv2.BORDER_REPLICATE)
            den_g = cv2.boxFilter(cf_s, -1, (7, 7), normalize=False, borderType=cv2.BORDER_REPLICATE)
            sig_s = (num_g / np.maximum(den_g[..., None], np.float32(1e-4))) * np.float32(1.329)
            sigma_loc = cv2.resize(sig_s, (W, H), interpolation=cv2.INTER_LINEAR)
        else:
            num_g = cv2.boxFilter(hp, -1, (17, 17), normalize=False, borderType=cv2.BORDER_REPLICATE)
            den_g = cv2.boxFilter(cf_f32, -1, (17, 17), normalize=False, borderType=cv2.BORDER_REPLICATE)
            sigma_loc = (num_g / np.maximum(den_g[..., None], np.float32(1e-4))) * np.float32(1.329)
        np.clip(sigma_loc, np.float32(0.0), np.float32(0.035), out=sigma_loc)

        rng = np.random.default_rng(42)
        z_luma = rng.standard_normal((n_m, 1), dtype=np.float32)
        z_ind = rng.standard_normal((n_m, 3), dtype=np.float32)
        rho = 0.55
        z_corr = np.float32(rho) * z_luma + np.float32(math.sqrt(1.0 - rho * rho)) * z_ind

        g_buf = np.zeros_like(D_rgb, dtype=np.float32)
        g_buf[m_bool] = z_corr
        g_buf = cv2.GaussianBlur(g_buf, (3, 3), 0.65, borderType=cv2.BORDER_REPLICATE)
        g_vals = g_buf[m_bool]
        g_std = np.maximum(np.std(g_vals, axis=0), np.float32(1e-4))
        g_vals = g_vals / g_std[None, :]

        gw = np.clip(dist[m_bool] / 2.5, 0.35, 0.90)[:, None].astype(np.float32)
        a_m = alpha[m_bool][:, None]
        d_restored_m = D_inp[m_bool] + (sigma_loc[m_bool] * gw) * g_vals
        D_out[m_bool] = np.clip(
            (np.float32(1.0) - a_m) * D_out[m_bool] + a_m * d_restored_m,
            np.float32(0.0),
            np.float32(4.0),
        )
    t_grain = time.perf_counter() - t2

    return D_out, {
        "roi_find_s": 0.0,
        "inpaint_s": round(t_inpaint, 4),
        "feather_s": round(t_feather, 4),
        "grain_s": round(t_grain, 4),
        "roi_count": 1,
        "roi_fallback": True,
    }


def _restore_density_f32_cc_tight(
    D_rgb: np.ndarray,
    defect_mask: np.ndarray,
    core_mask: Optional[np.ndarray],
    res_D: Optional[np.ndarray],
    valid_film_mask: np.ndarray,
    dpi: int,
    mutate_d_rgb: bool = False,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Step 7 (v3): CC-tight + 64x64 sub-tiled ROI restoration (inpaint + feather + local grain)."""
    H, W = D_rgb.shape[:2]
    scale = float(dpi) / 4000.0
    m_bool = defect_mask > 0
    n_m = int(np.count_nonzero(m_bool))
    if n_m == 0:
        return (D_rgb if mutate_d_rgb else D_rgb.copy()), {
            "roi_find_s": 0.0,
            "inpaint_s": 0.0,
            "feather_s": 0.0,
            "grain_s": 0.0,
            "roi_count": 0,
            "roi_fallback": False,
        }

    t_roi0 = time.perf_counter()
    pad = max(20, int(round(20.0 * scale)))
    rois = _build_tight_rois(
        m_bool.astype(np.uint8), split_thresh=96, sub_tile=64, slack=8, max_merge=160, pad=pad
    )
    total_pad_area = sum((py1 - py0) * (px1 - px0) for _, _, _, _, py0, py1, px0, px1 in rois)
    t_roi_find = time.perf_counter() - t_roi0

    max_rois = max(4000, int(round(4000.0 * (float(H) * float(W)) / 23_500_000.0)))
    if len(rois) > max_rois or total_pad_area > int(0.55 * H * W):
        return _restore_density_f32_full_fallback(
            D_rgb, defect_mask, core_mask, res_D, valid_film_mask, dpi, mutate_d_rgb=mutate_d_rgb
        )

    k_ridge = max(3, int(round(5.0 * scale)) | 1)
    el_ridge = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_ridge, k_ridge))
    base_r = float(max(2.5, 3.5 * scale))
    feather_px = float(max(1.0, 2.0 * scale))

    g_thr = _estimate_global_flat_grad_thr(D_rgb, m_bool)
    rng = np.random.default_rng(42)
    rho = np.float32(0.55)
    sqrt_1_rho2 = np.float32(math.sqrt(1.0 - 0.55 * 0.55))

    done = np.zeros((H, W), dtype=bool)
    t_inpaint = 0.0
    t_feather = 0.0
    t_grain = 0.0

    pending: list[tuple[int, int, int, int, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    all_g_vals: list[np.ndarray] = []

    for y0, y1, x0, x1, py0, py1, px0, px1 in rois:
        oy0, oy1 = y0 - py0, y1 - py0
        ox0, ox1 = x0 - px0, x1 - px0

        m_own = m_bool[y0:y1, x0:x1] & ~done[y0:y1, x0:x1]
        if not np.any(m_own):
            continue
        done[y0:y1, x0:x1] |= m_own

        d_roi = D_rgb[py0:py1, px0:px1]
        m_roi = m_bool[py0:py1, px0:px1]
        vf_roi = valid_film_mask[py0:py1, px0:px1]

        tf0 = time.perf_counter()
        dist_roi = cv2.distanceTransform(m_roi.astype(np.uint8) * 255, cv2.DIST_L2, 3)
        max_dist = float(np.max(dist_roi)) if dist_roi.size > 0 else 0.0
        roi_inpaint_r = float(max(base_r, min(max_dist * 1.65, 8.5 * scale)))
        t_feather += time.perf_counter() - tf0

        ti0 = time.perf_counter()
        if res_D is not None:
            near_r = cv2.dilate(m_roi.astype(np.uint8), el_ridge) > 0
            inp_mask_roi = ((m_roi | ((res_D[py0:py1, px0:px1] < -0.012) & near_r)) & vf_roi).astype(np.uint8) * 255
        else:
            inp_mask_roi = (m_roi & vf_roi).astype(np.uint8) * 255

        d_inp_own = np.empty((y1 - y0, x1 - x0, 3), dtype=np.float32)
        for ch in range(3):
            ch_scaled = np.clip(d_roi[..., ch], np.float32(0.0), np.float32(4.0)) * np.float32(1000.0)
            inp_ch = cv2.inpaint(ch_scaled, inp_mask_roi, roi_inpaint_r, cv2.INPAINT_TELEA) * np.float32(1e-3)
            d_inp_own[..., ch] = np.clip(inp_ch[oy0:oy1, ox0:ox1], np.float32(0.0), np.float32(4.0))
        t_inpaint += time.perf_counter() - ti0

        tf1 = time.perf_counter()
        dist_own = dist_roi[oy0:oy1, ox0:ox1]
        t_norm = np.clip(dist_own / max(feather_px, 1e-4), 0.0, 1.0)
        smooth = t_norm * t_norm * (3.0 - 2.0 * t_norm)
        if core_mask is not None:
            alpha_own = np.where(core_mask[y0:y1, x0:x1] > 0, 1.0, smooth).astype(np.float32)
        else:
            alpha_own = smooth.astype(np.float32)
        t_feather += time.perf_counter() - tf1

        tg0 = time.perf_counter()
        hp_r = cv2.boxFilter(d_roi, -1, (3, 3), borderType=cv2.BORDER_REPLICATE)
        cv2.absdiff(d_roi, hp_r, hp_r)
        gx_r = cv2.Sobel(d_roi[..., 1], cv2.CV_32F, 1, 0, ksize=3)
        gy_r = cv2.Sobel(d_roi[..., 1], cv2.CV_32F, 0, 1, ksize=3)
        gmag_r = np.hypot(gx_r, gy_r)
        clean_flat_r = (~m_roi) & (gmag_r <= g_thr)
        if not np.any(clean_flat_r):
            clean_flat_r = ~m_roi
        if np.any(clean_flat_r):
            hp_r[~clean_flat_r] = 0.0
            cf_r = clean_flat_r.astype(np.float32)
            num_r = cv2.boxFilter(hp_r, -1, (17, 17), normalize=False, borderType=cv2.BORDER_REPLICATE)
            den_r = cv2.boxFilter(cf_r, -1, (17, 17), normalize=False, borderType=cv2.BORDER_REPLICATE)
            sig_r = np.clip(
                (num_r[oy0:oy1, ox0:ox1] / np.maximum(den_r[oy0:oy1, ox0:ox1, None], np.float32(1e-4)))
                * np.float32(1.329),
                np.float32(0.0),
                np.float32(0.035),
            )
        else:
            sig_r = np.zeros((y1 - y0, x1 - x0, 3), dtype=np.float32)

        n_own = int(np.count_nonzero(m_own))
        z_luma = rng.standard_normal((n_own, 1), dtype=np.float32)
        z_ind = rng.standard_normal((n_own, 3), dtype=np.float32)
        z_corr = rho * z_luma + sqrt_1_rho2 * z_ind

        gy0 = max(0, oy0 - 2)
        gy1 = min(py1 - py0, oy1 + 2)
        gx0 = max(0, ox0 - 2)
        gx1 = min(px1 - px0, ox1 + 2)
        g_buf = np.zeros((gy1 - gy0, gx1 - gx0, 3), dtype=np.float32)
        g_buf[oy0 - gy0 : oy1 - gy0, ox0 - gx0 : ox1 - gx0][m_own] = z_corr
        g_buf = cv2.GaussianBlur(g_buf, (3, 3), 0.65, borderType=cv2.BORDER_REPLICATE)
        g_vals_own = g_buf[oy0 - gy0 : oy1 - gy0, ox0 - gx0 : ox1 - gx0][m_own]

        all_g_vals.append(g_vals_own)
        pending.append(
            (
                y0,
                y1,
                x0,
                x1,
                m_own,
                d_inp_own[m_own],
                sig_r[m_own],
                np.clip(dist_own[m_own] / np.float32(2.5), np.float32(0.35), np.float32(0.90))[:, None],
                alpha_own[m_own][:, None],
                g_vals_own,
            )
        )
        t_grain += time.perf_counter() - tg0

    tg_write0 = time.perf_counter()
    if all_g_vals:
        cat_g = np.concatenate(all_g_vals, axis=0)
        g_std = np.maximum(np.std(cat_g, axis=0), np.float32(1e-4))[None, :]
    else:
        g_std = np.ones((1, 3), dtype=np.float32)

    D_out = D_rgb if mutate_d_rgb else D_rgb.copy()
    for y0, y1, x0, x1, m_own, d_inp_m, sig_m, gw_m, a_m, g_vals_own in pending:
        d_orig_m = D_out[y0:y1, x0:x1][m_own]
        d_rest_m = d_inp_m + (sig_m * gw_m) * (g_vals_own / g_std)
        D_out[y0:y1, x0:x1][m_own] = np.clip(
            (np.float32(1.0) - a_m) * d_orig_m + a_m * d_rest_m, np.float32(0.0), np.float32(4.0)
        )
    t_grain += time.perf_counter() - tg_write0

    return D_out, {
        "roi_find_s": round(t_roi_find, 4),
        "inpaint_s": round(t_inpaint, 4),
        "feather_s": round(t_feather, 4),
        "grain_s": round(t_grain, 4),
        "roi_count": len(rois),
        "roi_pad_ratio": round(float(total_pad_area) / float(H * W), 4),
        "roi_fallback": False,
    }


def _restore_density_f32(
    D_rgb: np.ndarray,
    defect_mask: np.ndarray,
    core_mask: Optional[np.ndarray],
    res_D: Optional[np.ndarray],
    valid_film_mask: np.ndarray,
    dpi: int,
    mutate_d_rgb: bool = False,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Delegate density restoration to CC-tight + 64x64 sub-tiled implementation."""
    return _restore_density_f32_cc_tight(
        D_rgb,
        defect_mask=defect_mask,
        core_mask=core_mask,
        res_D=res_D,
        valid_film_mask=valid_film_mask,
        dpi=dpi,
        mutate_d_rgb=mutate_d_rgb,
    )


def _restore_from_ir_analysis_impl(
    rgb: np.ndarray,
    analysis: dict[str, Any],
    sensitivity: float = 0.55,
    diag: Optional[dict[str, Any]] = None,
    reconstruct_rgb: bool = True,
    target_max_dim: Optional[int] = None,
    mutate_d_rgb: bool = False,
) -> tuple[np.ndarray, Optional[np.ndarray], dict[str, Any]]:
    """Internal implementation of sensitivity-dependent v3 thresholding + ROI restoration."""
    timings: dict[str, float] = dict(analysis.get("timings_s", {}))
    dpi = int(analysis["dpi"])
    film_type = str(analysis["film_type"])
    shape_meta = analysis.get("shape")
    H = int(shape_meta[0]) if shape_meta else int(rgb.shape[0])
    W = int(shape_meta[1]) if shape_meta else int(rgb.shape[1])

    need_proj = target_max_dim is not None and int(target_max_dim) > 0 and max(H, W) > int(target_max_dim)
    if need_proj:
        scale_p = float(int(target_max_dim)) / float(max(H, W))
        pw = max(1, int(round(W * scale_p)))
        ph = max(1, int(round(H * scale_p)))
    else:
        pw, ph = W, H

    def _proj_rgb(arr: np.ndarray, copy_if_same: bool = False) -> np.ndarray:
        if need_proj and arr.shape[:2] != (ph, pw):
            return cv2.resize(arr, (pw, ph), interpolation=cv2.INTER_AREA)
        return arr.copy() if copy_if_same else arr

    def _proj_mask(arr: Optional[np.ndarray]) -> Optional[np.ndarray]:
        if arr is None:
            return None
        if need_proj and arr.shape[:2] != (ph, pw):
            return (cv2.resize(arr, (pw, ph), interpolation=cv2.INTER_AREA) > 0).astype(np.uint8) * 255
        return arr

    def _proj_bool(arr: Optional[np.ndarray]) -> Optional[np.ndarray]:
        if arr is None:
            return None
        if need_proj and arr.shape[:2] != (ph, pw):
            return cv2.resize(arr.astype(np.uint8), (pw, ph), interpolation=cv2.INTER_NEAREST) > 0
        return arr

    def _proj_gray(arr: Optional[np.ndarray]) -> Optional[np.ndarray]:
        if arr is None:
            return None
        if need_proj and arr.shape[:2] != (ph, pw):
            return cv2.resize(arr, (pw, ph), interpolation=cv2.INTER_AREA)
        return arr

    base_rgb_norm = analysis.get("base_rgb_norm")
    base_rgb_norm_out = base_rgb_norm.copy() if isinstance(base_rgb_norm, np.ndarray) else base_rgb_norm
    ir_u8_raw = analysis.get("ir_aligned_u8")
    ir_f32_raw = analysis.get("ir_aligned")

    if analysis.get("skip_reason") is not None or sensitivity <= 0.01:
        reason = analysis.get("skip_reason") or "ir_none_or_low_sensitivity"
        d: dict[str, Any] = {
            **analysis.get("meta", {}),
            "skipped_reason": reason,
            "sensitivity": round(float(sensitivity), 4),
            "film_type": film_type,
            "dpi": dpi,
            "defect_px": 0,
            "defect_ratio": 0.0,
        }
        if diag is not None:
            diag.update(d)
        ir_state_skip: dict[str, Any] = {
            "cleaned_density_f32": None,
            "base_rgb_norm": base_rgb_norm_out,
            "valid_film_mask": _proj_bool(analysis.get("valid_film_mask")),
            "core_mask": None,
            "defect_mask": None,
            "ir_aligned_u8": _proj_gray(ir_u8_raw),
            "ir_aligned": _proj_gray(ir_f32_raw),
            "timings_s": dict(timings),
            "diag": d,
        }
        return _proj_rgb(rgb, copy_if_same=False), None, ir_state_skip

    t0 = time.perf_counter()
    defect_mask, core_mask, det_meta = _threshold_hysteresis_v3(analysis, sensitivity=sensitivity)
    timings["hysteresis_s"] = round(time.perf_counter() - t0, 4)
    timings["detection_s"] = round(timings.get("detection_features_s", 0.0) + timings["hysteresis_s"], 4)

    valid_film_mask: np.ndarray = analysis["valid_film_mask"]
    D_rgb: np.ndarray = analysis["D_rgb"]
    res_D: np.ndarray = analysis["res_D"]

    valid_px = max(1, int(np.count_nonzero(valid_film_mask)))
    core_px = int(det_meta["core_px"])
    defect_px = int(det_meta["defect_px"])
    raw_valid_ratio = float(core_px) / float(valid_px)
    defect_ratio = float(defect_px) / float(defect_mask.size)

    common_diag: dict[str, Any] = {
        **analysis.get("meta", {}),
        "sensitivity": round(float(sensitivity), 4),
        "raw_valid_ratio": round(raw_valid_ratio, 6),
        "defect_px": defect_px,
        "defect_ratio": round(defect_ratio, 6),
        "skipped_reason": None,
        **det_meta,
    }

    if defect_ratio > 0.22 or raw_valid_ratio > 0.22:
        common_diag["skipped_reason"] = "defect_ratio_gt_0.22"
        common_diag["timings_s"] = dict(timings)
        if diag is not None:
            diag.update(common_diag)
        return (
            _proj_rgb(rgb, copy_if_same=False),
            None,
            {
                "cleaned_density_f32": None,
                "base_rgb_norm": base_rgb_norm_out,
                "valid_film_mask": _proj_bool(valid_film_mask),
                "core_mask": None,
                "defect_mask": None,
                "ir_aligned_u8": _proj_gray(ir_u8_raw),
                "ir_aligned": _proj_gray(ir_f32_raw),
                "timings_s": dict(timings),
                "diag": common_diag,
            },
        )

    if defect_px == 0:
        common_diag["skipped_reason"] = "defect_ratio_zero"
        common_diag["timings_s"] = dict(timings)
        if diag is not None:
            diag.update(common_diag)
        if need_proj:
            D_zero_state = cv2.resize(D_rgb, (pw, ph), interpolation=cv2.INTER_AREA)
            mask_zero_out = np.zeros((ph, pw), dtype=np.uint8)
            core_zero_out = np.zeros((ph, pw), dtype=np.uint8)
        else:
            D_zero_state = D_rgb if mutate_d_rgb else D_rgb.copy()
            mask_zero_out = np.zeros((H, W), dtype=np.uint8)
            core_zero_out = core_mask
        return (
            _proj_rgb(rgb, copy_if_same=True),
            mask_zero_out,
            {
                "cleaned_density_f32": D_zero_state,
                "base_rgb_norm": base_rgb_norm_out,
                "valid_film_mask": _proj_bool(valid_film_mask),
                "core_mask": core_zero_out,
                "defect_mask": mask_zero_out,
                "ir_aligned_u8": _proj_gray(ir_u8_raw),
                "ir_aligned": _proj_gray(ir_f32_raw),
                "timings_s": dict(timings),
                "diag": common_diag,
            },
        )

    D_out, rest_timings = _restore_density_f32_cc_tight(
        D_rgb,
        defect_mask=defect_mask,
        core_mask=core_mask,
        res_D=res_D,
        valid_film_mask=valid_film_mask,
        dpi=dpi,
        mutate_d_rgb=mutate_d_rgb,
    )
    timings.update(rest_timings)

    defect_mask_out = _proj_mask(defect_mask)
    assert defect_mask_out is not None
    D_out_state = cv2.resize(D_out, (pw, ph), interpolation=cv2.INTER_AREA) if need_proj else D_out

    if reconstruct_rgb:
        t0 = time.perf_counter()
        assert isinstance(base_rgb_norm, np.ndarray)
        max_dn = 65535.0 if rgb.dtype == np.uint16 else 255.0
        if need_proj and rgb.shape[:2] != (H, W):
            cleaned_rgb = _proj_rgb(rgb, copy_if_same=True)
            m_p = defect_mask_out > 0
            if np.any(m_p):
                rgb_m = (base_rgb_norm[None, :] * np.power(10.0, -D_out_state[m_p])) * np.float32(max_dn)
                rgb_m_q = np.clip(rgb_m + 0.5, 0.0, max_dn).astype(rgb.dtype)
                if cleaned_rgb.ndim == 2:
                    cleaned_rgb[m_p] = rgb_m_q[:, 0]
                else:
                    cleaned_rgb[m_p] = rgb_m_q
        else:
            m_bool = defect_mask > 0
            cleaned_rgb = rgb.copy()
            rgb_m = (base_rgb_norm[None, :] * np.power(10.0, -D_out[m_bool])) * np.float32(max_dn)
            rgb_m_q = np.clip(rgb_m + 0.5, 0.0, max_dn).astype(rgb.dtype)
            if cleaned_rgb.ndim == 2:
                cleaned_rgb[m_bool] = rgb_m_q[:, 0]
            else:
                cleaned_rgb[m_bool] = rgb_m_q
            if need_proj:
                cleaned_rgb = cv2.resize(cleaned_rgb, (pw, ph), interpolation=cv2.INTER_AREA)
        timings["reconstruct_rgb_s"] = round(time.perf_counter() - t0, 4)
    else:
        cleaned_rgb = _proj_rgb(rgb, copy_if_same=False)
        timings["reconstruct_rgb_s"] = 0.0

    common_diag["timings_s"] = dict(timings)
    if diag is not None:
        diag.update(common_diag)

    ir_state: dict[str, Any] = {
        "cleaned_density_f32": D_out_state,
        "base_rgb_norm": base_rgb_norm_out,
        "valid_film_mask": _proj_bool(valid_film_mask),
        "core_mask": _proj_mask(core_mask),
        "defect_mask": defect_mask_out,
        "ir_aligned_u8": _proj_gray(ir_u8_raw),
        "ir_aligned": _proj_gray(ir_f32_raw),
        "timings_s": dict(timings),
        "diag": common_diag,
    }
    return cleaned_rgb, defect_mask_out, ir_state


def restore_from_ir_analysis(
    rgb: np.ndarray,
    analysis: dict[str, Any],
    sensitivity: float = 0.55,
    diag: Optional[dict[str, Any]] = None,
    reconstruct_rgb: bool = True,
    target_max_dim: Optional[int] = None,
) -> tuple[np.ndarray, Optional[np.ndarray], dict[str, Any]]:
    """Run sensitivity-dependent v3 thresholding and ROI restoration from cached high-res analysis.

    Never mutates arrays or dicts stored inside `analysis` across repeated calls.
    """
    return _restore_from_ir_analysis_impl(
        rgb,
        analysis,
        sensitivity=sensitivity,
        diag=diag,
        reconstruct_rgb=reconstruct_rgb,
        target_max_dim=target_max_dim,
        mutate_d_rgb=False,
    )


def remove_dust_ir_density(
    rgb: np.ndarray,
    ir: Optional[np.ndarray],
    dpi: int = 4000,
    sensitivity: float = 0.55,
    film_type: str = "color_negative",
    diag: Optional[dict] = None,
    reconstruct_rgb: bool = True,
    keep_ir_aligned: bool = True,
) -> tuple[np.ndarray, Optional[np.ndarray], dict[str, Any]]:
    """Float32 log optical density space v3 IR dust & scratch removal.

    Returns (cleaned_rgb, defect_mask_u8_or_None, ir_state).
    Clean pixels (defect_mask == 0) remain bit-identical to rgb.
    """
    if ir is None or ir.size == 0 or sensitivity <= 0.01:
        return _restore_from_ir_analysis_impl(
            rgb,
            {
                "skip_reason": "ir_none_or_low_sensitivity",
                "dpi": int(dpi),
                "film_type": str(film_type),
                "shape": [int(rgb.shape[0]), int(rgb.shape[1])],
                "ir_aligned_u8": None,
                "ir_aligned": None,
                "valid_film_mask": None,
                "base_rgb_norm": None,
                "timings_s": {},
                "meta": {},
            },
            sensitivity=sensitivity,
            diag=diag,
            reconstruct_rgb=reconstruct_rgb,
            target_max_dim=None,
            mutate_d_rgb=False,
        )
    if str(film_type) == "bw_negative":
        return _restore_from_ir_analysis_impl(
            rgb,
            {
                "skip_reason": "bw_negative",
                "dpi": int(dpi),
                "film_type": str(film_type),
                "shape": [int(rgb.shape[0]), int(rgb.shape[1])],
                "ir_aligned_u8": None,
                "ir_aligned": None,
                "valid_film_mask": None,
                "base_rgb_norm": None,
                "timings_s": {},
                "meta": {},
            },
            sensitivity=sensitivity,
            diag=diag,
            reconstruct_rgb=reconstruct_rgb,
            target_max_dim=None,
            mutate_d_rgb=False,
        )

    analysis = _prepare_ir_analysis_impl(
        rgb,
        ir,
        dpi=dpi,
        film_type=film_type,
        diag=diag,
        keep_ir_aligned=keep_ir_aligned,
    )
    return _restore_from_ir_analysis_impl(
        rgb,
        analysis,
        sensitivity=sensitivity,
        diag=diag,
        reconstruct_rgb=reconstruct_rgb,
        target_max_dim=None,
        mutate_d_rgb=True,
    )


def remove_dust_ir(
    rgb: np.ndarray,
    ir: Optional[np.ndarray],
    sensitivity: float = 0.55,
    diag: Optional[dict] = None,
    dpi: int = 4000,
    film_type: str = "color_negative",
) -> tuple[np.ndarray, Optional[np.ndarray]]:
    """Remove dust and scratches using the scanner's hardware Infrared (IR) channel.

    Returns (cleaned_rgb, defect_mask_u8). Works on both uint8 and uint16 RGB arrays.
    """
    cleaned_rgb, defect_mask, _ = remove_dust_ir_density(
        rgb,
        ir,
        dpi=dpi,
        sensitivity=sensitivity,
        film_type=film_type,
        diag=diag,
        reconstruct_rgb=True,
    )
    return cleaned_rgb, defect_mask


def _filmic_shoulder(x: np.ndarray, knee: float = 0.82, roll: float = 0.28) -> np.ndarray:
    """Apply smooth highlight roll-off above knee so bright skies preserve cloud gradation."""
    pos = np.maximum(0.0, x)
    hi = pos > knee
    if np.any(hi):
        pos = np.where(hi, knee + (1.0 - knee) * np.tanh((pos - knee) / roll), pos)
    return np.clip(pos, 0.0, 1.0)


def _filmic_shadow_toe(x: np.ndarray, toe_knee: float = 0.36, toe_strength: float = 0.32) -> np.ndarray:
    """Apply C1-smooth filmic shadow toe below toe_knee to calm shadow grain without lifting blacks."""
    pos = np.clip(x, 0.0, 1.0)
    if toe_knee <= 1e-4 or toe_strength <= 1e-4:
        return pos
    t = np.clip(1.0 - pos / toe_knee, 0.0, 1.0)
    return np.clip(pos * (1.0 - toe_strength * t * t), 0.0, 1.0)


def apply_unsharp_mask(pos: np.ndarray, amount: float, in_place: bool = False) -> np.ndarray:
    """Apply luminance-only capture sharpening with subtle flat-sky coring (float32-strict)."""
    if amount <= 0.01:
        return pos
    out = pos if (in_place and pos.dtype == np.float32) else pos.astype(np.float32, copy=(not in_place or pos.dtype != np.float32))
    m_lum = np.array([[0.2126, 0.7152, 0.0722]], dtype=np.float32)
    lum = cv2.transform(out, m_lum)
    if lum.ndim == 3:
        lum = lum[..., 0]
    sigma = float(np.clip(min(out.shape[0], out.shape[1]) / 1733.0, 0.8, 2.2))
    blurred = cv2.GaussianBlur(lum, (0, 0), sigmaX=sigma, sigmaY=sigma)
    detail = lum - blurred
    coring = np.abs(detail)
    coring -= np.float32(0.015)
    coring *= np.float32(33.333332)
    np.clip(coring, np.float32(0.0), np.float32(1.0), out=coring)
    delta = detail * coring * np.float32(amount)
    for ch in range(3):
        out[..., ch] += delta
    np.clip(out, np.float32(0.0), np.float32(1.0), out=out)
    return out


def _compute_negative_tone_params(
    roi_d_valid: np.ndarray,
    film_type: str,
    black_clip_pct: float,
    white_clip_pct: float,
    exclude_unexposed_gap: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute (d_low, d_high, gamma_blend) from valid negative density samples."""
    roi_d_full = np.asarray(roi_d_valid, dtype=np.float32).reshape(-1, 3)
    if exclude_unexposed_gap and len(roi_d_full) > 0:
        d_mean = roi_d_full.mean(axis=-1)
        d_max = roi_d_full.max(axis=-1)
        non_gap = ~((d_mean < np.float32(0.045)) & (d_max < np.float32(0.075)))
        has_non_gap = int(np.count_nonzero(non_gap)) > max(64, int(len(roi_d_full) * 0.15))
        roi_d = roi_d_full[non_gap] if has_non_gap else roi_d_full
        lo_pct = max(float(black_clip_pct), 0.5) if has_non_gap else float(black_clip_pct)
        hi_pct = 100.0 - max(float(white_clip_pct), 0.5)
    else:
        roi_d = roi_d_full
        lo_pct = float(black_clip_pct)
        hi_pct = 100.0 - float(white_clip_pct)

    pcts = np.percentile(roi_d, [lo_pct, hi_pct], axis=0).astype(np.float32)
    d_low, d_high = pcts[0], pcts[1]
    span = np.maximum(d_high - d_low, np.float32(0.14)).astype(np.float32)

    gamma_blend = np.ones(3, dtype=np.float32)
    if str(film_type) == "color_negative":
        pos_roi = _filmic_shadow_toe(
            _filmic_shoulder((roi_d - d_low[None, :]) / span[None, :], knee=0.84, roll=0.32),
            toe_knee=0.36,
            toe_strength=0.32,
        )
        med = np.clip(np.median(pos_roi, axis=0), 0.05, 0.95)
        med_gray = float(np.mean(med))
        gamma_ch = np.clip(np.log(med_gray) / np.log(med), 0.80, 1.25)
        gamma_blend = (1.0 + 0.65 * (gamma_ch - 1.0)).astype(np.float32)

    return d_low.astype(np.float32), d_high.astype(np.float32), gamma_blend.astype(np.float32)


def _compute_positive_levels(
    roi_valid: np.ndarray,
    black_clip_pct: float = 0.1,
    white_clip_pct: float = 0.1,
) -> tuple[float, np.ndarray, float]:
    """Compute scalar black/white bounds plus clamped per-channel dark-floor anchor for E-6 slides."""
    valid = np.asarray(roi_valid, dtype=np.float32).reshape(-1, 3)
    lo_pct = float(black_clip_pct)
    hi_pct = 100.0 - float(white_clip_pct)
    lo_scalar = float(np.percentile(valid, lo_pct))
    hi_scalar = float(np.percentile(valid, hi_pct))

    lum_v = (
        np.float32(0.299) * valid[:, 0]
        + np.float32(0.587) * valid[:, 1]
        + np.float32(0.114) * valid[:, 2]
    )
    dark_thr = float(np.percentile(lum_v, max(lo_pct, 1.0)))
    dark_px = valid[lum_v <= np.float32(dark_thr)]
    if len(dark_px) >= 16:
        dark_med = np.median(dark_px, axis=0).astype(np.float32)
        delta_c = np.clip(
            dark_med - np.min(dark_med),
            np.float32(0.0),
            np.float32(POSITIVE_BLACK_FLOOR_MAX_DELTA),
        ).astype(np.float32)
    else:
        delta_c = np.zeros(3, dtype=np.float32)

    lo_rgb = (np.float32(lo_scalar) + delta_c).astype(np.float32)
    return lo_scalar, lo_rgb, hi_scalar


def _apply_positive_tone_curve(pos: np.ndarray) -> np.ndarray:
    """Apply E-6 Candidate D tone curve (gamma 1.14 + gentle C1 shadow toe) preserving highlight headroom."""
    curved = np.power(np.clip(pos, np.float32(0.0), np.float32(1.0)), np.float32(POSITIVE_TONE_GAMMA))
    return _filmic_shadow_toe(
        curved,
        toe_knee=POSITIVE_TOE_KNEE,
        toe_strength=POSITIVE_TOE_STRENGTH,
    ).astype(np.float32, copy=False)


def extract_strip_calibration(
    raw_rgb: np.ndarray | list[np.ndarray] | tuple[np.ndarray, ...],
    film_type: str = "color_negative",
    black_clip_pct: float = 0.1,
    white_clip_pct: float = 0.1,
    border_margin_frac: Optional[float] = None,
    reported_border_margin: Optional[float] = None,
) -> dict[str, Any]:
    """Extract roll/strip-wide film base, density bounds, and neutral WB gamma for color/exposure locking."""
    ft = str(film_type)
    is_pos = _is_positive_film(ft)
    if border_margin_frac is None:
        m = SLIDE_STATS_BORDER_MARGIN_FRAC if is_pos else SAFE_STATS_BORDER_MARGIN_FRAC
    else:
        m = max(0.0, min(0.25, float(border_margin_frac)))
    margin_out = round(float(m if reported_border_margin is None else reported_border_margin), 4)
    samples: list[np.ndarray] = []

    if isinstance(raw_rgb, (list, tuple)):
        per_crop_valid: list[np.ndarray] = []
        genuine_crop_valid: list[np.ndarray] = []
        total_px = 0
        valid_px = 0
        genuine_total_px = 0
        genuine_valid_px = 0
        for crop in raw_rgb:
            if crop is None or crop.size == 0:
                continue
            rgb_src = np.repeat(crop[..., None], 3, axis=2) if crop.ndim == 2 else crop[..., :3]
            h_c, w_c = rgb_src.shape[:2]
            if h_c < 2 or w_c < 2:
                continue
            if is_pos and m > 0.0 and min(h_c, w_c) >= 64:
                y0, y1, x0, x1 = _compute_stats_roi_bounds(rgb_src, None, film_type=ft, margin_frac=m)
            else:
                y0 = int(h_c * m)
                y1 = max(y0 + 1, int(h_c * (1.0 - m)))
                x0 = int(w_c * m)
                x1 = max(x0 + 1, int(w_c * (1.0 - m)))
            stride = 4 if min(h_c, w_c) >= 1000 else 1
            max_dn = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
            part = np.clip(rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
            part_flat = part.reshape(-1, 3)
            if is_pos:
                lum_c = (
                    np.float32(0.299) * part_flat[:, 0]
                    + np.float32(0.587) * part_flat[:, 1]
                    + np.float32(0.114) * part_flat[:, 2]
                )
                in_slide = (lum_c > np.float32(0.025)) & (lum_c < np.float32(0.92))
                n_in_slide = int(np.count_nonzero(in_slide))
                genuine_total_px += int(part_flat.shape[0])
                if float(n_in_slide) / float(max(1, part_flat.shape[0])) >= 0.20:
                    genuine_crop_valid.append(part_flat[in_slide])
                    genuine_valid_px += n_in_slide
            vm_c, _ = _compute_film_stats_mask(part_flat, film_type=ft)
            total_px += int(part_flat.shape[0])
            valid_px += int(np.count_nonzero(vm_c))
            if np.any(vm_c):
                per_crop_valid.append(part_flat[vm_c])
        if not per_crop_valid:
            raise ValueError("No valid frame crops provided for strip calibration.")
        if is_pos and genuine_crop_valid:
            active_crops = genuine_crop_valid
            valid_ratio = float(genuine_valid_px) / float(max(1, genuine_total_px))
        else:
            active_crops = per_crop_valid
            valid_ratio = float(valid_px) / float(max(1, total_px))
        roi_valid = np.concatenate(active_crops, axis=0)

        if ft in ("color_negative", "bw_negative"):
            per_crop_bases = [
                np.maximum(np.percentile(v, 99.6, axis=0), 0.03).astype(np.float32)
                for v in per_crop_valid
                if len(v) >= 32
            ]
            if per_crop_bases:
                base_rgb_norm = np.max(np.stack(per_crop_bases, axis=0), axis=0).astype(np.float32)
            else:
                base_rgb_norm = np.maximum(np.percentile(roi_valid, 99.6, axis=0), 0.03).astype(np.float32)
            roi_d_pooled = (-np.log10(np.clip(roi_valid / base_rgb_norm[None, :], 1e-4, 1.0))).astype(np.float32)
            lo_pct = max(float(black_clip_pct), 0.5)
            hi_pct = min(100.0 - max(float(white_clip_pct), 0.5), C41_LOCK_HI_PCT)

            exposed_d_lows: list[np.ndarray] = []
            exposed_d_highs: list[np.ndarray] = []
            exposed_d_crops: list[np.ndarray] = []
            all_d_lows: list[np.ndarray] = []
            all_d_highs: list[np.ndarray] = []
            all_d_crops: list[np.ndarray] = []
            for v in per_crop_valid:
                if len(v) < 32:
                    continue
                d_f = (-np.log10(np.clip(v / base_rgb_norm[None, :], 1e-4, 1.0))).astype(np.float32)
                fl, fh = np.percentile(d_f, [lo_pct, hi_pct], axis=0)
                all_d_lows.append(fl.astype(np.float32))
                all_d_highs.append(fh.astype(np.float32))
                all_d_crops.append(d_f)
                if float(np.mean(fh - fl)) >= 0.06:
                    exposed_d_lows.append(fl.astype(np.float32))
                    exposed_d_highs.append(fh.astype(np.float32))
                    exposed_d_crops.append(d_f)

            src_d_lows = exposed_d_lows if exposed_d_lows else all_d_lows
            src_d_highs = exposed_d_highs if exposed_d_highs else all_d_highs
            src_d_crops = exposed_d_crops if exposed_d_crops else all_d_crops

            if src_d_lows:
                d_low = np.minimum(
                    np.percentile(np.stack(src_d_lows, axis=0), C41_LOCK_LO_QUANTILE, axis=0),
                    np.float32(C41_LOCK_D_LOW_CAP),
                ).astype(np.float32)
            else:
                d_low = np.minimum(
                    np.percentile(roi_d_pooled, lo_pct, axis=0),
                    np.float32(C41_LOCK_D_LOW_CAP),
                ).astype(np.float32)
            if src_d_highs:
                d_high = np.median(np.stack(src_d_highs, axis=0), axis=0).astype(np.float32)
            else:
                d_high = np.percentile(roi_d_pooled, hi_pct, axis=0).astype(np.float32)
            span = np.maximum(d_high - d_low, np.float32(0.14)).astype(np.float32)

            gamma_blend = np.ones(3, dtype=np.float32)
            if ft == "color_negative":
                gam_list: list[np.ndarray] = []
                for d_f in src_d_crops:
                    pos_f = _filmic_shadow_toe(
                        _filmic_shoulder((d_f - d_low[None, :]) / span[None, :], knee=0.84, roll=0.32),
                        toe_knee=0.36,
                        toe_strength=0.32,
                    )
                    med = np.clip(np.median(pos_f, axis=0), 0.05, 0.95)
                    med_gray = float(np.mean(med))
                    gamma_ch = np.clip(np.log(med_gray) / np.log(med), 0.85, 1.18)
                    gam_list.append(gamma_ch.astype(np.float32))
                if gam_list:
                    gamma_med = np.median(np.stack(gam_list, axis=0), axis=0).astype(np.float32)
                    gamma_blend = (1.0 + 0.55 * (gamma_med - 1.0)).astype(np.float32)

            return {
                "film_type": ft,
                "base_rgb_norm": [float(x) for x in base_rgb_norm],
                "d_low": [float(x) for x in d_low],
                "d_high": [float(x) for x in d_high],
                "gamma_blend": [float(x) for x in gamma_blend],
                "exposure_assist": True,
                "border_margin": margin_out,
                "valid_film_ratio": round(float(valid_ratio), 6),
            }

        lo_p = float(black_clip_pct)
        hi_p = 100.0 - float(white_clip_pct)
        exposed_crops: list[np.ndarray] = []
        for v in active_crops:
            if len(v) < 32:
                continue
            fl, fh = np.percentile(v, [lo_p, hi_p])
            if float(fh - fl) >= 0.04:
                exposed_crops.append(v)
        roi_exposed = np.concatenate(exposed_crops, axis=0) if exposed_crops else roi_valid
        lo_scalar, lo_rgb, hi_scalar = _compute_positive_levels(
            roi_exposed,
            black_clip_pct=black_clip_pct,
            white_clip_pct=white_clip_pct,
        )
        return {
            "film_type": ft,
            "pos_lo": float(lo_scalar),
            "pos_lo_rgb": [float(x) for x in lo_rgb],
            "pos_hi": float(hi_scalar),
            "border_margin": margin_out,
            "valid_film_ratio": round(float(valid_ratio), 6),
        }
    else:
        rgb_src = np.repeat(raw_rgb[..., None], 3, axis=2) if raw_rgb.ndim == 2 else raw_rgb[..., :3]
        H, W = rgb_src.shape[:2]
        if is_pos and m > 0.0 and min(H, W) >= 64:
            y0, y1, x0, x1 = _compute_stats_roi_bounds(rgb_src, None, film_type=ft, margin_frac=m)
        else:
            y0 = int(H * m)
            y1 = max(y0 + 1, int(H * (1.0 - m)))
            x0 = int(W * m)
            x1 = max(x0 + 1, int(W * (1.0 - m)))
        stride = 4 if min(H, W) >= 1000 else 1
        max_dn = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
        roi_s = np.clip(rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
        roi_flat = roi_s.reshape(-1, 3)

    vm, valid_ratio = _compute_film_stats_mask(roi_flat, film_type=ft)
    roi_valid = roi_flat[vm]

    if ft in ("color_negative", "bw_negative"):
        base_rgb_norm = np.maximum(np.percentile(roi_valid, 99.6, axis=0), 0.03).astype(np.float32)
        roi_d_full = (-np.log10(np.clip(roi_valid / base_rgb_norm[None, :], 1e-4, 1.0))).astype(np.float32)
        d_low, d_high, gamma_blend = _compute_negative_tone_params(
            roi_d_full,
            film_type=ft,
            black_clip_pct=black_clip_pct,
            white_clip_pct=white_clip_pct,
            exclude_unexposed_gap=True,
        )
        return {
            "film_type": ft,
            "base_rgb_norm": [float(x) for x in base_rgb_norm],
            "d_low": [float(x) for x in d_low],
            "d_high": [float(x) for x in d_high],
            "gamma_blend": [float(x) for x in gamma_blend],
            "border_margin": margin_out,
            "valid_film_ratio": round(float(valid_ratio), 6),
        }

    lo_scalar, lo_rgb, hi_scalar = _compute_positive_levels(
        roi_valid,
        black_clip_pct=black_clip_pct,
        white_clip_pct=white_clip_pct,
    )
    return {
        "film_type": ft,
        "pos_lo": float(lo_scalar),
        "pos_lo_rgb": [float(x) for x in lo_rgb],
        "pos_hi": float(hi_scalar),
        "border_margin": margin_out,
        "valid_film_ratio": round(float(valid_ratio), 6),
    }


def _develop_to_pos_f32(
    raw_rgb: Optional[np.ndarray],
    params: RenderParams,
    density_f32: Optional[np.ndarray] = None,
    base_rgb_norm: Optional[np.ndarray] = None,
    defect_mask: Optional[np.ndarray] = None,
    valid_film_mask: Optional[np.ndarray] = None,
    develop_diag: Optional[dict[str, Any]] = None,
) -> Optional[np.ndarray]:
    """Direct-LUT + float32-strict film developing returning oriented float32 RGB in [0, 1]."""
    if density_f32 is not None:
        H, W = density_f32.shape[:2]
    elif raw_rgb is not None and raw_rgb.size > 0:
        H, W = raw_rgb.shape[:2]
    else:
        return None

    film_type = str(params.film_type)
    y0, y1, x0, x1 = _compute_stats_roi_bounds(
        raw_rgb,
        density_f32,
        film_type=film_type,
        margin_frac=(SLIDE_STATS_BORDER_MARGIN_FRAC if _is_positive_film(film_type) else SAFE_STATS_BORDER_MARGIN_FRAC),
    )
    stride = 4 if min(H, W) >= 1000 else 1
    roi_vm = (
        valid_film_mask[y0:y1:stride, x0:x1:stride]
        if (valid_film_mask is not None and valid_film_mask.shape[:2] == (H, W))
        else None
    )
    exposure_cal_mode = "per_frame_recalculated"
    used_border_margin = round(float(min(y0 / max(1, H), x0 / max(1, W))), 4)
    stats_valid_film_ratio: Optional[float] = None

    exposure_ev = float(params.exposure_ev)
    contrast = float(params.contrast)
    temperature = float(params.temperature)
    tint = float(params.tint)
    black_clip_pct = float(params.black_clip_pct)
    white_clip_pct = float(params.white_clip_pct)
    saturation = float(params.saturation)
    sharpness = float(params.sharpness)
    rotation_deg = int(params.rotation_deg)
    fine_rotation_deg = float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)
    rotation_crop_mode = str(getattr(params, "rotation_crop_mode", "black_fill") or "black_fill")
    flip_horizontal = bool(params.flip_horizontal)
    cmy_c = int(params.cmy_c)
    cmy_m = int(params.cmy_m)
    cmy_y = int(params.cmy_y)
    cmy_d = int(params.cmy_d)
    eff_ev = exposure_ev - cmy_d * 0.05
    has_cmy_color = (cmy_c != 0) or (cmy_m != 0) or (cmy_y != 0)
    cmy_gain = np.array(
        [2.0 ** (-cmy_c * 0.03), 2.0 ** (-cmy_m * 0.03), 2.0 ** (-cmy_y * 0.03)],
        dtype=np.float32,
    )

    lock = params.locked_calibration
    use_lock = isinstance(lock, dict) and str(lock.get("film_type", "")) == film_type

    if (
        film_type == "bw_negative"
        and density_f32 is None
        and raw_rgb is not None
        and raw_rgb.size > 0
        and raw_rgb.ndim == 2
    ):
        # Dedicated 1-channel B&W negative fast path: avoids full-frame 3x repeat & runs LUT once.
        is_u16 = raw_rgb.dtype == np.uint16
        max_dn = 65535.0 if is_u16 else 255.0
        has_neg_lock = (
            use_lock
            and "base_rgb_norm" in lock
            and "d_low" in lock
            and "d_high" in lock
            and "gamma_blend" in lock
        )
        roi_2d = np.clip(raw_rgb[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
        vm, stats_valid_film_ratio = _compute_film_stats_mask(
            np.repeat(roi_2d[..., None], 3, axis=2),
            film_type="bw_negative",
            valid_film_mask=roi_vm,
        )
        roi_valid_1d = roi_2d[vm]

        if has_neg_lock:
            lock_base_s = np.float32(
                max(float(np.mean(np.array(lock["base_rgb_norm"], dtype=np.float32))), 0.03)
            )
            d_lo_s = np.float32(np.mean(np.array(lock["d_low"], dtype=np.float32)))
            d_hi_s = np.float32(np.mean(np.array(lock["d_high"], dtype=np.float32)))
            exposure_cal_mode = "locked_reused"
            used_border_margin = float(lock.get("border_margin", SAFE_STATS_BORDER_MARGIN_FRAC))
            lock_vfr = lock.get("valid_film_ratio")
            if lock_vfr is not None:
                stats_valid_film_ratio = float(lock_vfr)
            strip_span_s = np.float32(max(float(d_hi_s - d_lo_s), 0.14))
            if bool(lock.get("exposure_assist", False)) and len(roi_valid_1d) >= 32:
                roi_d_lock = (-np.log10(np.clip(roi_valid_1d / lock_base_s, 1e-4, 1.0))).astype(np.float32)
                hi_pct_c = min(100.0 - max(white_clip_pct, 0.5), C41_LOCK_HI_PCT)
                frame_fh_s = float(np.percentile(roi_d_lock, hi_pct_c))
                frame_span_s = max(frame_fh_s - float(d_lo_s), 0.06)
                eff_span_s = float(
                    np.clip(
                        C41_LOCK_EXP_STRIP_WEIGHT * float(strip_span_s)
                        + (1.0 - C41_LOCK_EXP_STRIP_WEIGHT) * frame_span_s,
                        C41_LOCK_EXP_SCALE_MIN * float(strip_span_s),
                        C41_LOCK_EXP_SCALE_MAX * float(strip_span_s),
                    )
                )
                d_hi_s = np.float32(float(d_lo_s) + eff_span_s)
            base_s = lock_base_s
            span_s = np.float32(max(float(d_hi_s - d_lo_s), 0.14))
        else:
            base_s = np.float32(max(float(np.percentile(roi_valid_1d, 99.6)), 0.03))
            roi_d_1d = (-np.log10(np.clip(roi_valid_1d / base_s, 1e-4, 1.0))).astype(np.float32)
            roi_d_3 = np.repeat(roi_d_1d[:, None], 3, axis=1)
            d_low_3, d_high_3, _ = _compute_negative_tone_params(
                roi_d_3,
                film_type="bw_negative",
                black_clip_pct=black_clip_pct,
                white_clip_pct=white_clip_pct,
                exclude_unexposed_gap=False,
            )
            d_lo_s = np.float32(d_low_3[0])
            d_hi_s = np.float32(d_high_3[0])
            span_s = np.float32(max(float(d_hi_s - d_lo_s), 0.14))

        if isinstance(develop_diag, dict):
            develop_diag["exposure_cal_mode"] = exposure_cal_mode
            develop_diag["border_margin"] = round(float(used_border_margin), 4)
            develop_diag["stats_valid_film_ratio"] = (
                round(float(stats_valid_film_ratio), 6) if stats_valid_film_ratio is not None else None
            )
            develop_diag["applied_base_rgb_norm"] = [round(float(base_s), 4)] * 3
            develop_diag["applied_d_low"] = [round(float(d_lo_s), 4)] * 3
            develop_diag["applied_d_high"] = [round(float(d_hi_s), 4)] * 3

        LUT_N = 16384
        d_grid = np.linspace(0.0, 4.0, LUT_N, dtype=np.float32)
        scale_idx = np.float32((LUT_N - 1) / 4.0)
        max_idx = np.float32(LUT_N - 1.00001)

        lin = (d_grid - d_lo_s) / span_s
        g = _filmic_shoulder(lin, knee=0.84, roll=0.32)
        g = _filmic_shadow_toe(g, toe_knee=0.36, toe_strength=0.32)
        sc = g * g * (3.0 - 2.0 * g)
        lut_c = np.clip(0.94 * g + 0.06 * sc, 0.0, 1.0).astype(np.float32)
        dlut_c = np.diff(lut_c)

        can_direct_lut = (raw_rgb.dtype == np.uint8) or (raw_rgb.dtype == np.uint16 and (H * W) >= 131072)
        if can_direct_lut:
            n_lut = 65536 if is_u16 else 256
            dn_grid = np.arange(n_lut, dtype=np.float32)
            d_dn = (-np.log10(np.clip((dn_grid / np.float32(max_dn)) / base_s, 1e-4, 1.0))).astype(np.float32)
            f_dn = np.clip(d_dn * scale_idx, np.float32(0.0), max_idx)
            i0_dn = np.minimum(f_dn.astype(np.int32), LUT_N - 2)
            frac_dn = f_dn - i0_dn.astype(np.float32)
            direct_lut = (lut_c[i0_dn] + frac_dn * dlut_c[i0_dn]).astype(np.float32)
            lum = direct_lut[raw_rgb]
        else:
            d_1d = (-np.log10(np.clip((raw_rgb.astype(np.float32) / np.float32(max_dn)) / base_s, 1e-4, 1.0))).astype(
                np.float32
            )
            f_idx = np.clip(d_1d * scale_idx, np.float32(0.0), max_idx)
            i0 = np.minimum(f_idx.astype(np.int32), LUT_N - 2)
            frac = f_idx - i0.astype(np.float32)
            lum = lut_c[i0] + frac * dlut_c[i0]

        has_exp = abs(eff_ev) > 1e-3
        gain = float(2.0 ** eff_ev)
        has_wb = abs(temperature) > 1e-2 or abs(tint) > 1e-2 or has_cmy_color
        wb = np.array([1.0 + temperature * 0.004, 1.0 - tint * 0.003, 1.0 - temperature * 0.004], dtype=np.float32)
        if has_cmy_color:
            wb = wb * cmy_gain
        has_contrast = abs(contrast - 1.0) > 1e-3

        if has_exp:
            np.clip(lum * np.float32(gain), np.float32(0.0), np.float32(1.0), out=lum)
        if has_wb:
            pos = np.clip(np.stack([lum * wb[0], lum * wb[1], lum * wb[2]], axis=-1), np.float32(0.0), np.float32(1.0))
            if has_contrast:
                centered = pos - np.float32(0.5)
                pos = np.clip(
                    np.float32(0.5) + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(contrast)) * np.float32(0.5),
                    np.float32(0.0),
                    np.float32(1.0),
                )
        else:
            if has_contrast:
                centered = lum - np.float32(0.5)
                lum = np.clip(
                    np.float32(0.5) + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(contrast)) * np.float32(0.5),
                    np.float32(0.0),
                    np.float32(1.0),
                )
            pos = np.stack([lum, lum, lum], axis=-1)
    elif film_type in ("color_negative", "bw_negative"):
        rgb_src = (
            (np.repeat(raw_rgb[..., None], 3, axis=2) if raw_rgb.ndim == 2 else raw_rgb)
            if (raw_rgb is not None and raw_rgb.size > 0)
            else None
        )
        has_neg_lock = (
            use_lock
            and "base_rgb_norm" in lock
            and "d_low" in lock
            and "d_high" in lock
            and "gamma_blend" in lock
        )

        if has_neg_lock:
            lock_base = np.maximum(np.array(lock["base_rgb_norm"], dtype=np.float32), np.float32(0.03))
            d_low = np.array(lock["d_low"], dtype=np.float32)
            d_high = np.array(lock["d_high"], dtype=np.float32)
            gamma_blend = np.array(lock["gamma_blend"], dtype=np.float32)
            lut_base_rgb = lock_base
            exposure_cal_mode = "locked_reused"
            used_border_margin = float(lock.get("border_margin", SAFE_STATS_BORDER_MARGIN_FRAC))
            lock_vfr = lock.get("valid_film_ratio")
            if lock_vfr is not None:
                stats_valid_film_ratio = float(lock_vfr)
            elif valid_film_mask is not None and valid_film_mask.size > 0:
                stats_valid_film_ratio = float(np.count_nonzero(valid_film_mask)) / float(valid_film_mask.size)
            if density_f32 is None:
                assert rgb_src is not None
                base_rgb_norm = lock_base
                ir_density_delta = np.zeros(3, dtype=np.float32)
                D_use = None
                can_direct_lut = (rgb_src.dtype == np.uint8) or (rgb_src.dtype == np.uint16 and (H * W) >= 131072)
            else:
                D_use = density_f32
                if base_rgb_norm is not None:
                    ir_density_delta = np.log10(
                        np.maximum(lock_base, np.float32(1e-4)) / np.maximum(base_rgb_norm, np.float32(1e-4))
                    ).astype(np.float32)
                else:
                    ir_density_delta = np.zeros(3, dtype=np.float32)
                can_direct_lut = (
                    rgb_src is not None
                    and base_rgb_norm is not None
                    and defect_mask is not None
                    and defect_mask.shape[:2] == (H, W)
                    and rgb_src.shape[:2] == (H, W)
                    and rgb_src.dtype in (np.uint16, np.uint8)
                )
            strip_span = np.maximum(d_high - d_low, np.float32(0.14)).astype(np.float32)
            if bool(lock.get("exposure_assist", False)):
                roi_d_lock: Optional[np.ndarray] = None
                if D_use is not None:
                    roi_d_cur = D_use[y0:y1:stride, x0:x1:stride]
                    if base_rgb_norm is not None:
                        roi_s_ea = np.clip(base_rgb_norm[None, None, :] * np.power(10.0, -roi_d_cur), 1e-5, 1.0)
                    elif rgb_src is not None:
                        max_dn_ea = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
                        roi_s_ea = np.clip(
                            rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn_ea),
                            1e-5,
                            1.0,
                        )
                    else:
                        roi_s_ea = np.full(roi_d_cur.shape, 0.5, dtype=np.float32)
                    vm_ea, _ = _compute_film_stats_mask(
                        roi_s_ea, film_type=film_type, valid_film_mask=roi_vm
                    )
                    roi_d_lock = np.clip(
                        roi_d_cur[vm_ea] + ir_density_delta[None, :],
                        np.float32(0.0),
                        np.float32(4.0),
                    )
                elif rgb_src is not None:
                    max_dn_ea = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
                    roi_s_ea = np.clip(
                        rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn_ea),
                        1e-5,
                        1.0,
                    )
                    vm_ea, _ = _compute_film_stats_mask(
                        roi_s_ea, film_type=film_type, valid_film_mask=roi_vm
                    )
                    roi_d_lock = (-np.log10(np.clip(roi_s_ea[vm_ea] / lock_base[None, :], 1e-4, 1.0))).astype(
                        np.float32
                    )
                if roi_d_lock is not None and len(roi_d_lock) >= 32:
                    hi_pct_c = min(100.0 - max(white_clip_pct, 0.5), C41_LOCK_HI_PCT)
                    frame_fh = np.percentile(roi_d_lock, hi_pct_c, axis=0).astype(np.float32)
                    strip_span_mean = float(np.mean(strip_span))
                    span_ratio = strip_span / np.float32(max(strip_span_mean, 1e-4))
                    frame_span_mean = float(np.mean(np.maximum(frame_fh - d_low, np.float32(0.06))))
                    eff_span_mean = float(
                        np.clip(
                            C41_LOCK_EXP_STRIP_WEIGHT * strip_span_mean
                            + (1.0 - C41_LOCK_EXP_STRIP_WEIGHT) * frame_span_mean,
                            C41_LOCK_EXP_SCALE_MIN * strip_span_mean,
                            C41_LOCK_EXP_SCALE_MAX * strip_span_mean,
                        )
                    )
                    d_high = (d_low + np.float32(eff_span_mean) * span_ratio).astype(np.float32)
            span = np.maximum(d_high - d_low, np.float32(0.14)).astype(np.float32)
        else:
            ir_density_delta = np.zeros(3, dtype=np.float32)
            if density_f32 is None:
                assert rgb_src is not None
                is_u16 = rgb_src.dtype == np.uint16
                max_dn = 65535.0 if is_u16 else 255.0
                roi_s = np.clip(rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
                vm, stats_valid_film_ratio = _compute_film_stats_mask(
                    roi_s, film_type=film_type, valid_film_mask=roi_vm
                )
                roi_valid = roi_s[vm]
                base_rgb_norm = np.maximum(np.percentile(roi_valid, 99.6, axis=0), 0.03).astype(np.float32)
                roi_d = (-np.log10(np.clip(roi_valid / base_rgb_norm[None, :], 1e-4, 1.0))).astype(np.float32)
                lut_base_rgb = base_rgb_norm
                D_use = None
                can_direct_lut = (rgb_src.dtype == np.uint8) or (rgb_src.dtype == np.uint16 and (H * W) >= 131072)
            else:
                D_use = density_f32
                roi_d_full = D_use[y0:y1:stride, x0:x1:stride]
                # Prioritize restored (base_rgb_norm, D_use) over raw_rgb so opaque dark dust
                # inside the ROI does not shift vm / d_low / d_high / gamma_blend.
                if base_rgb_norm is not None:
                    roi_s = np.clip(base_rgb_norm[None, None, :] * np.power(10.0, -roi_d_full), 1e-5, 1.0)
                elif rgb_src is not None:
                    max_dn = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
                    roi_s = np.clip(rgb_src[y0:y1:stride, x0:x1:stride].astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
                else:
                    roi_s = np.full(roi_d_full.shape, 0.5, dtype=np.float32)
                vm, stats_valid_film_ratio = _compute_film_stats_mask(
                    roi_s, film_type=film_type, valid_film_mask=roi_vm
                )
                roi_d = roi_d_full[vm]
                lut_base_rgb = base_rgb_norm
                can_direct_lut = (
                    rgb_src is not None
                    and base_rgb_norm is not None
                    and defect_mask is not None
                    and defect_mask.shape[:2] == (H, W)
                    and rgb_src.shape[:2] == (H, W)
                    and rgb_src.dtype in (np.uint16, np.uint8)
                )

            d_low, d_high, gamma_blend = _compute_negative_tone_params(
                roi_d,
                film_type=film_type,
                black_clip_pct=black_clip_pct,
                white_clip_pct=white_clip_pct,
                exclude_unexposed_gap=False,
            )
            span = np.maximum(d_high - d_low, np.float32(0.14)).astype(np.float32)

        if isinstance(develop_diag, dict):
            applied_base = lut_base_rgb if lut_base_rgb is not None else base_rgb_norm
            develop_diag["exposure_cal_mode"] = exposure_cal_mode
            develop_diag["border_margin"] = round(float(used_border_margin), 4)
            develop_diag["stats_valid_film_ratio"] = (
                round(float(stats_valid_film_ratio), 6) if stats_valid_film_ratio is not None else None
            )
            if applied_base is not None:
                develop_diag["applied_base_rgb_norm"] = [round(float(v), 4) for v in applied_base]
            develop_diag["applied_d_low"] = [round(float(v), 4) for v in d_low]
            develop_diag["applied_d_high"] = [round(float(v), 4) for v in d_high]

        LUT_N = 16384
        d_grid = np.linspace(0.0, 4.0, LUT_N, dtype=np.float32)
        scale_idx = np.float32((LUT_N - 1) / 4.0)
        max_idx = np.float32(LUT_N - 1.00001)

        has_exp = abs(eff_ev) > 1e-3
        gain = float(2.0 ** eff_ev)
        has_wb = abs(temperature) > 1e-2 or abs(tint) > 1e-2 or has_cmy_color
        wb = np.array([1.0 + temperature * 0.004, 1.0 - tint * 0.003, 1.0 - temperature * 0.004], dtype=np.float32)
        if has_cmy_color:
            wb = wb * cmy_gain
        has_contrast = abs(contrast - 1.0) > 1e-3

        m_bool = (defect_mask > 0) if defect_mask is not None else None
        planes: list[np.ndarray] = []

        if can_direct_lut:
            assert rgb_src is not None and lut_base_rgb is not None
            is_u16 = rgb_src.dtype == np.uint16
            max_dn = 65535.0 if is_u16 else 255.0
            n_lut = 65536 if is_u16 else 256
            dn_grid = np.arange(n_lut, dtype=np.float32)

        for ch in range(3):
            lin = (d_grid - d_low[ch]) / span[ch]
            g = _filmic_shoulder(lin, knee=0.84, roll=0.32)
            if film_type == "color_negative":
                g = np.power(np.clip(g, 1e-6, 1.0), gamma_blend[ch])
            g = _filmic_shadow_toe(g, toe_knee=0.36, toe_strength=0.32)
            sc = g * g * (3.0 - 2.0 * g)
            g = np.clip(0.94 * g + 0.06 * sc, 0.0, 1.0)

            if film_type == "color_negative":
                if has_exp:
                    g = np.clip(g * gain, 0.0, 1.0)
                if has_wb:
                    g = np.clip(g * wb[ch], 0.0, 1.0)
                if has_contrast:
                    centered = g - 0.5
                    g = np.clip(0.5 + np.sign(centered) * np.power(np.abs(centered) * 2.0, contrast) * 0.5, 0.0, 1.0)

            lut_c = g.astype(np.float32)
            dlut_c = np.diff(lut_c)

            if can_direct_lut:
                assert lut_base_rgb is not None
                d_dn = (-np.log10(np.clip((dn_grid / np.float32(max_dn)) / lut_base_rgb[ch], 1e-4, 1.0))).astype(
                    np.float32
                )
                f_dn = np.clip(d_dn * scale_idx, np.float32(0.0), max_idx)
                i0_dn = np.minimum(f_dn.astype(np.int32), LUT_N - 2)
                frac_dn = f_dn - i0_dn.astype(np.float32)
                direct_lut_ch = (lut_c[i0_dn] + frac_dn * dlut_c[i0_dn]).astype(np.float32)
                plane = direct_lut_ch[rgb_src[..., ch]]
                if D_use is not None and m_bool is not None and np.any(m_bool):
                    d_m = np.clip(D_use[m_bool, ch] + ir_density_delta[ch], np.float32(0.0), np.float32(4.0))
                    f_m = np.clip(d_m * scale_idx, np.float32(0.0), max_idx)
                    i0_m = np.minimum(f_m.astype(np.int32), LUT_N - 2)
                    frac_m = f_m - i0_m.astype(np.float32)
                    plane[m_bool] = lut_c[i0_m] + frac_m * dlut_c[i0_m]
                planes.append(plane)
            else:
                if D_use is None:
                    assert rgb_src is not None and lut_base_rgb is not None
                    is_u16 = rgb_src.dtype == np.uint16
                    max_dn = 65535.0 if is_u16 else 255.0
                    d_ch = (-np.log10(np.clip((rgb_src[..., ch].astype(np.float32) / np.float32(max_dn)) / lut_base_rgb[ch], 1e-4, 1.0))).astype(np.float32)
                    f_idx = np.clip(d_ch * scale_idx, np.float32(0.0), max_idx)
                else:
                    d_ch = np.clip(D_use[..., ch] + ir_density_delta[ch], np.float32(0.0), np.float32(4.0))
                    f_idx = np.clip(d_ch * scale_idx, np.float32(0.0), max_idx)
                i0 = np.minimum(f_idx.astype(np.int32), LUT_N - 2)
                frac = f_idx - i0.astype(np.float32)
                planes.append(lut_c[i0] + frac * dlut_c[i0])

        pos = cv2.merge(planes)
        del planes

        if film_type == "bw_negative":
            lum = cv2.transform(pos, np.array([[0.299, 0.587, 0.114]], dtype=np.float32))
            if lum.ndim == 3:
                lum = lum[..., 0]
            if has_exp:
                np.clip(lum * np.float32(gain), np.float32(0.0), np.float32(1.0), out=lum)
            if has_wb:
                pos = np.clip(np.stack([lum * wb[0], lum * wb[1], lum * wb[2]], axis=-1), np.float32(0.0), np.float32(1.0))
                if has_contrast:
                    centered = pos - np.float32(0.5)
                    pos = np.clip(
                        np.float32(0.5) + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(contrast)) * np.float32(0.5),
                        np.float32(0.0),
                        np.float32(1.0),
                    )
            else:
                if has_contrast:
                    centered = lum - np.float32(0.5)
                    lum = np.clip(
                        np.float32(0.5) + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(contrast)) * np.float32(0.5),
                        np.float32(0.0),
                        np.float32(1.0),
                    )
                pos = np.stack([lum, lum, lum], axis=-1)
    else:
        # Slide / Positive film: normal contract provides raw_rgb (reconstruct_rgb=True).
        # Defensive density inverse fallback only when raw_rgb is unavailable.
        if raw_rgb is not None and raw_rgb.size > 0:
            rgb_src = np.repeat(raw_rgb[..., None], 3, axis=2) if raw_rgb.ndim == 2 else raw_rgb
            max_dn = 65535.0 if rgb_src.dtype == np.uint16 else 255.0
            img = np.clip(rgb_src.astype(np.float32) / np.float32(max_dn), 1e-5, 1.0)
        elif density_f32 is not None and base_rgb_norm is not None:
            img = np.clip(base_rgb_norm[None, None, :] * np.power(10.0, -density_f32), 1e-5, 1.0).astype(np.float32)
        else:
            return None

        if bool(getattr(params, "linear_raw_mode", False)):
            # IT8 target capture / external profiling: pure linear post-IR RGB, orientation only
            return apply_frame_orientation(
                img,
                rotation_deg=rotation_deg,
                fine_rotation_deg=fine_rotation_deg,
                flip_horizontal=flip_horizontal,
                border_mode=rotation_crop_mode,
            )

        icc_path = getattr(params, "icc_profile_path", None)
        icc_pos: Optional[np.ndarray] = None
        if icc_path and os.path.isfile(str(icc_path)):
            try:
                from .it8_calibration import apply_icc_profile_f32

                icc_pos = apply_icc_profile_f32(
                    img,
                    str(icc_path),
                    output_space=str(getattr(params, "icc_output_space", "sRGB") or "sRGB"),
                )
            except Exception as exc:
                append_scan_debug_log("icc_transform_fallback", {"icc_profile_path": str(icc_path), "error": repr(exc)})
                icc_pos = None

        if icc_pos is not None:
            # Calibrated colorimetry: bypass per-frame auto-levels and the generic 1/2.2 gamma entirely.
            pos = np.clip(icc_pos, np.float32(0.0), np.float32(1.0)).astype(np.float32, copy=False)
        else:
            if not bool(getattr(params, "slide_auto_levels", True)):
                lo_scalar, hi = 0.0, 1.0
                lo_rgb = np.zeros(3, dtype=np.float32)
                apply_slide_curve = False
                exposure_cal_mode = "slide_no_auto_levels"
            elif use_lock and "pos_lo" in lock and "pos_hi" in lock:
                lo_scalar = float(lock["pos_lo"])
                hi = float(lock["pos_hi"])
                raw_lo_rgb = lock.get("pos_lo_rgb")
                if isinstance(raw_lo_rgb, (list, tuple, np.ndarray)) and len(raw_lo_rgb) == 3:
                    lo_rgb = np.array(raw_lo_rgb, dtype=np.float32)
                else:
                    lo_rgb = np.full(3, lo_scalar, dtype=np.float32)
                apply_slide_curve = True
                exposure_cal_mode = "locked_reused"
                used_border_margin = float(lock.get("border_margin", SLIDE_STATS_BORDER_MARGIN_FRAC))
                lock_vfr = lock.get("valid_film_ratio")
                if lock_vfr is not None:
                    stats_valid_film_ratio = float(lock_vfr)
                elif valid_film_mask is not None and valid_film_mask.size > 0:
                    stats_valid_film_ratio = float(np.count_nonzero(valid_film_mask)) / float(valid_film_mask.size)
            else:
                roi = img[y0:y1:stride, x0:x1:stride]
                vm, stats_valid_film_ratio = _compute_film_stats_mask(
                    roi, film_type=film_type, valid_film_mask=roi_vm
                )
                roi_valid = roi[vm]
                lo_scalar, lo_rgb, hi = _compute_positive_levels(
                    roi_valid,
                    black_clip_pct=black_clip_pct,
                    white_clip_pct=white_clip_pct,
                )
                apply_slide_curve = True
            if isinstance(develop_diag, dict):
                develop_diag["exposure_cal_mode"] = exposure_cal_mode
                develop_diag["border_margin"] = round(float(used_border_margin), 4)
                develop_diag["stats_valid_film_ratio"] = (
                    round(float(stats_valid_film_ratio), 6) if stats_valid_film_ratio is not None else None
                )
                develop_diag["applied_pos_lo"] = round(float(lo_scalar), 4)
                develop_diag["applied_pos_lo_rgb"] = [round(float(v), 4) for v in lo_rgb]
                develop_diag["applied_pos_hi"] = round(float(hi), 4)
            span_c = np.maximum(np.float32(hi) - lo_rgb, np.float32(0.05))
            pos = np.clip(
                (img - lo_rgb[None, None, :]) / span_c[None, None, :],
                np.float32(0.0),
                np.float32(1.0),
            )
            if apply_slide_curve:
                # Epson ESC/I-2 FS W (gamma_byte=0x00) already returns gamma-encoded 16-bit RGB;
                # apply Candidate D (gamma 1.14 + gentle shadow toe) instead of another 1/2.2 lift.
                pos = _apply_positive_tone_curve(pos)

        if abs(eff_ev) > 1e-3:
            pos = np.clip(pos * np.float32(2.0 ** eff_ev), np.float32(0.0), np.float32(1.0))
        if abs(temperature) > 1e-2 or abs(tint) > 1e-2 or has_cmy_color:
            wb = np.array([1.0 + temperature * 0.004, 1.0 - tint * 0.003, 1.0 - temperature * 0.004], dtype=np.float32)
            if has_cmy_color:
                wb = wb * cmy_gain
            pos = np.clip(pos * wb[None, None, :], np.float32(0.0), np.float32(1.0))
        if abs(contrast - 1.0) > 1e-3:
            centered = pos - np.float32(0.5)
            pos = np.clip(
                np.float32(0.5) + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(contrast)) * np.float32(0.5),
                np.float32(0.0),
                np.float32(1.0),
            )

    eff_sat = float(saturation) * 0.92 if film_type == "color_negative" else float(saturation)
    if abs(eff_sat - 1.0) > 1e-3 and film_type != "bw_negative":
        s = eff_sat
        inv_s = 1.0 - s
        m_sat = np.array(
            [
                [inv_s * 0.2126 + s, inv_s * 0.7152, inv_s * 0.0722],
                [inv_s * 0.2126, inv_s * 0.7152 + s, inv_s * 0.0722],
                [inv_s * 0.2126, inv_s * 0.7152, inv_s * 0.0722 + s],
            ],
            dtype=np.float32,
        )
        pos = cv2.transform(pos, m_sat)
        np.clip(pos, np.float32(0.0), np.float32(1.0), out=pos)

    pos = apply_unsharp_mask(pos, sharpness, in_place=True)

    pos = apply_frame_orientation(
        pos,
        rotation_deg=rotation_deg,
        fine_rotation_deg=fine_rotation_deg,
        flip_horizontal=flip_horizontal,
        border_mode=rotation_crop_mode,
    )

    return pos


def _prepare_ir_and_develop_inputs(
    raw_rgb: np.ndarray,
    params: RenderParams,
    raw_ir: Optional[np.ndarray],
    ir_diag: Optional[dict],
    dpi: int,
    ir_state: Optional[dict[str, Any]],
) -> tuple[np.ndarray, Optional[np.ndarray], Optional[np.ndarray], Optional[np.ndarray], Optional[np.ndarray]]:
    work_rgb = raw_rgb
    active_state = ir_state
    if (
        active_state is None
        and params.ir_dust_removal
        and raw_ir is not None
        and str(params.film_type) != "bw_negative"
    ):
        need_rgb = _is_positive_film(params.film_type)
        work_rgb, _, active_state = remove_dust_ir_density(
            work_rgb,
            raw_ir,
            dpi=dpi,
            sensitivity=params.ir_sensitivity,
            film_type=params.film_type,
            diag=ir_diag,
            reconstruct_rgb=need_rgb,
        )
    density_f32 = active_state.get("cleaned_density_f32") if active_state else None
    base_rgb_norm = active_state.get("base_rgb_norm") if active_state else None
    defect_mask = active_state.get("defect_mask") if active_state else None
    valid_film_mask = active_state.get("valid_film_mask") if active_state else None
    return work_rgb, density_f32, base_rgb_norm, defect_mask, valid_film_mask


def develop_film_frame(
    raw_rgb: np.ndarray,
    params: RenderParams,
    raw_ir: Optional[np.ndarray] = None,
    output_16bit: bool = False,
    ir_diag: Optional[dict] = None,
    dpi: int = 4000,
    ir_state: Optional[dict[str, Any]] = None,
) -> np.ndarray:
    """Convert linear/raw scanner RGB (+ optional IR) into finished positive RGB."""
    density_in = ir_state.get("cleaned_density_f32") if ir_state else None
    if (raw_rgb is None or raw_rgb.size == 0) and density_in is None:
        return np.zeros((100, 150, 3), dtype=np.uint16 if output_16bit else np.uint8)

    work_rgb, density_f32, base_rgb_norm, defect_mask, valid_film_mask = _prepare_ir_and_develop_inputs(
        raw_rgb, params, raw_ir, ir_diag, dpi, ir_state
    )
    pos = _develop_to_pos_f32(
        work_rgb,
        params,
        density_f32=density_f32,
        base_rgb_norm=base_rgb_norm,
        defect_mask=defect_mask,
        valid_film_mask=valid_film_mask,
        develop_diag=ir_diag,
    )
    if pos is None:
        return np.zeros((100, 150, 3), dtype=np.uint16 if output_16bit else np.uint8)

    if output_16bit:
        return np.clip(pos * np.float32(65535.0) + np.float32(0.5), np.float32(0.0), np.float32(65535.0)).astype(np.uint16)
    return np.clip(pos * np.float32(255.0) + np.float32(0.5), np.float32(0.0), np.float32(255.0)).astype(np.uint8)


def develop_film_frame_pair(
    raw_rgb: np.ndarray,
    params: RenderParams,
    raw_ir: Optional[np.ndarray] = None,
    ir_diag: Optional[dict] = None,
    dpi: int = 4000,
    ir_state: Optional[dict[str, Any]] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Develop 16-bit and 8-bit positive RGB outputs from a single ToneLUT + USM evaluation."""
    density_in = ir_state.get("cleaned_density_f32") if ir_state else None
    if (raw_rgb is None or raw_rgb.size == 0) and density_in is None:
        return (
            np.zeros((100, 150, 3), dtype=np.uint16),
            np.zeros((100, 150, 3), dtype=np.uint8),
        )

    work_rgb, density_f32, base_rgb_norm, defect_mask, valid_film_mask = _prepare_ir_and_develop_inputs(
        raw_rgb, params, raw_ir, ir_diag, dpi, ir_state
    )
    pos = _develop_to_pos_f32(
        work_rgb,
        params,
        density_f32=density_f32,
        base_rgb_norm=base_rgb_norm,
        defect_mask=defect_mask,
        valid_film_mask=valid_film_mask,
        develop_diag=ir_diag,
    )
    if pos is None:
        return (
            np.zeros((100, 150, 3), dtype=np.uint16),
            np.zeros((100, 150, 3), dtype=np.uint8),
        )

    img16 = np.clip(pos * np.float32(65535.0) + np.float32(0.5), np.float32(0.0), np.float32(65535.0)).astype(np.uint16)
    img8 = np.clip(pos * np.float32(255.0) + np.float32(0.5), np.float32(0.0), np.float32(255.0)).astype(np.uint8)
    return img16, img8


def _inscribed_rotated_rect(w: int, h: int, angle_deg: float) -> tuple[int, int]:
    """Compute the largest centered axis-aligned rectangle inside a w×h image rotated by angle_deg."""
    theta = abs(math.radians(float(angle_deg)))
    if theta < 1e-7 or w <= 8 or h <= 8:
        return int(w), int(h)
    sin_a = abs(math.sin(theta))
    cos_a = abs(math.cos(theta))
    width_is_longer = w >= h
    side_long, side_short = (float(w), float(h)) if width_is_longer else (float(h), float(w))
    if side_short <= 2.0 * sin_a * cos_a * side_long or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * side_short
        if width_is_longer:
            wr, hr = x / max(sin_a, 1e-9), x / max(cos_a, 1e-9)
        else:
            wr, hr = x / max(cos_a, 1e-9), x / max(sin_a, 1e-9)
    else:
        cos_2a = cos_a * cos_a - sin_a * sin_a
        wr = (float(w) * cos_a - float(h) * sin_a) / cos_2a
        hr = (float(h) * cos_a - float(w) * sin_a) / cos_2a
    cw = max(8, min(int(w), int(math.floor(wr))))
    ch = max(8, min(int(h), int(math.floor(hr))))
    return cw, ch


def apply_frame_orientation(
    img: np.ndarray,
    rotation_deg: int = 0,
    fine_rotation_deg: float = 0.0,
    flip_horizontal: bool = False,
    border_mode: str = "black_fill",
) -> np.ndarray:
    """Apply lossless 90° rotation, optional horizontal flip, and optional fine tilt rotation.

    Parameters
    ----------
    img:
        2D ``(H, W)`` or 3D ``(H, W, C)`` array (``uint8``, ``uint16``, or floating).
    rotation_deg:
        Coarse clockwise rotation in degrees (quantized to 0/90/180/270).
    fine_rotation_deg:
        Fine clockwise tilt angle in degrees (typically ``-15.0..+15.0``).
    flip_horizontal:
        Apply horizontal mirror after 90° rotation.
    border_mode:
        ``"black_fill"`` (keep full frame size with 0-filled corners) or ``"auto_crop"``
        (center-crop to the largest clean inscribed axis-aligned rectangle).
    """
    out = np.asarray(img)
    if out.size == 0 or out.ndim < 2:
        return out

    rot = (int(rotation_deg) % 360) // 90
    if rot == 1:
        out = np.rot90(out, k=3)
    elif rot == 2:
        out = np.rot90(out, k=2)
    elif rot == 3:
        out = np.rot90(out, k=1)
    if flip_horizontal:
        out = np.fliplr(out)

    fine_deg = float(fine_rotation_deg or 0.0)
    if abs(fine_deg) > 1e-4:
        fine_deg = max(-45.0, min(45.0, fine_deg))
        h, w = int(out.shape[0]), int(out.shape[1])
        src_dtype = out.dtype
        out_contig = np.ascontiguousarray(out)
        mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -fine_deg, 1.0)
        if src_dtype == np.uint16:
            warped = cv2.warpAffine(
                out_contig.astype(np.float32),
                mat,
                (w, h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
            out = np.clip(np.rint(warped), 0.0, 65535.0).astype(np.uint16)
        elif src_dtype == np.uint8:
            warped = cv2.warpAffine(
                out_contig,
                mat,
                (w, h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
            out = warped.astype(np.uint8, copy=False)
        elif np.issubdtype(src_dtype, np.floating):
            lo = float(np.nanmin(out_contig)) if out_contig.size > 0 else 0.0
            hi = float(np.nanmax(out_contig)) if out_contig.size > 0 else 1.0
            clip_lo = 0.0 if lo >= 0.0 else lo
            clip_hi = 1.0 if (lo >= 0.0 and hi <= 1.0) else hi
            warped = cv2.warpAffine(
                out_contig.astype(np.float32, copy=False),
                mat,
                (w, h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
            out = np.clip(warped, clip_lo, clip_hi).astype(src_dtype, copy=False)
        else:
            out = cv2.warpAffine(
                out_contig,
                mat,
                (w, h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )

        if str(border_mode or "black_fill").strip().lower() == "auto_crop":
            cw, ch = _inscribed_rotated_rect(w, h, fine_deg)
            x0 = (w - cw) // 2
            y0 = (h - ch) // 2
            out = out[y0 : y0 + ch, x0 : x0 + cw]

    return np.ascontiguousarray(out)


def prepare_linear_raw_frame(
    raw_rgb: np.ndarray,
    rotation_deg: int = 0,
    flip_horizontal: bool = False,
    fine_rotation_deg: float = 0.0,
    border_mode: str = "black_fill",
) -> np.ndarray:
    """Prepare a Gamma 1.0 linear 16-bit RGB frame for external development (e.g. NLP).

    Preserves raw scanner values with zero inversion, orange-mask removal, gamma encoding,
    Filmic LUT, exposure/contrast/WB/CMY/saturation/sharpening, or ICC conversion.
    Applies coarse/fine rotation and horizontal flip in the exact same order and direction as
    ``develop_film_frame()``.
    """
    arr = np.asarray(raw_rgb)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, axis=2)
    elif arr.ndim == 3 and arr.shape[2] == 1:
        arr = np.repeat(arr, 3, axis=2)
    elif arr.ndim == 3 and arr.shape[2] > 3:
        arr = arr[..., :3]
    elif arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"Expected 2D or 3-channel RGB array, got shape {arr.shape}")

    if arr.dtype == np.uint16:
        out = arr
    elif arr.dtype == np.uint8:
        out = arr.astype(np.uint16) * np.uint16(257)
    elif np.issubdtype(arr.dtype, np.floating):
        out = np.clip(np.rint(arr.astype(np.float64) * 65535.0), 0.0, 65535.0).astype(np.uint16)
    else:
        out = np.clip(arr, 0, 65535).astype(np.uint16)

    out = apply_frame_orientation(
        out,
        rotation_deg=rotation_deg,
        fine_rotation_deg=fine_rotation_deg,
        flip_horizontal=flip_horizontal,
        border_mode=border_mode,
    )
    return np.ascontiguousarray(out)


def develop_overview_preview(raw_rgb: np.ndarray, film_type: str = "color_negative") -> np.ndarray:
    """Fast light-table overview preview: isolates translucent film from holder/glass for clean inversion."""
    arr = np.asarray(raw_rgb)
    if arr.size == 0:
        return np.zeros((100, 150, 3), dtype=np.uint8)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, axis=2)
    elif arr.ndim == 3 and arr.shape[2] == 1:
        arr = np.repeat(arr, 3, axis=2)
    elif arr.ndim == 3 and arr.shape[2] > 3:
        arr = arr[..., :3]

    if arr.dtype == np.uint16:
        f = arr.astype(np.float32) / np.float32(65535.0)
    elif arr.dtype == np.uint8:
        f = arr.astype(np.float32) / np.float32(255.0)
    else:
        f = np.clip(arr.astype(np.float32), 0.0, 1.0)

    if _is_positive_film(film_type):
        h, w = f.shape[:2]
        stride = 4 if min(h, w) >= 1000 else 1
        sample = f[::stride, ::stride]
        lum = (
            np.float32(0.299) * sample[..., 0]
            + np.float32(0.587) * sample[..., 1]
            + np.float32(0.114) * sample[..., 2]
        )
        vm = (lum > np.float32(0.025)) & (lum < np.float32(0.92))
        if int(np.count_nonzero(vm)) >= max(64, int(lum.size * 0.02)):
            _, lo_rgb, hi = _compute_positive_levels(sample[vm], black_clip_pct=0.1, white_clip_pct=0.1)
            span_c = np.maximum(np.float32(hi) - lo_rgb, np.float32(0.05))
            pos = np.clip(
                (f - lo_rgb[None, None, :]) / span_c[None, None, :],
                np.float32(0.0),
                np.float32(1.0),
            )
            pos = _apply_positive_tone_curve(pos)
            return np.clip(pos * np.float32(255.0) + np.float32(0.5), 0.0, 255.0).astype(np.uint8)
        return np.clip(f * np.float32(255.0) + np.float32(0.5), 0.0, 255.0).astype(np.uint8)

    h, w = f.shape[:2]
    lum = f.mean(axis=2)
    raw_film = ((lum > 0.04) & (lum < 0.85)).astype(np.uint8)
    k = max(3, min(11, (min(h, w) // 60) | 1))
    core_film = cv2.erode(raw_film, np.ones((k, k), np.uint8), iterations=1).astype(bool)

    ft = str(film_type).strip().lower()
    if ft != "bw_negative":
        c41_core = core_film & (f[:, :, 0] > f[:, :, 2] * np.float32(1.15))
        stats_mask = c41_core if int(c41_core.sum()) > 200 else core_film
    else:
        stats_mask = core_film

    if int(stats_mask.sum()) <= 200:
        stats_mask = (lum > 0.01) & (lum < 0.99)
    if int(stats_mask.sum()) <= 50:
        stats_mask = np.ones((h, w), dtype=bool)

    base = np.maximum(np.percentile(f[stats_mask], 98.5, axis=0), np.float32(0.02))
    dens = -np.log10(np.clip(f / base[None, None, :], np.float32(1e-4), np.float32(1.5)))
    lo = np.percentile(dens[stats_mask], 1.0, axis=0)
    hi = np.percentile(dens[stats_mask], 99.0, axis=0)
    span = np.maximum(hi - lo, np.float32(0.08))
    norm = np.clip((dens - lo[None, None, :]) / span[None, None, :], 0.0, 1.0)
    disp = np.clip((norm ** np.float32(0.78)) * 255.0, 0.0, 255.0).astype(np.uint8)

    if ft == "bw_negative":
        g = np.clip(
            disp[:, :, 0].astype(np.float32) * 0.299
            + disp[:, :, 1].astype(np.float32) * 0.587
            + disp[:, :, 2].astype(np.float32) * 0.114,
            0.0,
            255.0,
        ).astype(np.uint8)
        disp = np.stack([g, g, g], axis=-1)

    is_holder = lum <= np.float32(0.030)
    is_glass = lum >= np.float32(0.85)
    k_pen = max(5, min(21, (min(h, w) // 45) | 1))
    el_pen = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_pen, k_pen))
    border_penumbra = (
        (cv2.dilate(is_holder.astype(np.uint8), el_pen) > 0)
        & (cv2.dilate(is_glass.astype(np.uint8), el_pen) > 0)
    )
    if ft != "bw_negative":
        neutral_flare = (lum > np.float32(0.030)) & (lum < np.float32(0.85)) & (
            f[..., 0] <= f[..., 2] * np.float32(1.18)
        )
        seed = is_holder | is_glass
        n_cc, lbl = cv2.connectedComponents((seed | neutral_flare).astype(np.uint8), connectivity=8)
        bg_labels = np.zeros(n_cc, dtype=bool)
        if n_cc > 1:
            seed_lbls = np.unique(lbl[seed])
            bg_labels[seed_lbls] = True
            bg_labels[0] = False
        bg_flood = bg_labels[lbl]
        el_5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        glass_halo = (cv2.dilate(is_glass.astype(np.uint8), el_5) > 0) & (
            f[..., 0] <= f[..., 2] * np.float32(1.25)
        )
        penumbra_mask = (border_penumbra | bg_flood | glass_halo) & (~is_holder) & (~is_glass)
    else:
        penumbra_mask = border_penumbra & (~is_holder) & (~is_glass)

    disp[penumbra_mask] = (24, 29, 36)
    disp[is_holder] = (18, 22, 28)
    disp[is_glass] = (42, 48, 58)
    return np.ascontiguousarray(disp)


def _write_tiff_with_icc(rgb: np.ndarray, path: str, dpi: int, icc_profile: bytes) -> None:
    """Pure-struct uncompressed baseline TIFF 6.0 (8/16-bit RGB) with DPI tags and ICCProfile tag 34675."""
    import struct

    arr = np.asarray(rgb)
    if arr.ndim == 2:
        arr = np.repeat(arr[..., None], 3, axis=2)
    arr = arr[..., :3]
    if arr.dtype == np.uint16:
        bps = 16
        data = np.ascontiguousarray(arr.astype("<u2", copy=False))
    elif arr.dtype == np.uint8:
        bps = 8
        data = np.ascontiguousarray(arr)
    else:
        bps = 16
        data = np.ascontiguousarray(np.clip(np.rint(arr.astype(np.float64) * 65535.0), 0, 65535).astype("<u2"))
    h, w = int(data.shape[0]), int(data.shape[1])
    row_bytes = w * 3 * (bps // 8)
    rows_per_strip = max(1, min(h, (1 << 20) // max(1, row_bytes)))
    n_strips = (h + rows_per_strip - 1) // rows_per_strip
    strip_counts = [min(rows_per_strip, h - i * rows_per_strip) * row_bytes for i in range(n_strips)]
    icc = bytes(icc_profile)
    res = int(max(1, dpi))

    SHORT, LONG, RATIONAL, UNDEFINED = 3, 4, 5, 7
    n_tags = 15
    ifd_off = 8
    extra_off = ifd_off + 2 + 12 * n_tags + 4
    extra = bytearray()

    def _alloc(blob: bytes) -> int:
        nonlocal extra
        if len(extra) % 2:
            extra += b"\x00"
        off = extra_off + len(extra)
        extra += blob
        return off

    bps_off = _alloc(struct.pack("<3H", bps, bps, bps))
    xres_off = _alloc(struct.pack("<II", res, 1))
    yres_off = _alloc(struct.pack("<II", res, 1))
    icc_off = _alloc(icc)
    counts_off = _alloc(struct.pack(f"<{n_strips}I", *strip_counts)) if n_strips > 1 else 0
    offsets_off = _alloc(b"\x00" * (4 * n_strips)) if n_strips > 1 else 0
    if len(extra) % 2:
        extra += b"\x00"
    data_off = extra_off + len(extra)
    if data_off + h * row_bytes >= (1 << 32):
        raise RuntimeError(tr("proc.tiff_gt_4gb"))
    strip_offsets = [data_off + i * rows_per_strip * row_bytes for i in range(n_strips)]
    if n_strips > 1:
        rel = offsets_off - extra_off
        extra[rel:rel + 4 * n_strips] = struct.pack(f"<{n_strips}I", *strip_offsets)

    def _entry(tag: int, typ: int, count: int, value: int) -> bytes:
        if typ == SHORT and count == 1:
            return struct.pack("<HHIHH", tag, typ, count, value, 0)
        return struct.pack("<HHII", tag, typ, count, value)

    entries = [
        _entry(256, LONG, 1, w),
        _entry(257, LONG, 1, h),
        _entry(258, SHORT, 3, bps_off),
        _entry(259, SHORT, 1, 1),
        _entry(262, SHORT, 1, 2),
        _entry(273, LONG, n_strips, strip_offsets[0] if n_strips == 1 else offsets_off),
        _entry(277, SHORT, 1, 3),
        _entry(278, LONG, 1, rows_per_strip),
        _entry(279, LONG, n_strips, strip_counts[0] if n_strips == 1 else counts_off),
        _entry(282, RATIONAL, 1, xres_off),
        _entry(283, RATIONAL, 1, yres_off),
        _entry(284, SHORT, 1, 1),
        _entry(296, SHORT, 1, 2),
        _entry(339, SHORT, 1, 1),
        _entry(34675, UNDEFINED, len(icc), icc_off),
    ]
    assert len(entries) == n_tags
    with open(path, "wb") as f:
        f.write(b"II" + struct.pack("<HI", 42, ifd_off))
        f.write(struct.pack("<H", n_tags) + b"".join(entries) + struct.pack("<I", 0))
        f.write(bytes(extra))
        f.write(memoryview(data).cast("B"))


def save_image(
    rgb: np.ndarray,
    path: str,
    dpi: int = 4000,
    jpeg_quality: int = 100,
    icc_profile: Optional[bytes] = None,
    bit_depth: Optional[int] = None,
) -> None:
    """Save 8-bit/16-bit RGB or grayscale array to TIFF or JPEG with Unicode path support (optional embedded ICC)."""
    if rgb.ndim == 3 and rgb.shape[2] == 1:
        rgb = rgb[..., 0]
    is_gray = rgb.ndim == 2
    if bit_depth is not None:
        bd = int(bit_depth)
        if bd == 16 and rgb.dtype != np.uint16:
            if rgb.dtype == np.uint8:
                rgb = rgb.astype(np.uint16) * np.uint16(257)
            else:
                rgb = np.clip(rgb, 0, 65535).astype(np.uint16)
        elif bd == 8 and rgb.dtype != np.uint8:
            if rgb.dtype == np.uint16:
                rgb = (rgb >> 8).astype(np.uint8)
            else:
                rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    ext = path.lower().rsplit(".", 1)[-1] if "." in path else "tif"
    if icc_profile:
        if ext in ("tif", "tiff"):
            _write_tiff_with_icc(rgb, path, dpi, icc_profile)
        else:
            rgb8 = (rgb >> 8).astype(np.uint8) if rgb.dtype == np.uint16 else rgb
            if rgb8.ndim == 2:
                rgb8 = np.repeat(rgb8[..., None], 3, axis=2)
            pil_img = Image.fromarray(np.ascontiguousarray(rgb8))
            q = max(1, min(100, int(jpeg_quality)))
            pil_img.save(path, quality=q, subsampling=0, dpi=(dpi, dpi), icc_profile=bytes(icc_profile))
        return
    if ext in ("tif", "tiff"):
        # Encode 16-bit or 8-bit BGR/grayscale via OpenCV imencode so Korean/Unicode paths work reliably
        tiff_params = [
            cv2.IMWRITE_TIFF_COMPRESSION, 1,
            cv2.IMWRITE_TIFF_RESUNIT, 2,
            cv2.IMWRITE_TIFF_XDPI, int(max(1, dpi)),
            cv2.IMWRITE_TIFF_YDPI, int(max(1, dpi)),
        ]
        if is_gray:
            ok, encoded = cv2.imencode(".tiff", np.ascontiguousarray(rgb), tiff_params)
        else:
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            ok, encoded = cv2.imencode(".tiff", bgr, tiff_params)
            del bgr
        if not ok:
            raise RuntimeError(tr("proc.tiff_encode_fail", path=path))
        with open(path, "wb") as f:
            f.write(memoryview(encoded))
    else:
        img8 = (rgb >> 8).astype(np.uint8) if rgb.dtype == np.uint16 else rgb
        if is_gray:
            pil_img = Image.fromarray(np.ascontiguousarray(img8), mode="L")
        else:
            pil_img = Image.fromarray(np.ascontiguousarray(img8), mode="RGB")
        q = max(1, min(100, int(jpeg_quality)))
        pil_img.save(path, quality=q, subsampling=0, dpi=(dpi, dpi))


def save_raw_ir_dump(
    raw_rgb: np.ndarray,
    raw_ir: Optional[np.ndarray],
    params: RenderParams,
    dump_dir: str | Path,
    stem: str,
    scan_meta: Optional[dict] = None,
    ir_mask: Optional[np.ndarray] = None,
    ir_diag: Optional[dict] = None,
) -> list[str]:
    """Save lossless pre-develop RGB/IR TIFFs, optional IR mask PNG, and JSON metadata for offline tuning."""
    out_dir = Path(dump_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_dict = dict(scan_meta or {})
    meta_dict["raw_channels"] = 1 if raw_rgb.ndim == 2 else int(raw_rgb.shape[2])
    dpi = int(meta_dict.get("dpi", 4000) or 4000)
    saved: list[str] = []

    rgb_path = out_dir / f"{stem}_raw_rgb.tif"
    save_image(raw_rgb, str(rgb_path), dpi=dpi)
    saved.append(rgb_path.name)

    if raw_ir is not None and raw_ir.size > 0:
        ir_path = out_dir / f"{stem}_raw_ir.tif"
        ir_arr = np.ascontiguousarray(raw_ir)
        ok, encoded = cv2.imencode(".tiff", ir_arr)
        if not ok:
            raise RuntimeError(tr("proc.ir_tiff_encode_fail", path=ir_path))
        with open(ir_path, "wb") as f:
            f.write(encoded.tobytes())
        saved.append(ir_path.name)

    if ir_mask is not None and ir_mask.size > 0:
        mask_path = out_dir / f"{stem}_ir_mask.png"
        mask_arr = np.ascontiguousarray(ir_mask)
        ok, encoded = cv2.imencode(".png", mask_arr)
        if not ok:
            raise RuntimeError(tr("proc.ir_mask_png_encode_fail", path=mask_path))
        with open(mask_path, "wb") as f:
            f.write(encoded.tobytes())
        saved.append(mask_path.name)

    meta_path = out_dir / f"{stem}_ir_meta.json"
    payload = {
        "stem": stem,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "params": asdict(params),
        "scan_meta": meta_dict,
        "raw_ir_stats": compute_raw_ir_stats(raw_ir),
        "ir_removal_diag": dict(ir_diag or {}),
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    saved.append(meta_path.name)
    return saved
