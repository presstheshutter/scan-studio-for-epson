# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure custom grid batch-generation math aligned to the active D4 view orientation."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .frame_geometry import MIN_FRAME_SIZE_MM, validate_scan_window_mm
from .i18n import tr
from .models import FrameBox
from .view_transform import disp_point_to_bed_mm, display_dims_mm


@dataclass(frozen=True)
class FilmGridPreset:
    """Default frame dimensions, gaps, and counts for a film format preset."""

    key: str
    label: str
    frame_w_mm: float
    frame_h_mm: float
    gap_x_mm: float
    gap_y_mm: float
    default_cols: int
    default_rows: int


FILM_GRID_PRESETS: tuple[FilmGridPreset, ...] = (
    FilmGridPreset("35mm", "35mm (36×24 mm)", 36.0, 24.0, 2.5, 6.0, 6, 2),
    FilmGridPreset("120_645", "120 6×4.5 (56×41.5 mm)", 56.0, 41.5, 4.0, 4.0, 3, 2),
    FilmGridPreset("120_6x6", "120 6×6 (56×56 mm)", 56.0, 56.0, 6.0, 6.0, 3, 2),
    FilmGridPreset("120_6x7", "120 6×7 (56×70 mm)", 56.0, 70.0, 6.0, 6.0, 3, 2),
    FilmGridPreset("120_6x9", "120 6×9 (56×83 mm)", 56.0, 83.0, 6.0, 6.0, 2, 1),
    FilmGridPreset("120_6x10", "120 6×10 (56×98 mm)", 56.0, 98.0, 6.0, 6.0, 2, 1),
    FilmGridPreset("4x5", "4×5 (100×118 mm)", 100.0, 118.0, 6.0, 6.0, 2, 1),
    FilmGridPreset("custom", "사용자 지정", 36.0, 24.0, 3.0, 3.0, 2, 2),
)


def get_film_grid_preset(key: str) -> FilmGridPreset:
    """Return matching FilmGridPreset by key, falling back to 35mm."""
    norm = str(key or "").strip().lower()
    for p in FILM_GRID_PRESETS:
        if p.key == norm:
            return p
    return FILM_GRID_PRESETS[0]


def get_film_grid_preset_label(preset: FilmGridPreset) -> str:
    """Return localized display label for a FilmGridPreset."""
    if preset.key == "custom":
        return tr("custom_grid.preset.custom")
    return preset.label


@dataclass(frozen=True)
class CustomGridPlan:
    """Computed grid layout metadata and validated physical FrameBox list."""

    boxes: list[FrameBox]
    requested_cols: int
    requested_rows: int
    generated_cols: int
    generated_rows: int
    requested_w_mm: float
    requested_h_mm: float
    avail_w_mm: float
    avail_h_mm: float
    effective_frame_w_mm: float
    effective_frame_h_mm: float
    effective_gap_x_mm: float
    effective_gap_y_mm: float
    overflow_x: bool
    overflow_y: bool
    overflowed: bool
    overflow_mode: str
    dropped_count: int


def _fit_axis_auto(n: int, frame_sz: float, gap: float, avail: float) -> tuple[int, float, float]:
    if n * frame_sz + max(0, n - 1) * gap <= avail + 1e-6:
        return n, frame_sz, gap
    if n * frame_sz <= avail + 1e-6:
        eff_gap = (avail - n * frame_sz) / float(max(1, n - 1)) if n > 1 else 0.0
        return n, frame_sz, max(0.0, eff_gap)
    if n * MIN_FRAME_SIZE_MM <= avail + 1e-6:
        return n, avail / float(n), 0.0
    eff_n = max(1, int(math.floor(avail / MIN_FRAME_SIZE_MM)))
    return eff_n, avail / float(eff_n), 0.0


