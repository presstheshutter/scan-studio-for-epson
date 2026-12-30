# SPDX-License-Identifier: GPL-3.0-or-later
"""Defensive QSettings persistence helpers for Scan Studio for Epson session state."""
from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from ..view_transform import VALID_VIEW_ROTATIONS, normalize_view_rotation_deg
from .holder_presets import read_settings_bool

VALID_OPTION_UNITS: tuple[str, ...] = ("tpu", "tpu2", "flatbed")
VALID_FILM_TYPES: tuple[str, ...] = ("color_negative", "bw_negative", "positive")
VALID_SCAN_DPIS: tuple[int, ...] = (300, 600, 1200, 2400, 3200, 4800, 6400)
VALID_OVERVIEW_DPIS: tuple[int, ...] = (150, 300, 600)
VALID_WORKFLOW_MODES: tuple[str, ...] = ("immediate", "develop_first")


def read_settings_int(
    settings: Optional[Any],
    key: str,
    default: int,
    *,
    min_val: Optional[int] = None,
    max_val: Optional[int] = None,
) -> int:
    """Safely read an integer from QSettings, falling back to default on corrupt data."""
    if settings is None:
        return int(default)
    raw = settings.value(key, default)
    if isinstance(raw, bool):
        return int(default)
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError, OverflowError):
        return int(default)
    if min_val is not None:
        val = max(int(min_val), val)
    if max_val is not None:
        val = min(int(max_val), val)
    return val


def read_settings_float(
    settings: Optional[Any],
    key: str,
    default: float,
    *,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
) -> float:
    """Safely read a finite float from QSettings, clamping to [min_val, max_val]."""
    if settings is None:
        return float(default)
    raw = settings.value(key, default)
    if isinstance(raw, bool):
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(val):
        return float(default)
    if min_val is not None:
        val = max(float(min_val), val)
    if max_val is not None:
        val = min(float(max_val), val)
    return val


def read_settings_choice(
    settings: Optional[Any],
    key: str,
    allowed: Sequence[str],
    default: str,
) -> str:
    """Safely read a normalized string enum from QSettings."""
    if settings is None:
        return str(default)
    raw = settings.value(key, default)
    val = str(raw if raw is not None else default).strip().lower()
    allowed_norm = {str(a).strip().lower() for a in allowed}
    return val if val in allowed_norm else str(default)


def load_source_view_rotation(
    settings: Optional[Any],
    option_unit: str,
    legacy_landscape: bool = True,
) -> int:
    """Load per-source D4 view rotation (0/90/180/270), migrating legacy flatbed/landscape."""
    fallback = 270 if legacy_landscape else 0
    if settings is None:
        return fallback
    opt = str(option_unit or "tpu").strip().lower()
    key = f"flatbed/view_rot/{opt}"
    if not settings.contains(key):
        return fallback
    val = read_settings_int(settings, key, fallback)
    if val not in VALID_VIEW_ROTATIONS:
        return fallback
    return normalize_view_rotation_deg(val)


def load_flatbed_session_settings(settings: Optional[Any]) -> dict[str, Any]:
    """Load and sanitize global Tab 1 flatbed scan settings from QSettings."""
    scan_dpi = read_settings_int(settings, "flatbed/scan_dpi", 2400)
    if scan_dpi not in VALID_SCAN_DPIS:
        scan_dpi = 2400
    overview_dpi = read_settings_int(settings, "flatbed/overview_dpi", 150)
    if overview_dpi not in VALID_OVERVIEW_DPIS:
        overview_dpi = 150
    return {
        "landscape": read_settings_bool(settings, "flatbed/landscape", True),
        "auto_fit_after_overview": read_settings_bool(settings, "flatbed/auto_fit_after_overview", False),
        "option_unit": read_settings_choice(settings, "flatbed/option_unit", VALID_OPTION_UNITS, "tpu"),
        "film_type": read_settings_choice(settings, "flatbed/film_type", VALID_FILM_TYPES, "color_negative"),
        "scan_dpi": scan_dpi,
        "overview_dpi": overview_dpi,
        "include_ir": read_settings_bool(settings, "flatbed/include_ir", True),
        "auto_fit_inset": read_settings_float(
            settings,
            "flatbed/auto_fit_inset",
            0.4,
            min_val=0.0,
            max_val=3.0,
        ),
        "overview_dev": read_settings_bool(settings, "flatbed/overview_dev", True),
        "workflow_mode": read_settings_choice(settings, "export/workflow_mode", VALID_WORKFLOW_MODES, "immediate"),
    }


