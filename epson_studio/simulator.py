# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulated Epson Perfection V700/V850 flatbed TPU scanner for offline UI & regression testing."""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

from .esci2 import mm_to_epson_px, resolve_option_unit_optics
from .i18n import tr
from .models import EpsonDiagnostic, ScanResult
from .scanner import EPSON_PROFILES, EpsonProfile, EpsonScannerBase
from .transport import EpsonDeviceSummary


class SimulatedEpsonScanner(EpsonScannerBase):
    """In-memory 16-bit linear RGB+IR Epson Perfection V700/V850 simulator."""

    def __init__(self, profile: Optional[EpsonProfile] = None) -> None:
        super().__init__(profile=profile or EPSON_PROFILES["V700"])
        self._is_open = False
        self.simulated_optimal_focus_mm: float = 3.0
        self.simulated_holder_height_mm: float = 3.0

    def open(self) -> EpsonDeviceSummary:
        self._is_open = True
        return EpsonDeviceSummary(
            device_path="sim://epson-v700",
            bus_type="sim",
            model_name=self.profile.display_name,
            product_code=self.profile.model_key,
            vendor_id=0x04B8,
            product_id=0x012C,
        )

    def close(self) -> None:
        self._is_open = False

    def collect_diagnostics(self) -> EpsonDiagnostic:
        dev = self.open()
        optics = resolve_option_unit_optics("tpu")
        return EpsonDiagnostic(
            device_path=dev.device_path,
            bus_type="sim",
            model_name=tr("sim.model_badge", name=self.profile.display_name),
            command_level="SIM-1.0",
            optical_dpi=6400,
            tpu_installed=True,
            tpu_cover_open=False,
            warming_up=False,
            fatal_error=False,
            status_text=tr("sim.status_ready"),
            tpu2_installed=True,
            option_unit=optics.option_unit,
            active_lens=optics.active_lens,
            focus_plane_mm=optics.focus_plane_mm,
            tpu_area_mm=(149.86, 246.38),
            tpu2_area_mm=(self.profile.tpu2_width_mm, self.profile.tpu2_height_mm),
            flatbed_area_mm=(self.profile.flatbed_width_mm, self.profile.flatbed_height_mm),
            status_key="sim.status_ready",
        )

    def _render_bed_region(
        self,
        *,
        bx: float,
        by: float,
        bw: float,
        bh: float,
        dpi: int,
        include_ir: bool,
        film_type: str,
        defocus_sigma_px: float = 0.0,
    ) -> tuple[np.ndarray, Optional[np.ndarray]]:
        w_px = mm_to_epson_px(bw, dpi)
        h_px = mm_to_epson_px(bh, dpi)

        xs = np.linspace(bx, bx + bw, w_px, dtype=np.float32)[None, :]
        ys = np.linspace(by, by + bh, h_px, dtype=np.float32)[:, None]

        is_pos = str(film_type).strip().lower() in ("positive", "slide_positive")
        if is_pos:
            r = np.full((h_px, w_px), 0.06, dtype=np.float32)
            g = np.full((h_px, w_px), 0.06, dtype=np.float32)
            b = np.full((h_px, w_px), 0.07, dtype=np.float32)
        else:
            r = np.full((h_px, w_px), 0.62, dtype=np.float32)
            g = np.full((h_px, w_px), 0.31, dtype=np.float32)
            b = np.full((h_px, w_px), 0.16, dtype=np.float32)

        col_centers = [36.0, 96.0]
        row_starts = [10.0 + i * 38.5 for i in range(6)]
        for c_idx, cx in enumerate(col_centers):
            in_strip_x = np.abs(xs - cx) <= 12.0
            for r_idx, ry0 in enumerate(row_starts):
                in_frame_y = (ys >= ry0) & (ys <= ry0 + 36.0)
                mask = in_strip_x & in_frame_y
                if not np.any(mask):
                    continue
                u = (xs - (cx - 12.0)) / 24.0
                v = (ys - ry0) / 36.0
                bars = 0.5 + 0.5 * np.sin(2.0 * np.pi * (u * 18.0 + v * 6.0))
                grad = 0.25 + 0.5 * (1.0 - v)
                tone_r = np.clip(0.22 + 0.45 * grad + 0.12 * bars, 0.05, 0.95)
                tone_g = np.clip(0.20 + 0.40 * grad + 0.12 * bars + 0.05 * ((c_idx + r_idx) % 2), 0.05, 0.95)
                tone_b = np.clip(0.18 + 0.35 * (1.0 - grad) + 0.12 * bars, 0.05, 0.95)
                if is_pos:
                    r = np.where(mask, tone_r, r)
                    g = np.where(mask, tone_g, g)
                    b = np.where(mask, tone_b, b)
                else:
                    r = np.where(mask, 0.60 * (1.0 - 0.72 * tone_r), r)
                    g = np.where(mask, 0.30 * (1.0 - 0.72 * tone_g), g)
                    b = np.where(mask, 0.15 * (1.0 - 0.72 * tone_b), b)

        rgb_f = np.stack([r, g, b], axis=-1)
        if defocus_sigma_px > 0.05:
            rgb_f = cv2.GaussianBlur(rgb_f, (0, 0), sigmaX=defocus_sigma_px, sigmaY=defocus_sigma_px)

        ir_u16: Optional[np.ndarray] = None
        if include_ir:
            ir_f = np.full((h_px, w_px), 0.90, dtype=np.float32)
            dust = (np.sin(xs * 2.7) * np.cos(ys * 3.1)) > 0.992
            ir_f = np.where(dust, 0.25, ir_f)
            rgb_f = np.where(dust[:, :, None], rgb_f * 0.35, rgb_f)
            ir_u16 = np.clip(np.round(ir_f * 65535.0), 0, 65535).astype(np.uint16)

        rgb_u16 = np.clip(np.round(rgb_f * 65535.0), 0, 65535).astype(np.uint16)
        return rgb_u16, ir_u16

    def scan_overview(
        self,
        dpi: int = 150,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        option_unit: str = "tpu",
    ) -> ScanResult:
        t0 = time.monotonic()
        optics = resolve_option_unit_optics(option_unit)
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)
        if progress_cb:
            progress_cb(0.2, tr("sim.overview_prog", unit=optics.option_unit.upper()))
        use_dpi = max(150, int(dpi))
        rgb, _ = self._render_bed_region(
            bx=0.0,
            by=0.0,
            bw=area_w_mm,
            bh=area_h_mm,
            dpi=use_dpi,
            include_ir=False,
            film_type=film_type,
        )
        if progress_cb:
            progress_cb(1.0, tr("sim.overview_done"))
        h_px, w_px = rgb.shape[:2]
        return ScanResult(
            rgb=rgb,
            ir=None,
            dpi=use_dpi,
            bit_depth=16,
            width_px=w_px,
            height_px=h_px,
            x_mm=0.0,
            y_mm=0.0,
            w_mm=area_w_mm,
            h_mm=area_h_mm,
            elapsed_s=time.monotonic() - t0,
            tpu_mode=(optics.option_unit != "flatbed"),
            option_unit=optics.option_unit,
            active_lens=optics.active_lens,
            focus_plane_mm=optics.focus_plane_mm,
        )

    def scan_window(
        self,
        x_mm: float,
        y_mm: float,
        w_mm: float,
        h_mm: float,
        dpi: int = 2400,
        bit_depth: int = 16,
        include_ir: bool = True,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        **kwargs,
    ) -> ScanResult:
        t0 = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError(tr("worker.cancelled"))
        optics = resolve_option_unit_optics(str(kwargs.get("option_unit", "tpu")))
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)
        if progress_cb:
            progress_cb(0.25, tr("sim.scan_prog", dpi=dpi))

        bx = max(0.0, min(area_w_mm - 1.0, float(x_mm)))
        by = max(0.0, min(area_h_mm - 1.0, float(y_mm)))
        bw = max(1.0, min(area_w_mm - bx, float(w_mm)))
        bh = max(1.0, min(area_h_mm - by, float(h_mm)))
        use_dpi = max(150, int(dpi))

        run_ir = bool(include_ir) and optics.supports_ir
        defocus = float(kwargs.get("defocus_sigma_px", 0.0))
        rgb, ir = self._render_bed_region(
            bx=bx,
            by=by,
            bw=bw,
            bh=bh,
            dpi=use_dpi,
            include_ir=run_ir,
            film_type=film_type,
            defocus_sigma_px=defocus,
        )
        if str(film_type).strip().lower() == "bw_negative":
            rf = rgb.astype(np.float32)
            gray = 0.299 * rf[..., 0] + 0.587 * rf[..., 1] + 0.114 * rf[..., 2]
            rgb = np.clip(np.rint(gray), 0.0, 65535.0).astype(np.uint16)
        if progress_cb:
            progress_cb(1.0, tr("sim.scan_done"))
        h_px, w_px = rgb.shape[:2]
        return ScanResult(
            rgb=rgb,
            ir=ir,
            dpi=use_dpi,
            bit_depth=16,
            width_px=w_px,
            height_px=h_px,
            x_mm=bx,
            y_mm=by,
            w_mm=bw,
            h_mm=bh,
            elapsed_s=time.monotonic() - t0,
            tpu_mode=(optics.option_unit != "flatbed"),
            option_unit=optics.option_unit,
            active_lens=optics.active_lens,
            focus_plane_mm=optics.focus_plane_mm,
        )

    def scan_window_ir_only(
        self,
        x_mm: float,
        y_mm: float,
        w_mm: float,
        h_mm: float,
        dpi: int = 2400,
        target_shape: Optional[tuple[int, int]] = None,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        **kwargs,
    ) -> np.ndarray:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError(tr("worker.cancelled"))
        optics = resolve_option_unit_optics(str(kwargs.get("option_unit", "tpu")))
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)
        if progress_cb:
            progress_cb(0.25, tr("sim.ir_prog", dpi=dpi))

        bx = max(0.0, min(area_w_mm - 1.0, float(x_mm)))
        by = max(0.0, min(area_h_mm - 1.0, float(y_mm)))
        bw = max(1.0, min(area_w_mm - bx, float(w_mm)))
        bh = max(1.0, min(area_h_mm - by, float(h_mm)))
        use_dpi = max(150, int(dpi))

        _, ir = self._render_bed_region(
            bx=bx,
            by=by,
            bw=bw,
            bh=bh,
            dpi=use_dpi,
            include_ir=True,
            film_type=film_type,
            defocus_sigma_px=float(kwargs.get("defocus_sigma_px", 0.0)),
        )
        assert ir is not None
        if target_shape is not None and ir.shape != (int(target_shape[0]), int(target_shape[1])):
            ir = cv2.resize(ir, (int(target_shape[1]), int(target_shape[0])), interpolation=cv2.INTER_LINEAR)
        if progress_cb:
            progress_cb(1.0, tr("sim.ir_done"))
        return ir

    def scan_focus_crop(
        self,
        center_x_mm: float,
        center_y_mm: float,
        crop_mm: float = 8.0,
        dpi: int = 3200,
        film_type: str = "color_negative",
        holder_height_mm: float = 3.0,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> ScanResult:
        self.simulated_holder_height_mm = float(holder_height_mm)
        delta_mm = abs(float(holder_height_mm) - float(self.simulated_optimal_focus_mm))
        sigma_px = delta_mm * 2.2
        half = max(1.0, float(crop_mm) * 0.5)
        cx = max(half, min(self.bed_width_mm - half, float(center_x_mm)))
        cy = max(half, min(self.bed_height_mm - half, float(center_y_mm)))
        return self.scan_window(
            x_mm=cx - half,
            y_mm=cy - half,
            w_mm=half * 2.0,
            h_mm=half * 2.0,
            dpi=dpi,
            bit_depth=16,
            include_ir=False,
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
            defocus_sigma_px=sigma_px,
        )
