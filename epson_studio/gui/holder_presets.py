# SPDX-License-Identifier: GPL-3.0-or-later
"""2D film-holder frame layout presets & QSettings serialization for Epson Perfection V-Series flatbeds."""
from __future__ import annotations

import json
import math
from typing import Any, Optional

from ..frame_geometry import MIN_FRAME_SIZE_MM
from ..models import FrameBox


def build_epson_holder_preset(preset_key: str, bed_w_mm: float = 149.0, bed_h_mm: float = 246.0) -> list[FrameBox]:
    """Generate 2D FrameBox layouts for Epson Perfection V700/V850 film holders & TPU2 8×10 glass."""
    key = str(preset_key).strip().lower()
    bw, bh = max(40.0, float(bed_w_mm)), max(40.0, float(bed_h_mm))
    wide = bw >= 180.0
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

    if wide:
        if key == "v700_35mm_12":
            _add_grid(cols=4, rows=6, fw=24.0, fh=36.0, x0=18.0, y0=10.0, dx=46.0, dy=38.5)
        elif key in ("v700_120_6x45", "v700_120_645"):
            _add_grid(cols=2, rows=4, fw=56.0, fh=41.5, x0=40.0, y0=35.0, dx=72.0, dy=45.0)
        elif key == "v700_120_6x6":
            _add_grid(cols=2, rows=3, fw=56.0, fh=56.0, x0=40.0, y0=35.0, dx=72.0, dy=62.0)
        elif key == "v700_120_6x7":
            _add_grid(cols=2, rows=3, fw=56.0, fh=70.0, x0=40.0, y0=12.0, dx=72.0, dy=78.0)
        elif key == "v700_120_6x9":
            _add_grid(cols=2, rows=2, fw=56.0, fh=83.0, x0=40.0, y0=38.0, dx=72.0, dy=87.0)
        elif key == "v700_120_6x10":
            _add_grid(cols=2, rows=2, fw=56.0, fh=98.0, x0=40.0, y0=23.0, dx=72.0, dy=102.0)
        elif key == "v700_4x5_2":
            _add_grid(cols=1, rows=2, fw=100.0, fh=118.0, x0=51.0, y0=7.0, dx=110.0, dy=120.0)
        elif key == "v700_slide_12":
            _add_grid(cols=3, rows=4, fw=36.0, fh=24.0, x0=41.0, y0=20.0, dx=42.0, dy=54.0)
        else:
            _add_grid(cols=4, rows=6, fw=24.0, fh=36.0, x0=18.0, y0=10.0, dx=46.0, dy=38.5)
        return boxes

    if key == "v700_35mm_12":
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    elif key in ("v700_120_6x45", "v700_120_645"):
        _add_grid(cols=1, rows=4, fw=56.0, fh=41.5, x0=46.0, y0=35.0, dx=66.0, dy=45.0)
    elif key == "v700_120_6x6":
        _add_grid(cols=1, rows=3, fw=56.0, fh=56.0, x0=46.0, y0=42.0, dx=66.0, dy=62.0)
    elif key == "v700_120_6x7":
        _add_grid(cols=1, rows=3, fw=56.0, fh=70.0, x0=46.0, y0=12.0, dx=66.0, dy=78.0)
    elif key == "v700_120_6x9":
        _add_grid(cols=1, rows=2, fw=56.0, fh=83.0, x0=46.0, y0=38.0, dx=66.0, dy=87.0)
    elif key == "v700_120_6x10":
        _add_grid(cols=1, rows=2, fw=56.0, fh=98.0, x0=46.0, y0=23.0, dx=66.0, dy=102.0)
    elif key == "v700_4x5_2":
        _add_grid(cols=1, rows=2, fw=100.0, fh=118.0, x0=24.0, y0=5.0, dx=110.0, dy=120.0)
    elif key == "v700_slide_12":
        _add_grid(cols=3, rows=4, fw=36.0, fh=24.0, x0=14.0, y0=20.0, dx=42.0, dy=54.0)
    else:
        _add_grid(cols=2, rows=6, fw=24.0, fh=36.0, x0=24.0, y0=10.0, dx=60.0, dy=38.5)
    return boxes


def serialize_frame_boxes(frames: list[FrameBox]) -> str:
    """Serialize FrameBox list to compact JSON string for QSettings persistence."""
    payload = [
        {
            "index": int(f.index),
            "x_mm": round(float(f.x_mm), 3),
            "y_mm": round(float(f.y_mm), 3),
            "w_mm": round(float(f.w_mm), 3),
            "h_mm": round(float(f.h_mm), 3),
            "enabled": bool(f.enabled),
            "rotation_deg": round(float(getattr(f, "rotation_deg", 0.0) or 0.0), 2),
        }
        for f in frames
    ]
    return json.dumps(payload, separators=(",", ":"))


