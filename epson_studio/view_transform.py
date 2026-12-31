# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure D4 (8-way rotate/flip) view-coordinate transforms and visual-order frame renumbering."""
from __future__ import annotations

from typing import Sequence

from .i18n import tr
from .models import FrameBox

VALID_VIEW_ROTATIONS: tuple[int, ...] = (0, 90, 180, 270)


def normalize_view_rotation_deg(rot_deg: int) -> int:
    """Quantize any integer angle to a canonical D4 clockwise rotation in {0, 90, 180, 270}."""
    return int(round(float(rot_deg) / 90.0) * 90) % 360


def apply_view_action(rot_deg: int, flip_h: bool, action: str) -> tuple[int, bool]:
    """Compose a screen-space orientation action onto canonical (rot_deg CW, flip_h)."""
    r = normalize_view_rotation_deg(rot_deg)
    f = bool(flip_h)
    act = str(action or "").strip().lower()
    if act == "rot_cw":
        return ((r - 90) % 360, True) if f else ((r + 90) % 360, False)
    if act == "rot_ccw":
        return ((r + 90) % 360, True) if f else ((r - 90) % 360, False)
    if act == "flip_h":
        return (r, not f)
    if act == "flip_v":
        # Exact D4 identity: FlipV = FlipH o Rot180
        return ((r + 180) % 360, not f)
    raise ValueError(f"Unknown view orientation action: {action!r}")


def display_dims_mm(bed_w_mm: float, bed_h_mm: float, rot_deg: int) -> tuple[float, float]:
    """Return display (width_mm, height_mm) after rotating the physical flatbed by rot_deg."""
    r = normalize_view_rotation_deg(rot_deg)
    return (float(bed_h_mm), float(bed_w_mm)) if r in (90, 270) else (float(bed_w_mm), float(bed_h_mm))


def bed_point_to_disp_mm(
    x_mm: float,
    y_mm: float,
    bed_w_mm: float,
    bed_h_mm: float,
    rot_deg: int,
    flip_h: bool = False,
) -> tuple[float, float]:
    """Transform a physical flatbed point (x_mm, y_mm) to display coordinates (u_mm, v_mm)."""
    r = normalize_view_rotation_deg(rot_deg)
    bw, bh = float(bed_w_mm), float(bed_h_mm)
    dw, _ = display_dims_mm(bw, bh, r)
    if r == 0:
        u, v = float(x_mm), float(y_mm)
    elif r == 90:
        u, v = bh - float(y_mm), float(x_mm)
    elif r == 180:
        u, v = bw - float(x_mm), bh - float(y_mm)
    else:
        u, v = float(y_mm), bw - float(x_mm)
    if flip_h:
        u = dw - u
    return (u, v)


def disp_point_to_bed_mm(
    u_mm: float,
    v_mm: float,
    bed_w_mm: float,
    bed_h_mm: float,
    rot_deg: int,
    flip_h: bool = False,
) -> tuple[float, float]:
    """Inverse-transform display coordinates (u_mm, v_mm) back to physical flatbed (x_mm, y_mm)."""
    r = normalize_view_rotation_deg(rot_deg)
    bw, bh = float(bed_w_mm), float(bed_h_mm)
    dw, _ = display_dims_mm(bw, bh, r)
    u = (dw - float(u_mm)) if flip_h else float(u_mm)
    v = float(v_mm)
    if r == 0:
        return (u, v)
    if r == 90:
        return (v, bh - u)
    if r == 180:
        return (bw - u, bh - v)
    return (bw - v, u)


