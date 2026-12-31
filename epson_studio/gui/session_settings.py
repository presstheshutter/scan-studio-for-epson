# SPDX-License-Identifier: GPL-3.0-or-later
"""Defensive QSettings persistence helpers for Scan Studio for Epson session state."""
from __future__ import annotations

import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys
import tempfile
from typing import Any, Optional, Sequence

from ..view_transform import VALID_VIEW_ROTATIONS, normalize_view_rotation_deg
from .holder_presets import read_settings_bool

DEFAULT_SCAN_FOLDER_NAME = "ScanStudioForEpson"
TAB1_LEFT_MIN_WIDTH = 180
TAB1_CENTER_MIN_WIDTH = 420
TAB1_RIGHT_MIN_WIDTH = 200
DEFAULT_TAB1_SPLITTER_SIZES: tuple[int, int, int] = (360, 750, 330)

VALID_OPTION_UNITS: tuple[str, ...] = ("tpu", "tpu2", "flatbed")
VALID_FILM_TYPES: tuple[str, ...] = ("color_negative", "bw_negative", "positive")
VALID_SCAN_DPIS: tuple[int, ...] = (300, 600, 1200, 2400, 3200, 4800, 6400)
VALID_OVERVIEW_DPIS: tuple[int, ...] = (150, 300, 600)
VALID_WORKFLOW_MODES: tuple[str, ...] = ("immediate", "develop_first")
VALID_UI_LANGUAGES: tuple[str, ...] = ("ko", "en")


def load_ui_language(settings: Optional[Any]) -> Optional[str]:
    """Load saved UI language ('ko' or 'en') from QSettings, or None if unset/invalid."""
    if settings is None:
        return None
    raw = settings.value("ui/language", "")
    val = str(raw if raw is not None else "").strip().lower()
    return val if val in VALID_UI_LANGUAGES else None


def save_ui_language(settings: Optional[Any], lang: str) -> None:
    """Persist UI language ('ko' or 'en') into QSettings."""
    if settings is None:
        return
    val = str(lang or "").strip().lower()
    if val in VALID_UI_LANGUAGES:
        settings.setValue("ui/language", val)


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


def default_output_dir(*, platform: Optional[str] = None, home_dir: Optional[Path] = None) -> str:
    """Return the cross-platform Option A default save directory (~/Pictures/ScanStudioForEpson)."""
    _ = platform  # Kept for explicit API symmetry across OS tests.
    try:
        base_home = Path(home_dir) if home_dir is not None else Path.home()
        return str(base_home / "Pictures" / DEFAULT_SCAN_FOLDER_NAME)
    except (RuntimeError, OSError):
        return str(Path(tempfile.gettempdir()) / DEFAULT_SCAN_FOLDER_NAME)


def is_unusable_output_dir(path_str: str, *, platform: Optional[str] = None) -> bool:
    """Return True if path_str is empty, relative, system/bundle-protected, or non-writable."""
    raw = str(path_str or "").strip()
    if not raw:
        return True
    plat = (platform if platform is not None else sys.platform).lower()
    is_win = plat == "win32"
    pure_path = PureWindowsPath(raw) if is_win else PurePosixPath(raw)
    if not pure_path.is_absolute():
        return True

    parts_low = [p.lower() for p in pure_path.parts]
    if is_win:
        for i in range(len(parts_low) - 1):
            if parts_low[i] == "windows" and parts_low[i + 1] in ("system32", "syswow64"):
                return True
        if any(p in ("program files", "program files (x86)") for p in parts_low):
            return True
    else:
        if len(parts_low) <= 1:
            return True
        if len(parts_low) == 2 and parts_low[0] == "/" and parts_low[1] == "scans":
            return True
        if any(p.endswith(".app") for p in parts_low):
            return True
        if any(p == "apptranslocation" for p in parts_low):
            return True

    if platform is None or plat == sys.platform.lower():
        p = Path(raw)
        try:
            if p.exists() and not p.is_dir():
                return True
            if sys.platform != "win32":
                cur = p
                while True:
                    if cur.exists():
                        if not os.access(cur, os.W_OK):
                            return True
                        break
                    parent = cur.parent
                    if parent == cur:
                        break
                    cur = parent
        except OSError:
            return True
    return False


def resolve_safe_output_dir(
    saved_dir: str,
    fallback_dir: Optional[str] = None,
    *,
    platform: Optional[str] = None,
) -> tuple[str, bool]:
    """Return (resolved_dir, was_replaced) after filtering empty or unwritable legacy paths."""
    raw = str(saved_dir or "").strip()
    fb = str(fallback_dir or "").strip() or default_output_dir(platform=platform)
    if not raw:
        return fb, False
    if is_unusable_output_dir(raw, platform=platform):
        return fb, True
    return raw, False


def load_tab1_splitter_sizes(settings: Optional[Any]) -> list[int]:
    """Load validated Tab 1 horizontal splitter sizes from QSettings."""
    if settings is None:
        return list(DEFAULT_TAB1_SPLITTER_SIZES)
    raw = settings.value("flatbed/splitter_sizes", "")
    text = str(raw if raw is not None else "").strip()
    if not text:
        return list(DEFAULT_TAB1_SPLITTER_SIZES)
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 3:
        return list(DEFAULT_TAB1_SPLITTER_SIZES)
    try:
        sizes = [int(p) for p in parts]
    except (TypeError, ValueError):
        return list(DEFAULT_TAB1_SPLITTER_SIZES)
    if (
        sizes[0] < TAB1_LEFT_MIN_WIDTH
        or sizes[1] < TAB1_CENTER_MIN_WIDTH
        or sizes[2] < TAB1_RIGHT_MIN_WIDTH
        or sum(sizes) > 10000
    ):
        return list(DEFAULT_TAB1_SPLITTER_SIZES)
    return sizes


def save_tab1_splitter_sizes(settings: Optional[Any], sizes: Sequence[int]) -> None:
    """Persist Tab 1 horizontal splitter sizes as a comma-separated string in QSettings."""
    if settings is None or len(sizes) != 3:
        return
    try:
        vals = [int(v) for v in sizes]
    except (TypeError, ValueError):
        return
    if (
        vals[0] < TAB1_LEFT_MIN_WIDTH
        or vals[1] < TAB1_CENTER_MIN_WIDTH
        or vals[2] < TAB1_RIGHT_MIN_WIDTH
        or sum(vals) > 10000
    ):
        return
    settings.setValue("flatbed/splitter_sizes", ",".join(str(v) for v in vals))
