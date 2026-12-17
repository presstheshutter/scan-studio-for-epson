# SPDX-License-Identifier: GPL-3.0-or-later
"""Epson Perfection V700/V750/V800/V850 flatbed TPU scanner controller and shared base."""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable, Optional

import numpy as np

from .esci2 import (
    CAN,
    CMD_FS_IDENTITY,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    CMD_FS_STATUS,
    NAK,
    EpsonIdentity,
    EpsonStatus,
    build_fs_scan_params,
    mm_to_epson_px,
    parse_fs_identity,
    parse_fs_status,
    unpack_epson_16bit_ir,
    unpack_epson_16bit_rgb,
)
from .models import EpsonDiagnostic, ScanResult
from .processing import append_scan_debug_log
from .transport import (
    EpsonDeviceSummary,
    EpsonTransport,
    EpsonTransportError,
    create_epson_transport,
)


@dataclass(frozen=True)
class EpsonProfile:
    """Hardware geometry and capabilities for Epson Perfection V-Series flatbed scanners."""

    model_key: str
    display_name: str
    tpu_width_mm: float = 149.0
    tpu_height_mm: float = 247.0
    flatbed_width_mm: float = 216.0
    flatbed_height_mm: float = 297.0
    supported_dpis: tuple[int, ...] = (300, 600, 1200, 2400, 3200, 4800, 6400)
    bit_depth: int = 16
    supports_ir: bool = True


EPSON_PROFILES: dict[str, EpsonProfile] = {
    "V700": EpsonProfile(
        model_key="V700",
        display_name="Epson Perfection V700 / V750 (GT-X900 / GT-X970)",
    ),
    "V850": EpsonProfile(
        model_key="V850",
        display_name="Epson Perfection V800 / V850 (GT-X980)",
    ),
}


class EpsonScannerBase:
    """Shared interface for real and simulated Epson Perfection V-Series scanners."""

    def __init__(self, profile: Optional[EpsonProfile] = None) -> None:
        self.profile: EpsonProfile = profile or EPSON_PROFILES["V700"]

    @property
    def bed_width_mm(self) -> float:
        return float(self.profile.tpu_width_mm)

    @property
    def bed_height_mm(self) -> float:
        return float(self.profile.tpu_height_mm)

    def display_model_name(self) -> str:
        return self.profile.display_name

    def cancel_pending_io(self) -> None:
        return

    def open(self) -> EpsonDeviceSummary:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def collect_diagnostics(self) -> EpsonDiagnostic:
        raise NotImplementedError

    def scan_overview(
        self,
        dpi: int = 300,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> ScanResult:
        raise NotImplementedError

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
        raise NotImplementedError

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
        )


