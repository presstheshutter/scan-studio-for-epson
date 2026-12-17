# SPDX-License-Identifier: GPL-3.0-or-later
"""Epson Perfection V700/V750/V800/V850 flatbed TPU scanner controller and shared base."""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable, Optional

import numpy as np

from .esci2 import (
    ACK,
    CAN,
    CMD_FS_IDENTITY,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    CMD_FS_STATUS,
    FS_G_HEADER_LEN,
    NAK,
    EpsonIdentity,
    EpsonStatus,
    build_fs_scan_params,
    mm_to_epson_px,
    parse_fs_identity,
    parse_fs_scan_header,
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

    def wait_until_warm(
        self,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        timeout_s: float = 90.0,
        poll_interval_s: float = 0.5,
    ) -> EpsonStatus:
        """Poll FS F until the scanner's lamp warm-up finishes or raises on fatal error/timeout."""
        t0 = time.monotonic()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 예열 대기가 중단되었습니다.")
            st = self.query_status()
            if st.fatal_error:
                raise EpsonTransportError(f"Epson 예열 중 하드웨어 오류(FS F={st.raw.hex(' ')})")
            if not st.warming_up:
                return st
            elapsed = time.monotonic() - t0
            if elapsed > timeout_s:
                raise EpsonTransportError(f"Epson 램프 예열 시간 초과({timeout_s:.0f}s)")
            if progress_cb is not None:
                progress_cb(0.0, f"Epson 램프 예열 중... ({int(elapsed)}s)")
            if cancel_event is not None:
                cancel_event.wait(poll_interval_s)
            else:
                time.sleep(poll_interval_s)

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
        option_unit: str = "tpu",
    ) -> bytes:
        params = build_fs_scan_params(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=dpi,
            bit_depth=16,
            color_mode=color_mode,
            option_unit=option_unit,
            film_type=film_type,
            linear_gamma=True,
            block_lines=16,
        )
        channels = 3 if color_mode == "rgb" else 1
        expected_bytes = int(w_px) * int(h_px) * channels * 2

        hdr: Optional[object] = None
        hdr_raw = b""
        for attempt in range(4):
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")

            self.transport.write(CMD_FS_SET_PARAMS)
            ack = self.transport.read(1, exact=True)
            if len(ack) != 1 or ack[0] != ACK:
                raise EpsonTransportError(f"ESC/I-2 FS W 명령 거부(reply={ack.hex()}): {label}")

            self.transport.write(params)
            ack2 = self.transport.read(1, exact=True)
            if len(ack2) != 1 or ack2[0] != ACK:
                raise EpsonTransportError(f"ESC/I-2 스캔 파라미터 거부(reply={ack2.hex()}): {label}")

            self.transport.write(CMD_FS_SCAN)

            first = self.transport.read(1, exact=True)
            if not first:
                raise EpsonTransportError(f"ESC/I-2 FS G 응답 없음: {label}")
            if first[0] == NAK:
                raise EpsonTransportError(f"ESC/I-2 FS G 명령 거부(NAK): {label}")

            rest = self.transport.read(FS_G_HEADER_LEN - 1, exact=True)
            hdr_raw = first + rest
            hdr = parse_fs_scan_header(hdr_raw)
            append_scan_debug_log(
                "epson_fsg_first_header",
                {
                    "label": label,
                    "attempt": attempt,
                    "hex": hdr_raw.hex(" "),
                    "stx": hdr.stx,
                    "status": hdr.status,
                    "block_size": hdr.block_size,
                    "block_count": hdr.block_count,
                    "last_block_size": hdr.last_block_size,
                    "total_bytes": hdr.total_bytes,
                    "expected_bytes": expected_bytes,
                },
            )
            if not hdr.is_valid_stx:
                raise EpsonTransportError(
                    f"ESC/I-2 FS G 잘못된 블록 헤더(STX=0x{hdr.stx:02x}, hex={hdr_raw.hex(' ')}): {label}"
                )
            if hdr.is_empty_error:
                st = self.query_status()
                if st.warming_up:
                    append_scan_debug_log(
                        "epson_fsg_warmup_wait",
                        {"label": label, "attempt": attempt, "status": hdr.status, "hex": hdr_raw.hex(" ")},
                    )
                    if attempt >= 3:
                        raise EpsonTransportError(f"Epson 램프 예열 재시도 초과(status=0x{hdr.status:02x}): {label}")
                    self.wait_until_warm(cancel_event=cancel_event, progress_cb=progress_cb)
                    continue
                raise EpsonTransportError(
                    f"ESC/I-2 스캔 시작 오류(FS G status=0x{hdr.status:02x}, FS F={st.raw.hex(' ')}): {label}"
                )
            if hdr.fatal_error:
                raise EpsonTransportError(
                    f"ESC/I-2 스캔 중 하드웨어 오류(status=0x{hdr.status:02x}, hex={hdr_raw.hex(' ')}): {label}"
                )
            break

        assert hdr is not None
        chunks: list[bytes] = []
        total_blocks = hdr.total_blocks
        total_bytes = max(1, hdr.total_bytes)
        bytes_received = 0
        for bi in range(total_blocks):
            cur_data_len = hdr.block_size if bi < hdr.block_count else hdr.last_block_size
            to_read = cur_data_len + 1
            block_parts: list[bytes] = []
            remaining = to_read
            while remaining > 0:
                if cancel_event is not None and cancel_event.is_set():
                    self.cancel_pending_io()
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")
                part = self.transport.read(min(65536, remaining), exact=True)
                if not part:
                    raise EpsonTransportError(f"ESC/I-2 블록 데이터 수신 중단(남은 바이트={remaining}): {label}")
                block_parts.append(part)
                remaining -= len(part)
            block_raw = b"".join(block_parts)
            block_data = block_raw[:cur_data_len]
            block_err = block_raw[-1]
            if block_err != 0:
                raise EpsonTransportError(f"ESC/I-2 블록 {bi} 오류 코드(0x{block_err:02x}): {label}")

            chunks.append(block_data)
            bytes_received += cur_data_len

            if progress_cb is not None:
                frac = min(1.0, bytes_received / total_bytes)
                pct = min(100, bytes_received * 100 // total_bytes)
                progress_cb(frac, f"{label} ({pct}%)")

            if bi < total_blocks - 1:
                if cancel_event is not None and cancel_event.is_set():
                    try:
                        self.transport.write(bytes([CAN]))
                        self.transport.read(65536, exact=False)
                    except Exception:
                        pass
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")
                self.transport.write(bytes([ACK]))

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

        option_unit = str(kwargs.get("option_unit", "tpu"))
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
            option_unit=option_unit,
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
                option_unit=option_unit,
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