def save_flatbed_session_settings(settings: Optional[Any], state: dict[str, Any]) -> None:
    """Persist global Tab 1 flatbed scan settings into QSettings."""
    if settings is None:
        return
    opt = str(state.get("option_unit", "tpu") or "tpu").strip().lower()
    if opt not in VALID_OPTION_UNITS:
        opt = "tpu"
    ft = str(state.get("film_type", "color_negative") or "color_negative").strip().lower()
    if ft not in VALID_FILM_TYPES:
        ft = "color_negative"
    try:
        dpi = int(state.get("scan_dpi", 2400))
    except (TypeError, ValueError):
        dpi = 2400
    if dpi not in VALID_SCAN_DPIS:
        dpi = 2400
    try:
        ov_dpi = int(state.get("overview_dpi", 150))
    except (TypeError, ValueError):
        ov_dpi = 150
    if ov_dpi not in VALID_OVERVIEW_DPIS:
        ov_dpi = 150
    try:
        inset = float(state.get("auto_fit_inset", 0.4))
    except (TypeError, ValueError):
        inset = 0.4
    if not math.isfinite(inset):
        inset = 0.4
    inset = round(max(0.0, min(3.0, inset)), 2)

    settings.setValue("flatbed/option_unit", opt)
    settings.setValue("flatbed/landscape", bool(state.get("landscape", True)))
    settings.setValue("flatbed/auto_fit_after_overview", bool(state.get("auto_fit_after_overview", False)))
    settings.setValue("flatbed/film_type", ft)
    settings.setValue("flatbed/scan_dpi", dpi)
    settings.setValue("flatbed/overview_dpi", ov_dpi)
    settings.setValue("flatbed/include_ir", bool(state.get("include_ir", True)))
    settings.setValue("flatbed/auto_fit_inset", inset)
    settings.setValue("flatbed/overview_dev", bool(state.get("overview_dev", True)))
    wf = str(state.get("workflow_mode", "immediate") or "immediate").strip().lower()
    if wf not in VALID_WORKFLOW_MODES:
        wf = "immediate"
    settings.setValue("export/workflow_mode", wf)


def load_custom_grid_settings(settings: Optional[Any]) -> dict[str, Any]:
    """Load last-used custom grid dialog values from QSettings safely."""
    valid_presets = ("35mm", "120_645", "120_6x6", "120_6x7", "120_6x9", "120_6x10", "4x5", "custom")
    return {
        "preset_key": read_settings_choice(settings, "custom_grid/preset_key", valid_presets, "35mm"),
        "frame_w_mm": read_settings_float(settings, "custom_grid/frame_w_mm", 36.0, min_val=2.0, max_val=295.0),
        "frame_h_mm": read_settings_float(settings, "custom_grid/frame_h_mm", 24.0, min_val=2.0, max_val=295.0),
        "gap_x_mm": read_settings_float(settings, "custom_grid/gap_x_mm", 2.5, min_val=0.0, max_val=50.0),
        "gap_y_mm": read_settings_float(settings, "custom_grid/gap_y_mm", 6.0, min_val=0.0, max_val=50.0),
        "cols": read_settings_int(settings, "custom_grid/cols", 6, min_val=1, max_val=12),
        "rows": read_settings_int(settings, "custom_grid/rows", 2, min_val=1, max_val=12),
        "order_by_view": read_settings_bool(settings, "custom_grid/order_by_view", True),
        "overflow_mode": read_settings_choice(
            settings, "custom_grid/overflow_mode", ("auto_fit", "clip_outside"), "auto_fit"
        ),
    }


def save_custom_grid_settings(settings: Optional[Any], state: dict[str, Any]) -> None:
    """Persist custom grid dialog inputs into QSettings."""
    if settings is None:
        return
    settings.setValue("custom_grid/preset_key", str(state.get("preset_key", "35mm")))
    settings.setValue("custom_grid/frame_w_mm", round(float(state.get("frame_w_mm", 36.0)), 2))
    settings.setValue("custom_grid/frame_h_mm", round(float(state.get("frame_h_mm", 24.0)), 2))
    settings.setValue("custom_grid/gap_x_mm", round(float(state.get("gap_x_mm", 2.5)), 2))
    settings.setValue("custom_grid/gap_y_mm", round(float(state.get("gap_y_mm", 6.0)), 2))
    settings.setValue("custom_grid/cols", max(1, min(12, int(state.get("cols", 6)))))
    settings.setValue("custom_grid/rows", max(1, min(12, int(state.get("rows", 2)))))
    settings.setValue("custom_grid/order_by_view", bool(state.get("order_by_view", True)))
    mode = "clip_outside" if str(state.get("overflow_mode", "auto_fit")) == "clip_outside" else "auto_fit"
    settings.setValue("custom_grid/overflow_mode", mode)
