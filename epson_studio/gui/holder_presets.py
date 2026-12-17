# SPDX-License-Identifier: GPL-3.0-or-later
"""2D film-holder frame layout presets for Epson Perfection V-Series flatbeds."""
from __future__ import annotations

from ..models import FrameBox


def build_epson_holder_preset(preset_key: str, bed_w_mm: float = 149.0, bed_h_mm: float = 246.0) -> list[FrameBox]:
    """Generate 2D FrameBox layouts for Epson Perfection V700/V850 film holders."""
    key = str(preset_key).strip().lower()
    bw, bh = max(40.0, float(bed_w_mm)), max(40.0, float(bed_h_mm))
    boxes: list[FrameBox] = []

    def _add_grid(cols: int, rows: int, fw: float, fh: float, x0: float, y0: float, dx: float, dy: float) -> None:
        idx = 1
        for c in range(cols):
            for r in range(rows):
                bx, by = x0 + c * dx, y0 + r * dy
                w_fit, h_fit = min(fw, bw - bx), min(fh, bh - by)
                if w_fit >= 8.0 and h_fit >= 8.0:
                    boxes.append(FrameBox(idx, round(bx, 2), round(by, 2), round(w_fit, 2), round(h_fit, 2), True))
                    idx += 1

    if key == "v700_35mm_12":
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    elif key == "v700_120_6x6":
        _add_grid(cols=1, rows=3, fw=56.0, fh=56.0, x0=46.0, y0=42.0, dx=66.0, dy=62.0)
    elif key == "v700_120_6x7":
        _add_grid(cols=1, rows=3, fw=56.0, fh=70.0, x0=46.0, y0=12.0, dx=66.0, dy=78.0)
    elif key == "v700_4x5_2":
        _add_grid(cols=1, rows=2, fw=100.0, fh=118.0, x0=24.0, y0=5.0, dx=110.0, dy=120.0)
    elif key == "v700_slide_12":
        _add_grid(cols=3, rows=4, fw=36.0, fh=24.0, x0=14.0, y0=20.0, dx=42.0, dy=54.0)
    else:
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    return boxes