def bed_box_to_disp_mm(
    x_mm: float,
    y_mm: float,
    w_mm: float,
    h_mm: float,
    bed_w_mm: float,
    bed_h_mm: float,
    rot_deg: int,
    flip_h: bool = False,
) -> tuple[float, float, float, float]:
    """Transform a physical flatbed rectangle (x, y, w, h) to display (u0, v0, du, dv)."""
    r = normalize_view_rotation_deg(rot_deg)
    bw, bh = float(bed_w_mm), float(bed_h_mm)
    x, y, w, h = float(x_mm), float(y_mm), float(w_mm), float(h_mm)
    dw, _ = display_dims_mm(bw, bh, r)
    if r == 0:
        u0, v0, du, dv = x, y, w, h
    elif r == 90:
        u0, v0, du, dv = bh - (y + h), x, h, w
    elif r == 180:
        u0, v0, du, dv = bw - (x + w), bh - (y + h), w, h
    else:
        u0, v0, du, dv = y, bw - (x + w), h, w
    if flip_h:
        u0 = dw - (u0 + du)
    return (u0, v0, du, dv)


def disp_delta_to_bed_delta_mm(
    du_screen_mm: float,
    dv_screen_mm: float,
    rot_deg: int,
    flip_h: bool = False,
) -> tuple[float, float]:
    """Convert a screen-space drag delta (du, dv) in mm into physical flatbed delta (dx, dy)."""
    du = -float(du_screen_mm) if flip_h else float(du_screen_mm)
    dv = float(dv_screen_mm)
    r = normalize_view_rotation_deg(rot_deg)
    if r == 0:
        return (du, dv)
    if r == 90:
        return (dv, -du)
    if r == 180:
        return (-du, -dv)
    return (-dv, du)


def format_view_orientation_summary(rot_deg: int, flip_h: bool) -> str:
    """Format a compact localized orientation summary for tooltips and status labels."""
    r = normalize_view_rotation_deg(rot_deg)
    if r == 270:
        base = tr("view.landscape_270")
    elif r == 0:
        base = tr("view.portrait_0")
    else:
        base = f"{r}°"
    return tr("view.flip_h_suffix", base=base) if flip_h else base


def renumber_frames_by_view(
    frames: Sequence[FrameBox],
    bed_w_mm: float,
    bed_h_mm: float,
    rot_deg: int,
    flip_h: bool = False,
) -> tuple[list[FrameBox], dict[int, int]]:
    """Renumber frames 1..N left-to-right, top-to-bottom in the current D4 view orientation.

    Physical coordinates, enabled flags, and free rotations are preserved unchanged.
    """
    if not frames:
        return [], {}

    items: list[tuple[float, float, float, FrameBox]] = []
    for box in frames:
        u0, v0, du, dv = bed_box_to_disp_mm(
            box.x_mm,
            box.y_mm,
            box.w_mm,
            box.h_mm,
            bed_w_mm,
            bed_h_mm,
            rot_deg,
            flip_h,
        )
        items.append((u0 + du * 0.5, v0 + dv * 0.5, dv, box))

    items.sort(key=lambda t: (t[1], t[0]))
    rows: list[list[tuple[float, float, float, FrameBox]]] = []
    row_ref_v: list[float] = []
    row_ref_dv: list[float] = []
    for item in items:
        _uc, vc, dv, _box = item
        if rows and abs(vc - row_ref_v[-1]) <= max(4.0, 0.45 * min(dv, row_ref_dv[-1])):
            rows[-1].append(item)
            n = len(rows[-1])
            row_ref_v[-1] = sum(x[1] for x in rows[-1]) / float(n)
            row_ref_dv[-1] = min(row_ref_dv[-1], dv)
        else:
            rows.append([item])
            row_ref_v.append(vc)
            row_ref_dv.append(dv)

    renumbered: list[FrameBox] = []
    old_to_new: dict[int, int] = {}
    new_idx = 1
    for row in rows:
        row.sort(key=lambda t: (t[0], t[1]))
        for _uc, _vc, _dv, box in row:
            old_to_new[int(box.index)] = new_idx
            renumbered.append(
                FrameBox(
                    index=new_idx,
                    x_mm=float(box.x_mm),
                    y_mm=float(box.y_mm),
                    w_mm=float(box.w_mm),
                    h_mm=float(box.h_mm),
                    enabled=bool(box.enabled),
                    rotation_deg=float(getattr(box, "rotation_deg", 0.0) or 0.0),
                )
            )
            new_idx += 1
    return renumbered, old_to_new
