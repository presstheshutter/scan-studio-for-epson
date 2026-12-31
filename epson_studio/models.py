# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained data models for Scan Studio for Epson (zero Coolscan dependencies)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class FrameBox:
    """2D film frame rectangle on the Epson TPU flatbed (millimeters)."""

    index: int
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    enabled: bool = True
    rotation_deg: float = 0.0

    def label(self) -> str:
        return f"F{self.index}"

    def right_mm(self) -> float:
        return self.x_mm + self.w_mm

    def bottom_mm(self) -> float:
        return self.y_mm + self.h_mm


@dataclass
class ScanResult:
    """Scanned upright 16-bit image container returned by EpsonScanner and SimulatedEpsonScanner."""

    rgb: np.ndarray
    ir: Optional[np.ndarray]
    dpi: int
    bit_depth: int
    width_px: int
    height_px: int
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    elapsed_s: float = 0.0
    tpu_mode: bool = True
    stitch_info: Optional[dict] = field(default_factory=lambda: {"upright": True})
    option_unit: str = "tpu"
    active_lens: str = "High-Res 6400 DPI (TPU1 Film Holder)"
    focus_plane_mm: float = 3.0


@dataclass
class EpsonDiagnostic:
    """Hardware identity & TPU status snapshot for Epson Perfection V-Series."""

    device_path: str
    bus_type: str
    model_name: str
    command_level: str
    optical_dpi: int
    tpu_installed: bool
    tpu_cover_open: bool
    warming_up: bool
    fatal_error: bool
    status_text: str
    tpu2_installed: bool = False
    option_unit: str = "tpu"
    active_lens: str = "High-Res 6400 DPI (TPU1 Film Holder)"
    focus_plane_mm: float = 3.0
    tpu_area_mm: tuple[float, float] = (149.86, 246.38)
    tpu2_area_mm: tuple[float, float] = (203.2, 254.0)
    flatbed_area_mm: tuple[float, float] = (215.9, 297.18)
    status_key: str = ""