def deserialize_frame_boxes(raw: object, bed_w_mm: float, bed_h_mm: float) -> list[FrameBox]:
    """Parse and clamp a JSON-encoded list of FrameBox items inside the given bed bounds."""
    if not raw or not isinstance(raw, str):
        return []
    try:
        items = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(items, list):
        return []

    bw = max(20.0, float(bed_w_mm))
    bh = max(20.0, float(bed_h_mm))
    out: list[FrameBox] = []
    seen_indices: set[int] = set()
    for pos, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index", pos))
            x = float(item["x_mm"])
            y = float(item["y_mm"])
            w = float(item["w_mm"])
            h = float(item["h_mm"])
            rot = float(item.get("rotation_deg", 0.0) or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h, rot)):
            continue
        if w < MIN_FRAME_SIZE_MM or h < MIN_FRAME_SIZE_MM or idx <= 0:
            continue
        if idx in seen_indices:
            idx = max(seen_indices) + 1
        seen_indices.add(idx)
        x = max(0.0, min(bw - MIN_FRAME_SIZE_MM, x))
        y = max(0.0, min(bh - MIN_FRAME_SIZE_MM, y))
        w = max(MIN_FRAME_SIZE_MM, min(bw - x, w))
        h = max(MIN_FRAME_SIZE_MM, min(bh - y, h))
        enabled = bool(item.get("enabled", True))
        out.append(FrameBox(idx, round(x, 2), round(y, 2), round(w, 2), round(h, 2), enabled, round(rot, 2)))
    return out


def boxes_fit_in_bed(frames: list[FrameBox], bed_w_mm: float, bed_h_mm: float, tol_mm: float = 0.5) -> bool:
    """Return True if all FrameBox rectangles lie within [0, bed_w_mm] × [0, bed_h_mm]."""
    bw = float(bed_w_mm) + float(tol_mm)
    bh = float(bed_h_mm) + float(tol_mm)
    tol = float(tol_mm)
    for f in frames:
        if f.x_mm < -tol or f.y_mm < -tol or f.x_mm + f.w_mm > bw or f.y_mm + f.h_mm > bh:
            return False
    return True


def read_settings_bool(settings: Optional[Any], key: str, default: bool = False) -> bool:
    """Safely read a boolean from QSettings (handles bool, int, and INI string values)."""
    if settings is None:
        return bool(default)
    val = settings.value(key, default)
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
    return bool(default)


def build_next_frame_box(
    frames: list[FrameBox],
    selected_idx: int,
    bed_w_mm: float = 149.0,
    bed_h_mm: float = 246.0,
) -> FrameBox:
    """Create a new in-bounds FrameBox placed cleanly next to the selected or last frame."""
    bw, bh = max(20.0, float(bed_w_mm)), max(20.0, float(bed_h_mm))
    next_idx = max((f.index for f in frames), default=0) + 1
    if 0 <= selected_idx < len(frames):
        ref = frames[selected_idx]
    elif frames:
        ref = frames[-1]
    else:
        ref = FrameBox(0, 24.0, 10.0, 24.0, 36.0, True, 0.0)

    fw = max(MIN_FRAME_SIZE_MM, min(bw, float(ref.w_mm)))
    fh = max(MIN_FRAME_SIZE_MM, min(bh, float(ref.h_mm)))
    max_x = max(0.0, bw - fw)
    max_y = max(0.0, bh - fh)

    candidates = [
        (float(ref.x_mm), float(ref.y_mm) + fh + 2.5),
        (float(ref.x_mm) + fw + 4.0, float(ref.y_mm)),
        (float(ref.x_mm) + 6.0, float(ref.y_mm) + 6.0),
        ((bw - fw) * 0.5, (bh - fh) * 0.5),
    ]

    def _in_bounds(x: float, y: float) -> bool:
        return -1e-4 <= x <= max_x + 1e-4 and -1e-4 <= y <= max_y + 1e-4

    def _collides(x: float, y: float) -> bool:
        return any(abs(x - float(f.x_mm)) < 2.0 and abs(y - float(f.y_mm)) < 2.0 for f in frames)

    chosen: tuple[float, float] | None = None
    for cx, cy in candidates:
        if _in_bounds(cx, cy) and not _collides(cx, cy):
            chosen = (max(0.0, min(max_x, cx)), max(0.0, min(max_y, cy)))
            break

    if chosen is None:
        nx = max(0.0, min(max_x, float(ref.x_mm) + 6.0))
        ny = max(0.0, min(max_y, float(ref.y_mm) + 6.0))
        if _collides(nx, ny):
            nx = max(0.0, min(max_x, (bw - fw) * 0.5))
            ny = max(0.0, min(max_y, (bh - fh) * 0.5))
        chosen = (nx, ny)

    return FrameBox(next_idx, round(chosen[0], 2), round(chosen[1], 2), round(fw, 2), round(fh, 2), True, 0.0)
