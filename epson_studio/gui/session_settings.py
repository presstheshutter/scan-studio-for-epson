# SPDX-License-Identifier: GPL-3.0-or-later
"""Defensive QSettings persistence helpers for Scan Studio for Epson session state."""
from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from .holder_presets import read_settings_bool

VALID_OPTION_UNITS: tuple[str, ...] = ("tpu", "tpu2", "flatbed")
VALID_FILM_TYPES: tuple[str, ...] = ("color_negative", "bw_negative", "positive")
VALID_SCAN_DPIS: tuple[int, ...] = (300, 600, 1200, 2400, 3200, 4800, 6400)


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


def load_flatbed_session_settings(settings: Optional[Any]) -> dict[str, Any]:
    """Load and sanitize global Tab 1 flatbed scan settings from QSettings."""
    scan_dpi = read_settings_int(settings, "flatbed/scan_dpi", 2400)
    if scan_dpi not in VALID_SCAN_DPIS:
        scan_dpi = 2400
    return {
        "landscape": read_settings_bool(settings, "flatbed/landscape", True),
        "auto_fit_after_overview": read_settings_bool(settings, "flatbed/auto_fit_after_overview", False),
        "option_unit": read_settings_choice(settings, "flatbed/option_unit", VALID_OPTION_UNITS, "tpu"),
        "film_type": read_settings_choice(settings, "flatbed/film_type", VALID_FILM_TYPES, "color_negative"),
        "scan_dpi": scan_dpi,
        "include_ir": read_settings_bool(settings, "flatbed/include_ir", True),
        "auto_fit_inset": read_settings_float(
            settings,
            "flatbed/auto_fit_inset",
            0.4,
            min_val=0.0,
            max_val=3.0,
        ),
        "overview_dev": read_settings_bool(settings, "flatbed/overview_dev", True),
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
    settings.setValue("flatbed/include_ir", bool(state.get("include_ir", True)))
    settings.setValue("flatbed/auto_fit_inset", inset)
    settings.setValue("flatbed/overview_dev", bool(state.get("overview_dev", True)))