class EpsonScanner(EpsonScannerBase):
    """Real Epson Perfection V700/V750/V800/V850 ESC/I-2 scanner controller."""

    def __init__(self, transport: Optional[EpsonTransport] = None) -> None:
        super().__init__(profile=EPSON_PROFILES["V700"])
        self.transport: EpsonTransport = transport or create_epson_transport()
        self._identity: Optional[EpsonIdentity] = None
        self._status: Optional[EpsonStatus] = None

    def open(self) -> EpsonDeviceSummary:
        summary = self.transport.open()
        if summary.product_code in EPSON_PROFILES:
            self.profile = EPSON_PROFILES[summary.product_code]
        return summary

    def close(self) -> None:
        self.transport.close()

    def cancel_pending_io(self) -> None:
        try:
            if self.transport.is_open:
                self.transport.write(bytes([CAN]))
        except Exception:
            pass
        try:
            self.transport.cancel_io()
        except Exception:
            pass

    def _ensure_open(self) -> EpsonDeviceSummary:
        if not self.transport.is_open:
            return self.open()
        assert self.transport.summary is not None
        return self.transport.summary

    def query_identity(self) -> EpsonIdentity:
        self._ensure_open()
        raw = self.transport.exchange(CMD_FS_IDENTITY, 80, exact=False)
        ident = parse_fs_identity(raw)
        self._identity = ident
        if any(tag in ident.model_name for tag in ("V800", "V850", "GT-X980")):
            self.profile = EPSON_PROFILES["V850"]
        elif any(tag in ident.model_name for tag in ("V700", "V750", "GT-X900")):
            self.profile = EPSON_PROFILES["V700"]
        return ident

    def query_status(self) -> EpsonStatus:
        self._ensure_open()
        raw = self.transport.exchange(CMD_FS_STATUS, 32, exact=False)
        st = parse_fs_status(raw)
        self._status = st
        return st

    def collect_diagnostics(self) -> EpsonDiagnostic:
        try:
            dev_summary = self._ensure_open()
        except EpsonTransportError as exc:
            raise EpsonTransportError(
                f"{exc}\n\n"
                "[Epson V-Series 드라이버 안내]\n"
                "• Windows: Epson Perfection V700/V850 공식 USB 드라이버(usbscan.sys)가 설치되어 있고 스캐너 전원이 켜져 있는지 확인하세요.\n"
                "• macOS: Homebrew libusb(brew install libusb) 및 pyusb 환경에서 Epson USB 연결을 확인하세요."
            ) from exc

        ident = self.query_identity()
        status = self.query_status()
        append_scan_debug_log(
            "epson_collect_diagnostics",
            {
                "device_path": dev_summary.device_path,
                "model": ident.model_name or dev_summary.model_name,
                "optical_dpi": ident.optical_dpi,
                "tpu_installed": status.tpu_installed,
                "tpu_cover_open": status.tpu_cover_open,
                "warming_up": status.warming_up,
            },
        )
        if status.fatal_error:
            st_txt = "스캐너 하드웨어 오류"
        elif status.tpu_cover_open:
            st_txt = "TPU 덮개 열림"
        elif status.tpu_installed:
            st_txt = "TPU 준비됨"
        else:
            st_txt = "평판 반사 원고 모드"

        return EpsonDiagnostic(
            device_path=dev_summary.device_path,
            bus_type=dev_summary.bus_type,
            model_name=ident.model_name or dev_summary.model_name or self.profile.display_name,
            command_level=ident.command_level or "ESC/I-2",
            optical_dpi=ident.optical_dpi,
            tpu_installed=status.tpu_installed,
            tpu_cover_open=status.tpu_cover_open,
            warming_up=status.warming_up,
            fatal_error=status.fatal_error,
            status_text=st_txt,
        )

    def _run_esci2_pass(
        self,
        *,
        x_px: int,
        y_px: int,
        w_px: int,
        h_px: int,
        dpi: int,
        color_mode: str,
        film_type: str,
        cancel_event: Optional[threading.Event],
        progress_cb: Optional[Callable[[float, str], None]],
        label: str,
    ) -> bytes:
        params = build_fs_scan_params(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=dpi,
            bit_depth=16,
            color_mode=color_mode,
            option_unit="tpu",
            film_type=film_type,
            linear_gamma=True,
        )
        self.transport.write(CMD_FS_SET_PARAMS)
        ack = self.transport.read(1, exact=False)
        if ack and ack[0] == NAK:
            raise EpsonTransportError(f"ESC/I-2 FS W 명령 거부(NAK): {label}")

        self.transport.write(params)
        ack2 = self.transport.read(1, exact=False)
        if ack2 and ack2[0] == NAK:
            raise EpsonTransportError(f"ESC/I-2 스캔 파라미터 거부(NAK): {label}")

        channels = 3 if color_mode == "rgb" else 1
        expected_bytes = int(w_px) * int(h_px) * channels * 2
        self.transport.write(CMD_FS_SCAN)

        chunks: list[bytes] = []
        received = 0
        while received < expected_bytes:
            if cancel_event is not None and cancel_event.is_set():
                self.cancel_pending_io()
                raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")
            block = self.transport.read(min(65536, expected_bytes - received), exact=False)
            if not block:
                break
            chunks.append(block)
            received += len(block)
            if progress_cb is not None and expected_bytes > 0:
                progress_cb(min(1.0, received / expected_bytes), f"{label} ({received * 100 // expected_bytes}%)")
        return b"".join(chunks)

    def scan_overview(
        self,
        dpi: int = 300,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> ScanResult:
        t0 = time.monotonic()
        self._ensure_open()
        use_dpi = max(300, int(dpi))
        w_px = mm_to_epson_px(self.bed_width_mm, use_dpi)
        h_px = mm_to_epson_px(self.bed_height_mm, use_dpi)
        raw_bytes = self._run_esci2_pass(
            x_px=0,
            y_px=0,
            w_px=w_px,
            h_px=h_px,
            dpi=use_dpi,
            color_mode="rgb",
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
            label="Epson 평판 전체 프리뷰 수신 중",
        )
        rgb = unpack_epson_16bit_rgb(raw_bytes, w_px, h_px)
        elapsed = time.monotonic() - t0
        append_scan_debug_log(
            "epson_scan_overview",
            {"dpi": use_dpi, "w_px": w_px, "h_px": h_px, "elapsed_s": round(elapsed, 3)},
        )
        return ScanResult(
            rgb=rgb,
            ir=None,
            dpi=use_dpi,
            bit_depth=16,
            width_px=w_px,
            height_px=h_px,
            x_mm=0.0,
            y_mm=0.0,
            w_mm=self.bed_width_mm,
            h_mm=self.bed_height_mm,
            elapsed_s=elapsed,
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
        self._ensure_open()

        bx = max(0.0, min(self.bed_width_mm - 1.0, float(x_mm)))
        by = max(0.0, min(self.bed_height_mm - 1.0, float(y_mm)))
        bw = max(1.0, min(self.bed_width_mm - bx, float(w_mm)))
        bh = max(1.0, min(self.bed_height_mm - by, float(h_mm)))
        use_dpi = max(300, int(dpi))

        x_px = mm_to_epson_px(bx, use_dpi)
        y_px = mm_to_epson_px(by, use_dpi)
        w_px = mm_to_epson_px(bw, use_dpi)
        h_px = mm_to_epson_px(bh, use_dpi)

        rgb_weight = 0.65 if include_ir else 1.0
        rgb_bytes = self._run_esci2_pass(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=use_dpi,
            color_mode="rgb",
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=(
                (lambda f, m: progress_cb(f * rgb_weight, m)) if progress_cb is not None else None
            ),
            label=f"Epson 16-bit 선형 RGB 스캔 ({use_dpi} DPI)",
        )
        rgb = unpack_epson_16bit_rgb(rgb_bytes, w_px, h_px)

        ir: Optional[np.ndarray] = None
        if include_ir:
            ir_bytes = self._run_esci2_pass(
                x_px=x_px,
                y_px=y_px,
                w_px=w_px,
                h_px=h_px,
                dpi=use_dpi,
                color_mode="ir",
                film_type=film_type,
                cancel_event=cancel_event,
                progress_cb=(
                    (lambda f, m: progress_cb(rgb_weight + f * (1.0 - rgb_weight), m))
                    if progress_cb is not None
                    else None
                ),
                label=f"Epson 적외선(IR) 먼지 채널 스캔 ({use_dpi} DPI)",
            )
            ir = unpack_epson_16bit_ir(ir_bytes, w_px, h_px)

        elapsed = time.monotonic() - t0
        append_scan_debug_log(
            "epson_scan_window",
            {
                "dpi": use_dpi,
                "x_mm": round(bx, 2),
                "y_mm": round(by, 2),
                "w_mm": round(bw, 2),
                "h_mm": round(bh, 2),
                "w_px": w_px,
                "h_px": h_px,
                "include_ir": include_ir,
                "elapsed_s": round(elapsed, 3),
            },
        )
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
            elapsed_s=elapsed,
        )