def build_custom_grid_boxes(
    *,
    cols: int,
    rows: int,
    frame_w_mm: float,
    frame_h_mm: float,
    gap_x_mm: float = 3.0,
    gap_y_mm: float = 3.0,
    bed_w_mm: float = 149.86,
    bed_h_mm: float = 246.38,
    view_rotation_deg: int = 270,
    flip_horizontal: bool = False,
    option_unit: str = "tpu",
    overflow_mode: str = "auto_fit",
    order_by_view: bool = True,
    edge_margin_mm: float = 0.5,
) -> CustomGridPlan:
    """Compute centered, non-overlapping FrameBoxes in the active D4 view orientation."""
    req_cols = max(1, min(12, int(cols)))
    req_rows = max(1, min(12, int(rows)))
    fw = max(MIN_FRAME_SIZE_MM, float(frame_w_mm))
    fh = max(MIN_FRAME_SIZE_MM, float(frame_h_mm))
    gx = max(0.0, float(gap_x_mm))
    gy = max(0.0, float(gap_y_mm))
    bw = max(MIN_FRAME_SIZE_MM, float(bed_w_mm))
    bh = max(MIN_FRAME_SIZE_MM, float(bed_h_mm))
    margin = max(0.0, min(5.0, float(edge_margin_mm)))
    mode = "clip_outside" if str(overflow_mode).strip().lower() == "clip_outside" else "auto_fit"

    disp_w, disp_h = display_dims_mm(bw, bh, view_rotation_deg)
    avail_w = max(MIN_FRAME_SIZE_MM, disp_w - 2.0 * margin)
    avail_h = max(MIN_FRAME_SIZE_MM, disp_h - 2.0 * margin)

    req_w = req_cols * fw + max(0, req_cols - 1) * gx
    req_h = req_rows * fh + max(0, req_rows - 1) * gy
    overflow_x = req_w > avail_w + 1e-6
    overflow_y = req_h > avail_h + 1e-6
    overflowed = overflow_x or overflow_y

    if mode == "auto_fit":
        eff_cols, eff_fw, eff_gx = _fit_axis_auto(req_cols, fw, gx, avail_w)
        eff_rows, eff_fh, eff_gy = _fit_axis_auto(req_rows, fh, gy, avail_h)
    else:
        eff_fw, eff_fh, eff_gx, eff_gy = fw, fh, gx, gy
        eff_cols = min(req_cols, max(0, int(math.floor((avail_w + gx + 1e-6) / max(1e-6, fw + gx)))))
        eff_rows = min(req_rows, max(0, int(math.floor((avail_h + gy + 1e-6) / max(1e-6, fh + gy)))))

    dropped_count = max(0, req_cols * req_rows - eff_cols * eff_rows)
    boxes: list[FrameBox] = []

    if eff_cols > 0 and eff_rows > 0:
        total_w = eff_cols * eff_fw + max(0, eff_cols - 1) * eff_gx
        total_h = eff_rows * eff_fh + max(0, eff_rows - 1) * eff_gy
        u_start = (disp_w - total_w) * 0.5
        v_start = (disp_h - total_h) * 0.5

        idx = 1
        for r in range(eff_rows):
            for c in range(eff_cols):
                u0 = u_start + c * (eff_fw + eff_gx)
                v0 = v_start + r * (eff_fh + eff_gy)
                u1 = u0 + eff_fw
                v1 = v0 + eff_fh

                p0 = disp_point_to_bed_mm(u0, v0, bw, bh, view_rotation_deg, flip_horizontal)
                p1 = disp_point_to_bed_mm(u1, v1, bw, bh, view_rotation_deg, flip_horizontal)
                x0 = round(max(0.0, min(p0[0], p1[0])), 2)
                y0 = round(max(0.0, min(p0[1], p1[1])), 2)
                x1 = round(min(bw, max(p0[0], p1[0])), 2)
                y1 = round(min(bh, max(p0[1], p1[1])), 2)
                w0 = round(x1 - x0, 2)
                h0 = round(y1 - y0, 2)

                if w0 < MIN_FRAME_SIZE_MM:
                    w0 = round(min(bw, MIN_FRAME_SIZE_MM), 2)
                    x0 = round(max(0.0, min(bw - w0, x0)), 2)
                if h0 < MIN_FRAME_SIZE_MM:
                    h0 = round(min(bh, MIN_FRAME_SIZE_MM), 2)
                    y0 = round(max(0.0, min(bh - h0, y0)), 2)

                vx, vy, vw, vh = validate_scan_window_mm(
                    x0, y0, w0, h0, bw, bh, option_unit=option_unit
                )
                boxes.append(FrameBox(idx, round(vx, 2), round(vy, 2), round(vw, 2), round(vh, 2), True, 0.0))
                idx += 1

        if not order_by_view and boxes:
            boxes.sort(key=lambda b: (round(b.x_mm, 1), round(b.y_mm, 1)))
            boxes = [
                FrameBox(i, b.x_mm, b.y_mm, b.w_mm, b.h_mm, b.enabled, b.rotation_deg)
                for i, b in enumerate(boxes, start=1)
            ]

    return CustomGridPlan(
        boxes=boxes,
        requested_cols=req_cols,
        requested_rows=req_rows,
        generated_cols=eff_cols,
        generated_rows=eff_rows,
        requested_w_mm=round(req_w, 2),
        requested_h_mm=round(req_h, 2),
        avail_w_mm=round(avail_w, 2),
        avail_h_mm=round(avail_h, 2),
        effective_frame_w_mm=round(eff_fw, 2),
        effective_frame_h_mm=round(eff_fh, 2),
        effective_gap_x_mm=round(eff_gx, 2),
        effective_gap_y_mm=round(eff_gy, 2),
        overflow_x=overflow_x,
        overflow_y=overflow_y,
        overflowed=overflowed,
        overflow_mode=mode,
        dropped_count=dropped_count,
    )
