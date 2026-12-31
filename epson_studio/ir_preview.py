# SPDX-License-Identifier: GPL-3.0-or-later
"""Downscaled preview proxy, IR dust mask overlay, and cached IR analysis helpers."""
from __future__ import annotations

from typing import Any, Optional

import cv2
import numpy as np

from .i18n import tr
from .processing import RenderParams, _is_positive_film, remove_dust_ir_density


def build_preview_proxy(
    rgb: np.ndarray,
    ir: Optional[np.ndarray],
    dpi: int,
    max_dim: int = 2400,
) -> tuple[np.ndarray, Optional[np.ndarray], int]:
    """Return a downscaled (rgb, ir, effective_dpi) tuple when max(h, w) > max_dim."""
    h, w = rgb.shape[:2]
    max_side = max(h, w)
    if max_side <= max_dim or max_dim <= 0:
        return rgb, ir, max(1, int(dpi))

    scale = float(max_dim) / float(max_side)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    p_rgb = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_AREA)
    p_ir: Optional[np.ndarray] = None
    if ir is not None and ir.size > 0:
        p_ir = cv2.resize(ir, (new_w, new_h), interpolation=cv2.INTER_AREA)
    p_dpi = max(1, int(round(float(dpi) * scale)))
    return p_rgb, p_ir, p_dpi


def ir_to_u8(ir: np.ndarray) -> np.ndarray:
    """Convert 16-bit or 8-bit IR channel to uint8 for display."""
    if ir.dtype == np.uint16:
        return (ir >> 8).astype(np.uint8)
    if ir.dtype == np.uint8:
        return ir
    return np.clip(ir, 0, 255).astype(np.uint8)


def render_ir_mask_overlay(
    ir_u8: np.ndarray,
    mask: Optional[np.ndarray],
) -> np.ndarray:
    """Render grayscale IR image with red [255, 64, 64] overlay on detected dust/scratch pixels."""
    vis = np.stack([ir_u8, ir_u8, ir_u8], axis=-1)
    if mask is not None and mask.shape[:2] == ir_u8.shape[:2]:
        vis[mask > 0] = [255, 64, 64]
    return vis


def format_ir_mask_label(
    mask: Optional[np.ndarray],
    diag: Optional[dict[str, Any]],
) -> str:
    """Format user-facing IR mask status string matching Coolscan conventions."""
    info = diag or {}
    skip = str(info.get("skipped_reason", "") or "")
    if skip == "bw_negative":
        return tr("ir.mask_bw")
    if skip == "dark_leader":
        ir_base = info.get("ir_base_dn")
        if ir_base is not None:
            return tr("ir.mask_dark_leader_dn", ir_base=float(ir_base))
        return tr("ir.mask_dark_leader")
    if skip == "defect_ratio_gt_0.22":
        return tr("ir.mask_skip_gt22")
    if skip == "defect_ratio_zero" or mask is None:
        return tr("ir.mask_zero")
    count = int(np.count_nonzero(mask))
    return tr("ir.mask_count", count=count)


def compute_proxy_ir_entry(
    p_rgb: np.ndarray,
    p_ir: np.ndarray,
    p_dpi: int,
    params: RenderParams,
) -> dict[str, Any]:
    """Run density-space IR dust detection on a preview proxy and return cacheable entry."""
    diag: dict[str, Any] = {}
    need_rgb = _is_positive_film(params.film_type)
    cleaned_rgb, defect_mask, ir_state = remove_dust_ir_density(
        p_rgb,
        p_ir,
        dpi=p_dpi,
        sensitivity=params.ir_sensitivity,
        film_type=params.film_type,
        diag=diag,
        reconstruct_rgb=need_rgb,
        keep_ir_aligned=True,
    )
    return {
        "cleaned_rgb": cleaned_rgb,
        "defect_mask": defect_mask,
        "ir_state": ir_state,
        "ir_aligned_u8": ir_state.get("ir_aligned_u8"),
        "diag": diag,
    }
