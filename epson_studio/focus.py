# SPDX-License-Identifier: GPL-3.0-or-later
"""Software sharpness metrics for Epson fixed-focus film holder height calibration."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


@dataclass
class FocusMeasurement:
    """Single focus-calibration crop measurement at a specific holder height."""

    height_mm: float
    laplacian_score: float
    tenengrad_score: float
    dpi: int
    crop_rgb_u8: Optional[np.ndarray] = None
    note: str = ""
    timestamp: str = ""


def _to_norm_gray_roi(img: np.ndarray, roi_frac: float = 0.8) -> Optional[np.ndarray]:
    if img is None or img.size == 0:
        return None
    if img.ndim == 3 and img.shape[2] >= 3:
        arr = img[:, :, :3]
        if arr.dtype == np.uint16:
            f = arr.astype(np.float32) / 65535.0
        elif arr.dtype == np.uint8:
            f = arr.astype(np.float32) / 255.0
        else:
            f = arr.astype(np.float32)
        gray = 0.2126 * f[:, :, 0] + 0.7152 * f[:, :, 1] + 0.0722 * f[:, :, 2]
    else:
        arr = img if img.ndim == 2 else img[:, :, 0]
        if arr.dtype == np.uint16:
            gray = arr.astype(np.float32) / 65535.0
        elif arr.dtype == np.uint8:
            gray = arr.astype(np.float32) / 255.0
        else:
            gray = arr.astype(np.float32)

    h, w = gray.shape[:2]
    if h < 8 or w < 8:
        return None
    frac = max(0.1, min(1.0, float(roi_frac)))
    if frac < 1.0:
        rh = max(8, int(round(h * frac)))
        rw = max(8, int(round(w * frac)))
        y0 = (h - rh) // 2
        x0 = (w - rw) // 2
        gray = gray[y0 : y0 + rh, x0 : x0 + rw]
    return gray


def compute_laplacian_variance(img: np.ndarray, roi_frac: float = 0.8) -> float:
    """Compute scaled Laplacian variance sharpness score on the center ROI."""
    gray = _to_norm_gray_roi(img, roi_frac=roi_frac)
    if gray is None:
        return 0.0
    lap = cv2.Laplacian(gray, cv2.CV_32F, ksize=3)
    return float(lap.var()) * 10000.0


def compute_tenengrad_score(img: np.ndarray, roi_frac: float = 0.8) -> float:
    """Compute Sobel-based Tenengrad gradient energy score on the center ROI."""
    gray = _to_norm_gray_roi(img, roi_frac=roi_frac)
    if gray is None:
        return 0.0
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return float(np.mean(gx * gx + gy * gy)) * 1000.0


def find_best_focus_measurement(measurements: list[FocusMeasurement]) -> Optional[FocusMeasurement]:
    """Return the measurement with the highest Laplacian variance score."""
    if not measurements:
        return None
    return max(measurements, key=lambda m: float(m.laplacian_score))
