# SPDX-License-Identifier: GPL-3.0-or-later
"""Fast per-frame live grading overlays and canvas annotations for Tab 1 flatbed overview."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

import cv2
import numpy as np

from ..frame_geometry import frame_center_mm, frame_corners_mm
from ..models import FrameBox
from ..processing import RenderParams, develop_film_frame
from .noritsu_pad import format_cmyd_compact, has_slider_adjustments


def build_frame_annotation(box: FrameBox, params: Optional[RenderParams]) -> str:
    """Build compact Tab 1 frame tag string (e.g. 'F1 ∠+12.5° ↻90° +1.5° C+2 D-1 SLD')."""
    parts: list[str] = [box.label()]
    box_rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
    if abs(box_rot) >= 0.05:
        parts.append(f"∠{box_rot:+.1f}°")
    if params is None:
        return " ".join(parts)

    rot = int(params.rotation_deg) % 360
    if rot != 0:
        parts.append({90: "↻90°", 180: "180°", 270: "↺270°"}.get(rot, f"{rot}°"))

    fine = float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)
    if abs(fine) >= 0.05:
        parts.append(f"{fine:+.1f}°")

    cmyd = format_cmyd_compact(params, include_zeros=False)
    if cmyd:
        parts.append(cmyd)

    if has_slider_adjustments(params):
        parts.append("SLD")

    return " ".join(parts)


def _apply_patch_grade(patch_u8: np.ndarray, params: RenderParams, film_type: str) -> np.ndarray:
    """Apply fast CMY+D, exposure, WB, contrast, clip, and saturation to a uint8 RGB patch."""
    cmy_c = int(params.cmy_c)
    cmy_m = int(params.cmy_m)
    cmy_y = int(params.cmy_y)
    cmy_d = int(params.cmy_d)
    eff_ev = float(params.exposure_ev) - cmy_d * 0.05
    temp = float(params.temperature)
    tint = float(params.tint)
    con = float(params.contrast)
    sat = float(params.saturation)
    bclip = float(params.black_clip_pct)
    wclip = float(params.white_clip_pct)

    has_clip = abs(bclip - 0.1) > 1e-2 or abs(wclip - 0.1) > 1e-2
    has_exp = abs(eff_ev) > 1e-3
    has_wb = abs(temp) > 1e-2 or abs(tint) > 1e-2 or cmy_c != 0 or cmy_m != 0 or cmy_y != 0
    has_con = abs(con - 1.0) > 1e-3
    has_sat = abs(sat - 1.0) > 1e-3 and str(film_type) != "bw_negative"

    if not (has_clip or has_exp or has_wb or has_con or has_sat):
        return patch_u8

    patch = patch_u8.astype(np.float32) * np.float32(1.0 / 255.0)

    if has_clip:
        lo_p = float(np.clip(bclip, 0.0, 10.0))
        hi_p = float(np.clip(100.0 - wclip, 90.0, 100.0))
        lo_v, hi_v = np.percentile(patch.reshape(-1, 3), [lo_p, hi_p], axis=0).astype(np.float32)
        span = np.maximum(hi_v - lo_v, np.float32(0.05))
        patch = np.clip((patch - lo_v[None, None, :]) / span[None, None, :], np.float32(0.0), np.float32(1.0))

    if has_exp:
        patch = np.clip(patch * np.float32(2.0 ** eff_ev), np.float32(0.0), np.float32(1.0))

    if has_wb:
        wb = np.array([1.0 + temp * 0.004, 1.0 - tint * 0.003, 1.0 - temp * 0.004], dtype=np.float32)
        if cmy_c or cmy_m or cmy_y:
            wb *= np.array(
                [2.0 ** (-cmy_c * 0.03), 2.0 ** (-cmy_m * 0.03), 2.0 ** (-cmy_y * 0.03)],
                dtype=np.float32,
            )
        patch = np.clip(patch * wb[None, None, :], np.float32(0.0), np.float32(1.0))

    if has_con:
        centered = patch - np.float32(0.5)
        patch = np.clip(
            np.float32(0.5)
            + np.sign(centered) * np.power(np.abs(centered) * np.float32(2.0), np.float32(con)) * np.float32(0.5),
            np.float32(0.0),
            np.float32(1.0),
        )

    if has_sat:
        inv_s = 1.0 - sat
        m_sat = np.array(
            [
                [inv_s * 0.2126 + sat, inv_s * 0.7152, inv_s * 0.0722],
                [inv_s * 0.2126, inv_s * 0.7152 + sat, inv_s * 0.0722],
                [inv_s * 0.2126, inv_s * 0.7152, inv_s * 0.0722 + sat],
            ],
            dtype=np.float32,
        )
        patch = np.clip(cv2.transform(patch, m_sat), np.float32(0.0), np.float32(1.0))

    return np.clip(patch * np.float32(255.0) + np.float32(0.5), 0.0, 255.0).astype(np.uint8)


def _mask_non_film_overview_pixels(dev_u8: np.ndarray, raw_crop: np.ndarray) -> np.ndarray:
    """Keep pure black holder plastic and bare glass neutral inside overview frame previews."""
    arr = np.asarray(raw_crop)
    if arr.ndim == 2:
        lum_raw = arr.astype(np.float32)
    else:
        lum_raw = arr[..., :3].astype(np.float32).mean(axis=2)
    max_dn = 65535.0 if arr.dtype == np.uint16 else (255.0 if arr.dtype == np.uint8 else 1.0)
    lum = lum_raw / np.float32(max_dn)
    out = dev_u8.copy()
    out[lum <= 0.030] = (18, 22, 28)
    out[lum >= 0.85] = (42, 48, 58)
    return out


def render_graded_overview(
    base_overview_u8: Optional[np.ndarray],
    raw_overview_rgb: Optional[np.ndarray],
    frames: list[FrameBox],
    params_by_idx: dict[int, RenderParams],
    bed_w_mm: float,
    bed_h_mm: float,
    film_type: str = "color_negative",
    locked_cal: Optional[dict[str, Any]] = None,
) -> tuple[np.ndarray, dict[int, str]]:
    """Render per-frame overview previews unified with develop_film_frame (or fast tint fallback)."""
    annotations: dict[int, str] = {}
    for box in frames:
        annotations[box.index] = build_frame_annotation(box, params_by_idx.get(box.index))

    if base_overview_u8 is None or base_overview_u8.size == 0:
        return np.zeros((0, 0, 3), dtype=np.uint8), annotations

    disp = np.ascontiguousarray(base_overview_u8, dtype=np.uint8).copy()
    if disp.ndim == 2:
        disp = np.repeat(disp[..., None], 3, axis=2)

    h_px, w_px = disp.shape[:2]
    bw = max(1.0, float(bed_w_mm))
    bh = max(1.0, float(bed_h_mm))
    use_raw_develop = raw_overview_rgb is not None and raw_overview_rgb.size > 0
    ft = str(film_type)
    is_neg = ft in ("color_negative", "bw_negative")

    if use_raw_develop:
        assert raw_overview_rgb is not None
        raw_h, raw_w = raw_overview_rgb.shape[:2]
        sx_raw = float(raw_w) / float(max(1, w_px))
        sy_raw = float(raw_h) / float(max(1, h_px))
        for box in frames:
            base_p = params_by_idx.get(box.index)
            if base_p is None:
                base_p = RenderParams(film_type=ft)
            frame_params = replace(
                base_p,
                film_type=ft,
                ir_dust_removal=False,
                rotation_deg=0,
                fine_rotation_deg=0.0,
                flip_horizontal=False,
                sharpness=0.0,
                locked_calibration=locked_cal,
            )
            box_rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
            if abs(box_rot) >= 0.05:
                cx_mm, cy_mm = frame_center_mm(box)
                dst_w = max(2, int(round(float(box.w_mm) / bw * raw_w)))
                dst_h = max(2, int(round(float(box.h_mm) / bh * raw_h)))
                px = cx_mm / bw * raw_w - 0.5
                py = cy_mm / bh * raw_h - 0.5
                mat = cv2.getRotationMatrix2D((px, py), box_rot, 1.0)
                mat[0, 2] += (dst_w - 1) * 0.5 - px
                mat[1, 2] += (dst_h - 1) * 0.5 - py
                src = np.ascontiguousarray(raw_overview_rgb)
                if src.dtype == np.uint16:
                    warped = cv2.warpAffine(
                        src.astype(np.float32),
                        mat,
                        (dst_w, dst_h),
                        flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE,
                    )
                    raw_crop = np.clip(np.rint(warped), 0.0, 65535.0).astype(np.uint16)
                else:
                    raw_crop = cv2.warpAffine(
                        src,
                        mat,
                        (dst_w, dst_h),
                        flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE,
                    )
                dev_u8 = develop_film_frame(raw_crop, frame_params, raw_ir=None, output_16bit=False)
                if is_neg:
                    dev_u8 = _mask_non_film_overview_pixels(dev_u8, raw_crop)

                pts_mm = frame_corners_mm(box)
                pts_px = np.array(
                    [[px_m / bw * w_px, py_m / bh * h_px] for px_m, py_m in pts_mm],
                    dtype=np.float32,
                )
                c0 = max(0, min(w_px - 1, int(np.floor(pts_px[:, 0].min()))))
                c1 = max(c0 + 1, min(w_px, int(np.ceil(pts_px[:, 0].max()))))
                r0 = max(0, min(h_px - 1, int(np.floor(pts_px[:, 1].min()))))
                r1 = max(r0 + 1, min(h_px, int(np.ceil(pts_px[:, 1].max()))))
                if (r1 - r0) < 2 or (c1 - c0) < 2:
                    continue
                mat_local = mat.copy()
                mat_local[0, 0] *= sx_raw
                mat_local[0, 1] *= sy_raw
                mat_local[0, 2] = mat[0, 0] * float(c0) * sx_raw + mat[0, 1] * float(r0) * sy_raw + mat[0, 2]
                mat_local[1, 0] *= sx_raw
                mat_local[1, 1] *= sy_raw
                mat_local[1, 2] = mat[1, 0] * float(c0) * sx_raw + mat[1, 1] * float(r0) * sy_raw + mat[1, 2]
                warped_back = cv2.warpAffine(
                    dev_u8,
                    mat_local,
                    (c1 - c0, r1 - r0),
                    flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                    borderMode=cv2.BORDER_REPLICATE,
                )
                mask = np.zeros((r1 - r0, c1 - c0), dtype=np.uint8)
                local_pts = np.rint(pts_px - np.array([[c0, r0]], dtype=np.float32)).astype(np.int32)
                cv2.fillConvexPoly(mask, local_pts, 1)
                patch = disp[r0:r1, c0:c1]
                patch[mask > 0] = warped_back[mask > 0]
                continue

            rc0 = max(0, min(raw_w - 1, int(round(float(box.x_mm) / bw * raw_w))))
            rc1 = max(rc0 + 1, min(raw_w, int(round((float(box.x_mm) + float(box.w_mm)) / bw * raw_w))))
            rr0 = max(0, min(raw_h - 1, int(round(float(box.y_mm) / bh * raw_h))))
            rr1 = max(rr0 + 1, min(raw_h, int(round((float(box.y_mm) + float(box.h_mm)) / bh * raw_h))))
            c0 = max(0, min(w_px - 1, int(round(float(box.x_mm) / bw * w_px))))
            c1 = max(c0 + 1, min(w_px, int(round((float(box.x_mm) + float(box.w_mm)) / bw * w_px))))
            r0 = max(0, min(h_px - 1, int(round(float(box.y_mm) / bh * h_px))))
            r1 = max(r0 + 1, min(h_px, int(round((float(box.y_mm) + float(box.h_mm)) / bh * h_px))))
            if (rr1 - rr0) < 2 or (rc1 - rc0) < 2 or (r1 - r0) < 2 or (c1 - c0) < 2:
                continue
            raw_crop = raw_overview_rgb[rr0:rr1, rc0:rc1]
            dev_u8 = develop_film_frame(raw_crop, frame_params, raw_ir=None, output_16bit=False)
            if is_neg:
                dev_u8 = _mask_non_film_overview_pixels(dev_u8, raw_crop)
            if dev_u8.shape[:2] != (r1 - r0, c1 - c0):
                dev_u8 = cv2.resize(dev_u8, (c1 - c0, r1 - r0), interpolation=cv2.INTER_AREA)
            disp[r0:r1, c0:c1] = dev_u8
        return disp, annotations

    for box in frames:
        p = params_by_idx.get(box.index)
        if p is None:
            continue
        box_rot = float(getattr(box, "rotation_deg", 0.0) or 0.0)
        if abs(box_rot) >= 0.05:
            pts_mm = frame_corners_mm(box)
            pts_px = np.array(
                [[px / bw * w_px, py / bh * h_px] for px, py in pts_mm],
                dtype=np.float32,
            )
            c0 = max(0, min(w_px - 1, int(np.floor(pts_px[:, 0].min()))))
            c1 = max(c0 + 1, min(w_px, int(np.ceil(pts_px[:, 0].max()))))
            r0 = max(0, min(h_px - 1, int(np.floor(pts_px[:, 1].min()))))
            r1 = max(r0 + 1, min(h_px, int(np.ceil(pts_px[:, 1].max()))))
            if (r1 - r0) < 2 or (c1 - c0) < 2:
                continue
            patch = disp[r0:r1, c0:c1]
            graded_patch = _apply_patch_grade(patch, p, film_type=film_type)
            mask = np.zeros((r1 - r0, c1 - c0), dtype=np.uint8)
            local_pts = np.rint(pts_px - np.array([[c0, r0]], dtype=np.float32)).astype(np.int32)
            cv2.fillConvexPoly(mask, local_pts, 1)
            patch[mask > 0] = graded_patch[mask > 0]
            continue
        c0 = max(0, min(w_px - 1, int(round(float(box.x_mm) / bw * w_px))))
        c1 = max(c0 + 1, min(w_px, int(round((float(box.x_mm) + float(box.w_mm)) / bw * w_px))))
        r0 = max(0, min(h_px - 1, int(round(float(box.y_mm) / bh * h_px))))
        r1 = max(r0 + 1, min(h_px, int(round((float(box.y_mm) + float(box.h_mm)) / bh * h_px))))
        if (r1 - r0) < 2 or (c1 - c0) < 2:
            continue
        disp[r0:r1, c0:c1] = _apply_patch_grade(disp[r0:r1, c0:c1], p, film_type=film_type)

    return disp, annotations
