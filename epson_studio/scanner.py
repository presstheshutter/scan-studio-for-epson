# SPDX-License-Identifier: GPL-3.0-or-later
"""Epson Perfection V700/V750/V800/V850 flatbed TPU scanner controller and shared base."""
from __future__ import annotations

from dataclasses import dataclass
import sys
import threading
import time
from typing import Callable, Optional, TypeVar

import numpy as np

from . import __version__

from .esci2 import (
    ACK,
    CAN,
    CMD_ESC_ENABLE_IR,
    CMD_ESC_RESET,
    CMD_FS_GET_PARAMS,
    CMD_FS_IDENTITY,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    CMD_FS_STATUS,
    FS_G_HEADER_LEN,
    FS_G_READ_CHUNK_BYTES,
    NAK,
    EpsonIdentity,
    EpsonStatus,
    build_fs_scan_params,
    build_ir_unlock_payload,
    mm_to_epson_px,
    parse_fs_identity,
    parse_fs_scan_header,
    parse_fs_status,
    repair_esci2_block_packet_rotation,
    resolve_option_unit_optics,
    unpack_epson_16bit_gray,
    unpack_epson_16bit_ir,
    unpack_epson_16bit_rgb,
)
from .frame_geometry import ScanCoordinateError, validate_scan_window_mm
from .models import EpsonDiagnostic, ScanResult
from .processing import append_scan_debug_log, compute_raw_ir_stats
from .transport import (
    EpsonDeviceSummary,
    EpsonTransport,
    EpsonTransportError,
    create_epson_transport,
)

_T = TypeVar("_T")


@dataclass(frozen=True)
class EpsonProfile:
    """Hardware geometry and capabilities for Epson Perfection V-Series flatbed scanners."""

    model_key: str
    display_name: str
    tpu_width_mm: float = 149.0
    tpu_height_mm: float = 246.0
    tpu2_width_mm: float = 203.2
    tpu2_height_mm: float = 254.0
    flatbed_width_mm: float = 215.9
    flatbed_height_mm: float = 297.18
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

    def area_bounds_mm(self, option_unit: str = "tpu") -> tuple[float, float]:
        opt = str(option_unit or "tpu").strip().lower()
        if opt == "flatbed":
            return (float(self.profile.flatbed_width_mm), float(self.profile.flatbed_height_mm))
        if opt == "tpu2":
            return (float(self.profile.tpu2_width_mm), float(self.profile.tpu2_height_mm))
        return (float(self.profile.tpu_width_mm), float(self.profile.tpu_height_mm))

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
        dpi: int = 150,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        option_unit: str = "tpu",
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

    IR_MODE_PRE_UNLOCK_DELAY_S: float = 0.5
    IR_MODE_POST_UNLOCK_DELAY_S: float = 0.1
    HANDSHAKE_READ_TIMEOUT_S: int = 25
    HANDSHAKE_WRITE_TIMEOUT_S: int = 10
    BLOCK_READ_TIMEOUT_S: int = 60
    WARMUP_POLL_READ_TIMEOUT_S: int = 25
    WARMUP_POLL_WRITE_TIMEOUT_S: int = 10
    WARMUP_MAX_CONSECUTIVE_IO_ERRORS: int = 3
    POST_IR_COOLDOWN_DELAY_S: float = 2.0
    STATUS_146_RETRY_DELAY_S: float = 2.5
    IR_STATUS_146_RETRY_DELAY_S: float = 2.5
    REOPEN_RECOVERY_DELAY_S: float = 1.5
    RECOVERY_STEP_SETTLE_S: float = 0.3
    POST_RECOVERY_RETRY_SETTLE_S: float = 0.5
    RECONNECT_SETTLE_S: float = 0.5
    STATUS_146_PRE_PROBE_SETTLE_S: float = 0.3
    DIAGNOSTICS_READ_TIMEOUT_S: int = 15
    DIAGNOSTICS_WRITE_TIMEOUT_S: int = 10
    RECOVERY_PROBE_TIMEOUT_S: int = 4
    DEVICE_RESET_REOPEN_ATTEMPTS: int = 4
    DEVICE_RESET_REOPEN_RETRY_DELAY_S: float = 1.0

    def _set_transport_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        if not self.transport.is_open:
            return
        try:
            self.transport.set_timeouts(max(1, int(read_s)), max(1, int(write_s)), max(1, int(event_s)))
        except NotImplementedError:
            pass

    @staticmethod
    def _settle_delay(seconds: float, cancel_event: Optional[threading.Event] = None) -> None:
        dur = float(seconds)
        if dur <= 0.0:
            return
        if cancel_event is not None:
            if cancel_event.wait(dur):
                raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")
        else:
            time.sleep(dur)

    def __init__(self, transport: Optional[EpsonTransport] = None) -> None:
        super().__init__(profile=EPSON_PROFILES["V700"])
        self.transport: EpsonTransport = transport or create_epson_transport()
        self._identity: Optional[EpsonIdentity] = None
        self._status: Optional[EpsonStatus] = None
        self._last_ir_finished_mono: Optional[float] = None

    def open(self) -> EpsonDeviceSummary:
        summary = self.transport.open()
        if summary.product_code in EPSON_PROFILES:
            self.profile = EPSON_PROFILES[summary.product_code]
        return summary

    def close(self) -> None:
        self._identity = None
        self._status = None
        self.transport.close()

    def reconnect(self) -> EpsonDeviceSummary:
        """Force-close any stale USB handle and rediscover/reopen the scanner."""
        self.close()
        return self.open()

    def cancel_pending_io(self) -> None:
        # Cancel blocking Win32/USB I/O first without acquiring _io_lock so the UI thread never stalls.
        try:
            self.transport.cancel_io()
        except Exception:
            pass

    def _ensure_open(self, verify: bool = False) -> EpsonDeviceSummary:
        if not self.transport.is_open:
            return self.open()
        if verify and not self.transport.probe():
            return self.reconnect()
        if self.transport.summary is None:
            return self.reconnect()
        return self.transport.summary

    def _with_auto_recover(self, op_name: str, fn: Callable[[], _T]) -> _T:
        """Execute a short idempotent scanner command; auto-reopen once on stale USB handle errors."""
        try:
            return fn()
        except EpsonTransportError as exc:
            if not exc.needs_reopen:
                raise
            self.close()
            append_scan_debug_log(
                "epson_usb_auto_recover",
                {"op": op_name, "winerror": exc.winerror, "error": str(exc)},
            )
            try:
                self.open()
            except EpsonTransportError:
                self.close()
                raise
            try:
                return fn()
            except EpsonTransportError as retry_exc:
                if retry_exc.needs_reopen:
                    self.close()
                raise

    def _drain_short_reply(self, max_chunks: int = 8) -> bytes:
        """Drain pending Bulk-IN bytes using current short timeout without leaking stale handles."""
        drained: list[bytes] = []
        buffered = self.transport.flush_rx_buffer()
        if buffered:
            drained.append(buffered)
        for _ in range(max_chunks):
            try:
                chunk = self.transport.read(65536, exact=False)
            except EpsonTransportError as exc:
                if exc.is_timeout or exc.is_aborted:
                    break
                raise
            if not chunk:
                break
            drained.append(chunk)
            if len(chunk) <= 16:
                break
        return b"".join(drained)

    def _probe_fs_status_ok(self) -> tuple[bool, str]:
        """Query FS F with recovery probe timeout (4s) and report (is_healthy_16b, hex_str)."""
        orig_r = int(getattr(self.transport, "_read_timeout_s", 2))
        orig_w = int(getattr(self.transport, "_write_timeout_s", 2))
        try:
            if not self.transport.is_open:
                self.open()
            self.transport.set_timeouts(self.RECOVERY_PROBE_TIMEOUT_S, max(3, orig_w), 2)
            raw_st = self.transport.exchange(CMD_FS_STATUS, 32, exact=False)
            while len(raw_st) > 16 and raw_st[0] in (0x00, ACK):
                raw_st = raw_st[1:]
            if 0 < len(raw_st) < 16 and raw_st != bytes([NAK]) and self.transport.is_open:
                self.transport.set_timeouts(2, 2, 2)
                for _ in range(2):
                    if not self.transport.is_open:
                        break
                    try:
                        part = self.transport.read(32, exact=False)
                    except EpsonTransportError as exc:
                        if exc.is_timeout or exc.is_aborted:
                            break
                        raise
                    if not part:
                        break
                    raw_st += part
                    while len(raw_st) > 16 and raw_st[0] in (0x00, ACK):
                        raw_st = raw_st[1:]
                    if len(raw_st) >= 16:
                        break
            return (len(raw_st) >= 16 and raw_st != bytes([NAK])), raw_st.hex(" ")
        except EpsonTransportError:
            return False, ""
        finally:
            try:
                if self.transport.is_open:
                    self.transport.set_timeouts(orig_r, orig_w, 2)
            except Exception:
                pass

    def recover_stuck_session(self, cancel_event: Optional[threading.Event] = None) -> bool:
        """Recover an Epson V700/V850 stuck mid-FS-G via pre-drain, CAN/ESC @, handle reopen, and last-resort reset_pipe."""
        try:
            self._ensure_open()
        except EpsonTransportError:
            return False

        orig_read = int(getattr(self.transport, "_read_timeout_s", 90))
        orig_write = int(getattr(self.transport, "_write_timeout_s", 15))
        drained_all: list[bytes] = []
        stage_errors: list[str] = []
        stage = "can"
        fsf_hex = ""
        recovered = False

        def _fmt_err(err: EpsonTransportError) -> str:
            if err.winerror is not None:
                return f"winerror={err.winerror}"
            if err.errno is not None:
                return f"errno={err.errno}"
            return str(err)[:48]

        try:
            # Stage 0: Best-effort Bulk-IN pre-drain (up to 1 MiB) before sending CAN so any
            # unread FS G block clears the scanner's Bulk-IN FIFO and unblocks Bulk-OUT.
            self.transport.set_timeouts(1, 2, 2)
            try:
                d_pre0 = self._drain_short_reply(max_chunks=16)
                if d_pre0:
                    drained_all.append(d_pre0)
            except EpsonTransportError as exc:
                stage_errors.append(f"stage0:{_fmt_err(exc)}")

            if not self.transport.is_open:
                self.open()
            self.transport.set_timeouts(2, 2, 2)

            # Stage 1: Non-destructive CAN (0x18) + drain (no pipe reset yet to preserve USB toggle sync)
            try:
                self.transport.write(bytes([CAN]))
                d1 = self._drain_short_reply(max_chunks=16)
                if d1:
                    drained_all.append(d1)
                self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                recovered, fsf_hex = self._probe_fs_status_ok()
                if not recovered and fsf_hex and fsf_hex != "15":
                    # Scanner replied with a stale/short byte (e.g., leftover 0x00 block_err or 0x06 ACK).
                    if self.transport.is_open:
                        d1b = self._drain_short_reply(max_chunks=4)
                        if d1b:
                            drained_all.append(d1b)
                    self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                    recovered, fsf_hex = self._probe_fs_status_ok()
                if not recovered and fsf_hex:
                    # Persistent NAK or stale/short reply after CAN: try ESC @ soft reset.
                    stage = "esc_reset"
                    if not self.transport.is_open:
                        self.open()
                        self.transport.set_timeouts(2, 2, 2)
                    self.transport.write(CMD_ESC_RESET)
                    d_rst = self._drain_short_reply(max_chunks=4)
                    if d_rst:
                        drained_all.append(d_rst)
                    self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                    recovered, fsf_hex = self._probe_fs_status_ok()
                if not recovered and fsf_hex:
                    stage_errors.append(f"stage1:fsf={fsf_hex[:16]}")
            except EpsonTransportError as exc:
                stage_errors.append(f"stage1:{_fmt_err(exc)}")
                recovered = False

            # Stage 2: Non-destructive full USB handle close() -> settle delay -> reopen() + FS F re-probe
            # (Tried before IOCTL_RESET_PIPE so DATA0/DATA1 USB toggles stay synced whenever possible.)
            if not recovered:
                stage = "reopen_handle"
                try:
                    self._identity = None
                    self._status = None
                    summary = self.transport.reopen(
                        delay_s=self.REOPEN_RECOVERY_DELAY_S,
                        cancel_event=cancel_event,
                    )
                    if summary.product_code in EPSON_PROFILES:
                        self.profile = EPSON_PROFILES[summary.product_code]
                    self.transport.set_timeouts(2, 2, 2)
                    d3 = self._drain_short_reply(max_chunks=8)
                    if d3:
                        drained_all.append(d3)
                    recovered, fsf_hex = self._probe_fs_status_ok()
                    if not recovered:
                        if not self.transport.is_open:
                            self.open()
                            self.transport.set_timeouts(2, 2, 2)
                        self.transport.write(bytes([CAN]))
                        d4 = self._drain_short_reply(max_chunks=8)
                        if d4:
                            drained_all.append(d4)
                        self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                        recovered, fsf_hex = self._probe_fs_status_ok()
                    if not recovered and not any(e.startswith("stage2:") for e in stage_errors):
                        stage_errors.append(
                            f"stage2:fsf={fsf_hex[:16]}" if fsf_hex else "stage2:probe_timeout"
                        )
                except EpsonTransportError as exc:
                    stage_errors.append(f"stage2:{_fmt_err(exc)}")
                    recovered = False

            # Stage 3: Last-resort reset_pipe -> CAN immediately (avoid closing handle on empty-FIFO
            # read timeout before CAN) -> drain -> FS F -> (fallback ESC @ -> FS F)
            if not recovered:
                stage = "reset_pipe_can"
                try:
                    if not self.transport.is_open:
                        self.open()
                        self.transport.set_timeouts(2, 2, 2)
                    self.transport.reset_pipe()
                    self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                    self.transport.write(bytes([CAN]))
                    d2 = self._drain_short_reply(max_chunks=16)
                    if d2:
                        drained_all.append(d2)
                    self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                    recovered, fsf_hex = self._probe_fs_status_ok()
                    if not recovered and self.transport.is_open:
                        self.transport.write(CMD_ESC_RESET)
                        d_rst3 = self._drain_short_reply(max_chunks=4)
                        if d_rst3:
                            drained_all.append(d_rst3)
                        self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                        recovered, fsf_hex = self._probe_fs_status_ok()
                except EpsonTransportError as exc:
                    stage_errors.append(f"stage3:{_fmt_err(exc)}")
                    recovered = False

            # Stage 3b: libusb-only low-level USB device reset when soft handle reopen still fails
            if not recovered:
                try:
                    if self.transport.reset_device():
                        stage = "usb_device_reset"
                        self._identity = None
                        self._status = None
                        self._settle_delay(self.REOPEN_RECOVERY_DELAY_S, cancel_event)
                        summary = None
                        max_attempts = max(1, int(self.DEVICE_RESET_REOPEN_ATTEMPTS))
                        for retry_idx in range(max_attempts):
                            try:
                                summary = self.open()
                                break
                            except EpsonTransportError:
                                if retry_idx < max_attempts - 1:
                                    self._settle_delay(self.DEVICE_RESET_REOPEN_RETRY_DELAY_S, cancel_event)
                                else:
                                    raise
                        assert summary is not None
                        if summary.product_code in EPSON_PROFILES:
                            self.profile = EPSON_PROFILES[summary.product_code]
                        self.transport.set_timeouts(2, 2, 2)
                        d5 = self._drain_short_reply(max_chunks=8)
                        if d5:
                            drained_all.append(d5)
                        recovered, fsf_hex = self._probe_fs_status_ok()
                        if not recovered and self.transport.is_open:
                            self.transport.write(bytes([CAN]))
                            d6 = self._drain_short_reply(max_chunks=8)
                            if d6:
                                drained_all.append(d6)
                            self._settle_delay(self.RECOVERY_STEP_SETTLE_S, cancel_event)
                            recovered, fsf_hex = self._probe_fs_status_ok()
                except EpsonTransportError as exc:
                    stage_errors.append(f"stage3b:{_fmt_err(exc)}")
                    recovered = False

            drained_bytes = b"".join(drained_all)
            append_scan_debug_log(
                "epson_can_session_recovery",
                {
                    "stage": stage,
                    "drained_len": len(drained_bytes),
                    "drained_hex": drained_bytes[:32].hex(" "),
                    "fsf_hex": fsf_hex,
                    "stage_errors": stage_errors,
                    "recovered": recovered,
                },
            )
            if not recovered:
                self.close()
            return recovered
        finally:
            try:
                if self.transport.is_open:
                    self.transport.set_timeouts(orig_read, orig_write)
            except Exception:
                pass

    def _exchange_with_session_recovery(self, op_name: str, cmd: bytes, read_len: int) -> bytes:
        """Run FS I / FS F with automatic stale-handle reconnect, CAN recovery, and clear wedged-USB errors."""
        def _exchange() -> bytes:
            self._ensure_open()
            return self.transport.exchange(cmd, read_len, exact=False)

        raw: Optional[bytes] = None
        last_exc: Optional[EpsonTransportError] = None
        try:
            raw = _exchange()
        except EpsonTransportError as exc:
            last_exc = exc
            if exc.is_disconnected and not (exc.is_aborted or exc.is_timeout):
                # Re-discover \\.\usbscanN once on clean disconnect/renumber
                self.close()
                append_scan_debug_log(
                    "epson_usb_auto_recover",
                    {"op": op_name, "winerror": exc.winerror, "errno": exc.errno, "error": str(exc)},
                )
                self._settle_delay(self.RECONNECT_SETTLE_S)
                self.open()
                try:
                    raw = _exchange()
                    last_exc = None
                except EpsonTransportError as retry_exc:
                    last_exc = retry_exc
            if last_exc is not None and (last_exc.is_aborted or last_exc.is_timeout):
                append_scan_debug_log(
                    "epson_usb_auto_recover",
                    {"op": op_name, "winerror": last_exc.winerror, "errno": last_exc.errno, "error": str(last_exc)},
                )
                if self.recover_stuck_session():
                    self._settle_delay(self.POST_RECOVERY_RETRY_SETTLE_S)
                    try:
                        raw = _exchange()
                        last_exc = None
                    except EpsonTransportError as retry_exc:
                        last_exc = retry_exc
                if last_exc is not None:
                    self.close()
                    if last_exc.winerror is not None:
                        err_tag = f" (WinError={last_exc.winerror})"
                    elif last_exc.errno is not None:
                        err_tag = f" (Errno={last_exc.errno})"
                    else:
                        err_tag = ""
                    raise EpsonTransportError(
                        f"스캐너 USB 펌웨어가 응답하지 않습니다. 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요.{err_tag}",
                        winerror=last_exc.winerror,
                        errno=last_exc.errno,
                        disconnected=last_exc.is_disconnected,
                        aborted=last_exc.is_aborted,
                        timeout=last_exc.is_timeout,
                    ) from last_exc
            elif last_exc is not None:
                if last_exc.needs_reopen:
                    self.close()
                raise last_exc

        assert raw is not None
        if raw == bytes([NAK]) or len(raw) < 16:
            if self.recover_stuck_session():
                self._settle_delay(self.POST_RECOVERY_RETRY_SETTLE_S)
            try:
                raw = _exchange()
            except EpsonTransportError as exc:
                self.close()
                if exc.winerror is not None:
                    err_tag = f" (WinError={exc.winerror})"
                elif exc.errno is not None:
                    err_tag = f" (Errno={exc.errno})"
                else:
                    err_tag = ""
                raise EpsonTransportError(
                    f"스캐너 USB 펌웨어가 응답하지 않습니다. 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요.{err_tag}",
                    winerror=exc.winerror,
                    errno=exc.errno,
                    disconnected=exc.is_disconnected,
                    aborted=exc.is_aborted,
                    timeout=exc.is_timeout,
                ) from exc
        if raw == bytes([NAK]) or len(raw) < 16:
            self.close()
            raise EpsonTransportError(
                f"ESC/I-2 {op_name} 응답 비정상(len={len(raw)}, hex={raw.hex(' ')}) — "
                "스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요."
            )
        return raw

    def query_identity(self) -> EpsonIdentity:
        raw = self._exchange_with_session_recovery("FS I", CMD_FS_IDENTITY, 80)
        ident = parse_fs_identity(raw)
        self._identity = ident
        if any(tag in ident.model_name for tag in ("V800", "V850", "GT-X980")):
            self.profile = EPSON_PROFILES["V850"]
        elif any(tag in ident.model_name for tag in ("V700", "V750", "GT-X900")):
            self.profile = EPSON_PROFILES["V700"]
        return ident

    def query_status(self) -> EpsonStatus:
        raw = self._exchange_with_session_recovery("FS F", CMD_FS_STATUS, 32)
        st = parse_fs_status(raw)
        self._status = st
        return st

    def area_bounds_mm(self, option_unit: str = "tpu") -> tuple[float, float]:
        opt = str(option_unit or "tpu").strip().lower()
        ident = self._identity
        if ident is not None and ident.optical_dpi > 0:
            if opt == "flatbed" and ident.max_flatbed_w_px > 0 and ident.max_flatbed_h_px > 0:
                return (
                    round(ident.max_flatbed_w_px * 25.4 / ident.optical_dpi, 2),
                    round(ident.max_flatbed_h_px * 25.4 / ident.optical_dpi, 2),
                )
            if opt == "tpu2" and ident.max_tpu2_w_px > 0 and ident.max_tpu2_h_px > 0:
                return (
                    round(ident.max_tpu2_w_px * 25.4 / ident.optical_dpi, 2),
                    round(ident.max_tpu2_h_px * 25.4 / ident.optical_dpi, 2),
                )
        return super().area_bounds_mm(opt)

    def _query_status_nondestructive(self) -> tuple[Optional[EpsonStatus], str, Optional[int]]:
        """Poll FS F with short timeout without invoking CAN or reset_pipe on transient NAK/timeout."""
        self._ensure_open()
        orig_read = int(getattr(self.transport, "_read_timeout_s", 120))
        orig_write = int(getattr(self.transport, "_write_timeout_s", 15))
        try:
            self._set_transport_timeouts(
                min(orig_read, self.WARMUP_POLL_READ_TIMEOUT_S),
                min(orig_write, self.WARMUP_POLL_WRITE_TIMEOUT_S),
                3,
            )
            raw = self.transport.exchange(CMD_FS_STATUS, 32, exact=False)
            stray_ack = raw == bytes([ACK])
            if stray_ack:
                raw = b""
            if (stray_ack or 0 < len(raw) < 16) and raw != bytes([NAK]):
                self._set_transport_timeouts(2, 2, 2)
                for _ in range(2):
                    try:
                        part = self.transport.read(16 - len(raw), exact=False)
                    except EpsonTransportError as exc:
                        if exc.is_disconnected and not (exc.is_timeout or exc.is_aborted):
                            raise
                        if exc.winerror is not None:
                            reason = f"transient_err:winerror={exc.winerror}"
                        elif exc.errno is not None:
                            reason = f"transient_err:errno={exc.errno}"
                        else:
                            reason = "transient_err:timeout"
                        return None, reason, exc.winerror
                    if not part:
                        break
                    raw += part
                    if len(raw) > 16 and raw[0] == ACK:
                        raw = raw[1:]
                    if len(raw) >= 16:
                        break
                if len(raw) < 16:
                    try:
                        self._set_transport_timeouts(1, 2, 2)
                        self._drain_short_reply(max_chunks=2)
                    except EpsonTransportError:
                        pass
        except EpsonTransportError as exc:
            if exc.is_disconnected and not (exc.is_timeout or exc.is_aborted):
                raise
            if exc.winerror is not None:
                reason = f"transient_err:winerror={exc.winerror}"
            elif exc.errno is not None:
                reason = f"transient_err:errno={exc.errno}"
            else:
                reason = "transient_err:timeout"
            return None, reason, exc.winerror
        finally:
            try:
                if self.transport.is_open:
                    self._set_transport_timeouts(orig_read, orig_write)
                else:
                    if hasattr(self.transport, "_read_timeout_s"):
                        self.transport._read_timeout_s = orig_read
                    if hasattr(self.transport, "_write_timeout_s"):
                        self.transport._write_timeout_s = orig_write
            except Exception:
                pass
        if len(raw) > 16 and raw[0] == ACK:
            raw = raw[1:]
        if len(raw) >= 16 and raw != bytes([NAK]):
            st = parse_fs_status(raw)
            self._status = st
            return st, "", None
        return None, f"short_or_nak:{raw.hex(' ')}", None

    def wait_until_warm(
        self,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        timeout_s: float = 90.0,
        poll_interval_s: float = 3.0,
        initial_delay: bool = False,
    ) -> EpsonStatus:
        """Poll FS F until the scanner's lamp warm-up finishes or raises on fatal error/timeout."""
        t0 = time.monotonic()
        if initial_delay and poll_interval_s > 0.0:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 예열 대기가 중단되었습니다.")
            if progress_cb is not None:
                progress_cb(0.0, "Epson 램프 예열 중... (0s)")
            self._settle_delay(poll_interval_s, cancel_event)
        consecutive_transient = 0
        consecutive_io_errors = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 예열 대기가 중단되었습니다.")
            st, transient_reason, transient_winerror = self._query_status_nondestructive()
            if st is None:
                consecutive_transient += 1
                if transient_winerror is not None or transient_reason.startswith("transient_err:"):
                    consecutive_io_errors += 1
                else:
                    consecutive_io_errors = 0
                elapsed = time.monotonic() - t0
                append_scan_debug_log(
                    "epson_warmup_poll_transient",
                    {
                        "reason": transient_reason,
                        "consecutive": consecutive_transient,
                        "io_errors": consecutive_io_errors,
                        "elapsed_s": round(elapsed, 3),
                    },
                )
                if (
                    elapsed > timeout_s
                    or consecutive_transient >= 10
                    or consecutive_io_errors >= self.WARMUP_MAX_CONSECUTIVE_IO_ERRORS
                ):
                    raise EpsonTransportError(
                        f"Epson 램프 예열 상태 조회 실패({transient_reason}, {elapsed:.0f}s)",
                        winerror=transient_winerror,
                        timeout=(
                            transient_winerror == 121
                            or transient_winerror is None
                            or "errno=60" in transient_reason
                            or "errno=110" in transient_reason
                        ),
                        aborted=(
                            transient_winerror == 995
                            or "errno=84" in transient_reason
                            or "errno=75" in transient_reason
                            or "errno=32" in transient_reason
                        ),
                    )
                if cancel_event is not None:
                    cancel_event.wait(poll_interval_s)
                else:
                    time.sleep(poll_interval_s)
                continue
            consecutive_transient = 0
            consecutive_io_errors = 0
            if st.fatal_error:
                raise EpsonTransportError(f"Epson 예열 중 하드웨어 오류(FS F={st.raw.hex(' ')})")
            if not st.warming_up:
                self._settle_delay(min(0.4, max(0.0, poll_interval_s)), cancel_event)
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
            dev_summary = self._ensure_open(verify=True)
        except EpsonTransportError as exc:
            self.close()
            raise EpsonTransportError(
                f"{exc}\n\n"
                "[Epson V-Series 드라이버 안내]\n"
                "• Windows: Epson Perfection V700/V850 공식 USB 드라이버(usbscan.sys)가 설치되어 있고 스캐너 전원이 켜져 있는지 확인하세요.\n"
                "• macOS: Homebrew libusb(brew install libusb) 및 pyusb 환경에서 Epson USB 연결을 확인하세요.",
                winerror=exc.winerror,
                disconnected=exc.is_disconnected,
                aborted=exc.is_aborted,
                timeout=exc.is_timeout,
            ) from exc

        orig_read = int(getattr(self.transport, "_read_timeout_s", 90))
        orig_write = int(getattr(self.transport, "_write_timeout_s", 15))
        try:
            self.transport.set_timeouts(self.DIAGNOSTICS_READ_TIMEOUT_S, self.DIAGNOSTICS_WRITE_TIMEOUT_S, 5)
            ident = self.query_identity()
            status = self.query_status()
        finally:
            try:
                if self.transport.is_open:
                    self.transport.set_timeouts(orig_read, orig_write)
            except Exception:
                pass
        if self.transport.summary is not None:
            dev_summary = self.transport.summary

        def _hw_area(w_px: int, h_px: int, fallback: tuple[float, float]) -> tuple[float, float]:
            if ident.optical_dpi > 0 and w_px > 0 and h_px > 0:
                return (
                    round(w_px * 25.4 / ident.optical_dpi, 2),
                    round(h_px * 25.4 / ident.optical_dpi, 2),
                )
            return fallback

        tpu_area = _hw_area(ident.max_tpu_w_px, ident.max_tpu_h_px, (149.86, 246.38))
        tpu2_area = _hw_area(ident.max_tpu2_w_px, ident.max_tpu2_h_px, (203.2, 254.0))
        fb_area = _hw_area(ident.max_flatbed_w_px, ident.max_flatbed_h_px, (215.9, 297.18))
        optics = resolve_option_unit_optics("tpu" if status.tpu_installed else "flatbed")

        append_scan_debug_log(
            "epson_collect_diagnostics",
            {
                "app_version": __version__,
                "platform": sys.platform,
                "transport": type(self.transport).__name__,
                "device_path": dev_summary.device_path,
                "model": ident.model_name or dev_summary.model_name,
                "optical_dpi": ident.optical_dpi,
                "tpu_installed": status.tpu_installed,
                "tpu2_installed": status.tpu2_installed,
                "tpu_cover_open": status.tpu_cover_open,
                "warming_up": status.warming_up,
                "active_lens": optics.active_lens,
                "focus_plane_mm": optics.focus_plane_mm,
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
            tpu2_installed=status.tpu2_installed,
            option_unit=optics.option_unit,
            active_lens=optics.active_lens,
            focus_plane_mm=optics.focus_plane_mm,
            tpu_area_mm=tpu_area,
            tpu2_area_mm=tpu2_area,
            flatbed_area_mm=fb_area,
        )

    def enable_infrared(self) -> bool:
        """Send the ESC/I-2 FS S + ESC # 32-byte XOR unlock handshake required for V700/V850 IR lamp."""
        self.transport.write(CMD_FS_GET_PARAMS)
        cur_params = self.transport.read(64, exact=True)
        payload = build_ir_unlock_payload(cur_params)

        self.transport.write(CMD_ESC_ENABLE_IR)
        ack1 = self.transport.read(1, exact=True)
        if len(ack1) != 1 or ack1[0] != ACK:
            append_scan_debug_log(
                "epson_enable_infrared",
                {"ok": False, "stage": "cmd", "reply": ack1.hex()},
            )
            if not ack1:
                raise EpsonTransportError("ESC/I-2 IR 활성화(ESC #) 응답 없음", disconnected=True)
            return False

        self.transport.write(payload)
        ack2 = self.transport.read(1, exact=True)
        if len(ack2) != 1 or ack2[0] != ACK:
            append_scan_debug_log(
                "epson_enable_infrared",
                {"ok": False, "stage": "payload", "reply": ack2.hex()},
            )
            if not ack2:
                raise EpsonTransportError("ESC/I-2 IR 활성화 페이로드 응답 없음", disconnected=True)
            return False

        append_scan_debug_log(
            "epson_enable_infrared",
            {"ok": True, "fs_s_head": cur_params[:8].hex(" ")},
        )
        return True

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
    ) -> bytes | bytearray:
        for pass_attempt in range(2):
            try:
                return self._run_esci2_pass_once(
                    x_px=x_px,
                    y_px=y_px,
                    w_px=w_px,
                    h_px=h_px,
                    dpi=dpi,
                    color_mode=color_mode,
                    film_type=film_type,
                    cancel_event=cancel_event,
                    progress_cb=progress_cb,
                    label=label,
                    option_unit=option_unit,
                )
            except EpsonTransportError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.") from exc
                if pass_attempt == 0 and (exc.is_timeout or exc.is_aborted or exc.needs_reopen):
                    recovered = (
                        self.recover_stuck_session(cancel_event=cancel_event)
                        if cancel_event is not None
                        else self.recover_stuck_session()
                    )
                    append_scan_debug_log(
                        "epson_fsg_auto_retry",
                        {"label": label, "winerror": exc.winerror, "errno": exc.errno, "recovered": recovered},
                    )
                    if recovered:
                        if progress_cb is not None:
                            progress_cb(0.0, f"{label} (USB 복구 후 재시도 중...)")
                        self._settle_delay(self.POST_RECOVERY_RETRY_SETTLE_S, cancel_event)
                        continue
                    if exc.needs_reopen:
                        self.close()
                    if "전원을 껐다 켠" not in str(exc):
                        raise EpsonTransportError(
                            f"{exc}\n"
                            "스캐너 USB 통신이 복구되지 않았습니다. 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요. "
                            "(Windows: USB 허브·전면 포트 대신 메인보드 후면 직결 및 'USB 선택적 절전 모드' 해제 권장)",
                            winerror=exc.winerror,
                            errno=exc.errno,
                            disconnected=exc.is_disconnected,
                            aborted=exc.is_aborted,
                            timeout=exc.is_timeout,
                        ) from exc
                if exc.needs_reopen:
                    self.close()
                raise
        raise EpsonTransportError(f"ESC/I-2 스캔 재시도 실패: {label}")

    def _resync_after_desync_header(self, cancel_event: Optional[threading.Event] = None) -> None:
        """Drain stale Bulk-IN bytes, send non-destructive CAN (0x18), and settle after a desynced FS G header."""
        orig_r = int(getattr(self.transport, "_read_timeout_s", 90))
        orig_w = int(getattr(self.transport, "_write_timeout_s", 15))
        try:
            if self.transport.is_open:
                self.transport.set_timeouts(2, 2, 2)
                try:
                    self._drain_short_reply(max_chunks=4)
                except EpsonTransportError:
                    pass
            if self.transport.is_open:
                try:
                    self.transport.write(bytes([CAN]))
                    self._drain_short_reply(max_chunks=4)
                except EpsonTransportError:
                    pass
        finally:
            try:
                if self.transport.is_open:
                    self.transport.set_timeouts(orig_r, orig_w)
            except Exception:
                pass
        self._settle_delay(self.REOPEN_RECOVERY_DELAY_S, cancel_event)

    def _run_esci2_pass_once(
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
    ) -> bytes | bytearray:
        self._ensure_open(verify=True)
        if color_mode == "rgb" and self._last_ir_finished_mono is not None:
            rem = self.POST_IR_COOLDOWN_DELAY_S - (time.monotonic() - self._last_ir_finished_mono)
            if rem > 0.0:
                if progress_cb is not None:
                    progress_cb(0.0, "이전 IR 패스 후 스캐너 안정화 대기 중...")
                self._settle_delay(rem, cancel_event)
            self._last_ir_finished_mono = None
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
            block_lines=254 if color_mode == "ir" else 32,
        )
        channels = 3 if color_mode == "rgb" else 1
        expected_bytes = int(w_px) * int(h_px) * channels * 2

        orig_read = int(getattr(self.transport, "_read_timeout_s", 120))
        orig_write = int(getattr(self.transport, "_write_timeout_s", 15))
        hs_read = max(1, min(orig_read, self.HANDSHAKE_READ_TIMEOUT_S))
        hs_write = max(1, min(orig_write, self.HANDSHAKE_WRITE_TIMEOUT_S))

        hdr: Optional[object] = None
        hdr_raw = b""
        recovered_handshake = False
        recovered_nak = False
        attempt = 0
        while attempt < 4:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")

            hs_step = "init"
            t_hs0 = time.monotonic()
            t_unlock_s: Optional[float] = None
            t_fsw_s: Optional[float] = None
            t_params_s: Optional[float] = None
            t_fsg_s: Optional[float] = None
            try:
                self._set_transport_timeouts(hs_read, hs_write, 5)
                if color_mode == "ir":
                    self._settle_delay(self.IR_MODE_PRE_UNLOCK_DELAY_S, cancel_event)
                    hs_step = "ir_unlock"
                    t_step = time.monotonic()
                    self.enable_infrared()
                    t_unlock_s = round(time.monotonic() - t_step, 3)
                    self._settle_delay(self.IR_MODE_POST_UNLOCK_DELAY_S, cancel_event)

                hs_step = "fs_w"
                t_step = time.monotonic()
                self.transport.write(CMD_FS_SET_PARAMS)
                ack = self.transport.read(1, exact=True)
                t_fsw_s = round(time.monotonic() - t_step, 3)
                if len(ack) == 1 and ack[0] == NAK and not recovered_nak:
                    recovered_nak = True
                    # Send non-destructive CAN + brief settle (avoid reset_pipe on simple NAK after warmup).
                    try:
                        self.transport.write(bytes([CAN]))
                        self._drain_short_reply(max_chunks=4)
                    except EpsonTransportError:
                        pass
                    self._settle_delay(0.5, cancel_event)
                    continue
                if len(ack) != 1 or ack[0] != ACK:
                    raise EpsonTransportError(
                        f"ESC/I-2 FS W 명령 거부(reply={ack.hex()}): {label}",
                        disconnected=(not ack),
                    )

                hs_step = "fs_w_params"
                t_step = time.monotonic()
                self.transport.write(params)
                ack2 = self.transport.read(1, exact=True)
                t_params_s = round(time.monotonic() - t_step, 3)
                if len(ack2) != 1 or ack2[0] != ACK:
                    raise EpsonTransportError(
                        f"ESC/I-2 스캔 파라미터 거부(reply={ack2.hex()}): {label}",
                        disconnected=(not ack2),
                    )

                hs_step = "fs_g"
                t_step = time.monotonic()
                self.transport.write(CMD_FS_SCAN)
                hdr_raw = self.transport.read(FS_G_HEADER_LEN, exact=False)
                t_fsg_s = round(time.monotonic() - t_step, 3)
                if color_mode == "ir":
                    append_scan_debug_log(
                        "epson_ir_handshake_steps",
                        {
                            "label": label,
                            "attempt": attempt,
                            "t_unlock_s": t_unlock_s,
                            "t_fsw_s": t_fsw_s,
                            "t_params_s": t_params_s,
                            "t_fsg_s": t_fsg_s,
                            "hdr_len": len(hdr_raw),
                            "hdr_hex": hdr_raw.hex(" "),
                            "hs_timeout_s": hs_read,
                        },
                    )
                if not hdr_raw:
                    raise EpsonTransportError(f"ESC/I-2 FS G 응답 없음: {label}", disconnected=True)
                if hdr_raw[0] == NAK:
                    raise EpsonTransportError(f"ESC/I-2 FS G 명령 거부(NAK): {label}")
            except EpsonTransportError as exc:
                append_scan_debug_log(
                    "epson_pass_handshake_error",
                    {
                        "label": label,
                        "color_mode": color_mode,
                        "attempt": attempt,
                        "step": hs_step,
                        "elapsed_s": round(time.monotonic() - t_hs0, 3),
                        "winerror": exc.winerror,
                        "errno": exc.errno,
                        "timeout": exc.is_timeout,
                        "error": str(exc),
                    },
                )
                if exc.is_disconnected:
                    self.close()
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.") from exc
                if exc.is_disconnected and not (exc.is_timeout or exc.is_aborted) and not recovered_handshake:
                    recovered_handshake = True
                    append_scan_debug_log(
                        "epson_usb_auto_recover",
                        {"op": "esci2_handshake", "label": label, "winerror": exc.winerror, "error": str(exc)},
                    )
                    self._settle_delay(self.RECONNECT_SETTLE_S, cancel_event)
                    self.open()
                    continue
                raise
            finally:
                try:
                    if self.transport.is_open:
                        self._set_transport_timeouts(orig_read, orig_write)
                    else:
                        if hasattr(self.transport, "_read_timeout_s"):
                            self.transport._read_timeout_s = orig_read
                        if hasattr(self.transport, "_write_timeout_s"):
                            self.transport._write_timeout_s = orig_write
                except Exception:
                    pass

            if len(hdr_raw) < FS_G_HEADER_LEN:
                append_scan_debug_log(
                    "epson_fsg_desync_header_retry",
                    {
                        "label": label,
                        "color_mode": color_mode,
                        "attempt": attempt,
                        "hex": hdr_raw.hex(" "),
                        "total_bytes": 0,
                        "expected_bytes": expected_bytes,
                        "reason": f"short_header_{len(hdr_raw)}B",
                    },
                )
                if attempt < 3:
                    if progress_cb is not None:
                        progress_cb(0.0, f"{label} (응답 동기화 재시도 중...)")
                    self._resync_after_desync_header(cancel_event=cancel_event)
                    attempt += 1
                    continue
                raise EpsonTransportError(
                    f"ESC/I-2 FS G 짧은 응답 동기화 실패(len={len(hdr_raw)}, hex={hdr_raw.hex(' ')}): {label}"
                )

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
                append_scan_debug_log(
                    "epson_fsg_desync_header_retry",
                    {
                        "label": label,
                        "color_mode": color_mode,
                        "attempt": attempt,
                        "hex": hdr_raw.hex(" "),
                        "total_bytes": hdr.total_bytes,
                        "expected_bytes": expected_bytes,
                        "reason": f"bad_stx_0x{hdr.stx:02x}",
                    },
                )
                if attempt < 3:
                    if progress_cb is not None:
                        progress_cb(0.0, f"{label} (응답 동기화 재시도 중...)")
                    self._resync_after_desync_header(cancel_event=cancel_event)
                    attempt += 1
                    continue
                raise EpsonTransportError(
                    f"ESC/I-2 FS G 잘못된 블록 헤더(STX=0x{hdr.stx:02x}, hex={hdr_raw.hex(' ')}): {label}"
                )
            if hdr.is_empty_error:
                trailing = self.transport.flush_rx_buffer()
                if trailing:
                    append_scan_debug_log(
                        "epson_fsg_trailing_bytes_flushed",
                        {"label": label, "status": hdr.status, "trailing_hex": trailing.hex(" ")},
                    )
                self._settle_delay(self.STATUS_146_PRE_PROBE_SETTLE_S, cancel_event)
                st, transient_reason, _ = self._query_status_nondestructive()
                if st is None and hdr.status == 146:
                    append_scan_debug_log(
                        "epson_warmup_poll_transient",
                        {"reason": transient_reason, "consecutive": 1, "elapsed_s": 0.0},
                    )
                    self._settle_delay(min(1.0, self.STATUS_146_RETRY_DELAY_S), cancel_event)
                    st, _, _ = self._query_status_nondestructive()
                if st is None:
                    st = self.query_status()
                if st.warming_up:
                    append_scan_debug_log(
                        "epson_fsg_warmup_wait",
                        {"label": label, "attempt": attempt, "status": hdr.status, "hex": hdr_raw.hex(" ")},
                    )
                    if attempt >= 3:
                        raise EpsonTransportError(f"Epson 램프 예열 재시도 초과(status=0x{hdr.status:02x}): {label}")
                    self.wait_until_warm(
                        cancel_event=cancel_event,
                        progress_cb=progress_cb,
                        initial_delay=True,
                    )
                    if color_mode == "ir" and hdr.status == 146:
                        retry_delay = max(self.STATUS_146_RETRY_DELAY_S, self.IR_STATUS_146_RETRY_DELAY_S)
                        self._settle_delay(retry_delay, cancel_event)
                    attempt += 1
                    continue
                if hdr.status == 146 and not st.fatal_error:
                    append_scan_debug_log(
                        "epson_fsg_status146_retry",
                        {
                            "label": label,
                            "color_mode": color_mode,
                            "attempt": attempt,
                            "status": hdr.status,
                            "hex": hdr_raw.hex(" "),
                            "fs_f": st.raw.hex(" "),
                        },
                    )
                    if attempt < 3:
                        if progress_cb is not None:
                            progress_cb(0.0, f"{label} (스캐너 준비 대기 중...)")
                        retry_delay = max(self.STATUS_146_RETRY_DELAY_S, self.IR_STATUS_146_RETRY_DELAY_S)
                        self._settle_delay(retry_delay, cancel_event)
                        attempt += 1
                        continue
                raise EpsonTransportError(
                    f"ESC/I-2 스캔 시작 오류(FS G status=0x{hdr.status:02x}, FS F={st.raw.hex(' ')}): {label}"
                )
            if hdr.fatal_error:
                raise EpsonTransportError(
                    f"ESC/I-2 스캔 중 하드웨어 오류(status=0x{hdr.status:02x}, hex={hdr_raw.hex(' ')}): {label}"
                )
            is_desync_hdr = (
                hdr.total_bytes < expected_bytes
                or (hdr.block_size == 0 and hdr.block_count == 0 and hdr.last_block_size != expected_bytes)
                or hdr_raw[10:14] == b"\x02\x12\x01\x00"
            )
            if is_desync_hdr:
                append_scan_debug_log(
                    "epson_fsg_desync_header_retry",
                    {
                        "label": label,
                        "color_mode": color_mode,
                        "attempt": attempt,
                        "hex": hdr_raw.hex(" "),
                        "total_bytes": hdr.total_bytes,
                        "expected_bytes": expected_bytes,
                        "reason": "total_bytes_mismatch_or_can_echo",
                    },
                )
                if attempt < 3:
                    if progress_cb is not None:
                        progress_cb(0.0, f"{label} (헤더 동기화 재시도 중...)")
                    self._resync_after_desync_header(cancel_event=cancel_event)
                    attempt += 1
                    continue
                raise EpsonTransportError(
                    f"ESC/I-2 FS G 비정상 헤더(total={hdr.total_bytes} < expected={expected_bytes}, hex={hdr_raw.hex(' ')}): {label}"
                )
            break

        assert hdr is not None
        total_blocks = hdr.total_blocks
        total_bytes = max(1, hdr.total_bytes)
        bytes_per_line = int(w_px) * channels * 2
        _sum = getattr(self.transport, "summary", None)
        pkt_size = max(
            64,
            int(
                getattr(self.transport, "_max_packet_size", None)
                or (getattr(_sum, "max_packet_size", 512) if _sum is not None else 512)
                or 512
            ),
        )
        derotated_blocks: list[int] = []
        derotated_short_count = 0
        raw_buf = bytearray(hdr.total_bytes)
        raw_view = memoryview(raw_buf)
        bytes_received = 0
        t_loop0 = time.monotonic()
        cur_bi = 0
        cur_block_size = 0
        cur_block_to_read = 0
        cur_block_remaining = 0
        t_block0 = t_loop0
        blk_read = max(1, min(orig_read, self.BLOCK_READ_TIMEOUT_S))
        try:
            self._set_transport_timeouts(blk_read, orig_write)
            for bi in range(total_blocks):
                cur_bi = bi
                cur_data_len = hdr.block_size if bi < hdr.block_count else hdr.last_block_size
                to_read = cur_data_len + 1
                cur_block_size = cur_data_len
                cur_block_to_read = to_read
                cur_block_remaining = to_read
                t_block0 = time.monotonic()
                block_parts: list[bytes] = []
                remaining = to_read
                cancel_notified = False
                while remaining > 0:
                    # Finish reading the current FS G block (cur_data_len + 1 bytes) before cancelling:
                    # Epson V700 only accepts CAN (0x18) on Bulk-OUT cleanly at block boundaries.
                    if cancel_event is not None and cancel_event.is_set() and not cancel_notified:
                        cancel_notified = True
                        if progress_cb is not None:
                            frac = min(1.0, bytes_received / total_bytes)
                            progress_cb(frac, "스캔 중단 중 (현재 블록 마무리)...")
                    part = self.transport.read(min(FS_G_READ_CHUNK_BYTES, remaining), exact=True)
                    if not part:
                        self.close()
                        raise EpsonTransportError(
                            f"ESC/I-2 블록 데이터 수신 중단(남은 바이트={remaining}): {label}",
                            disconnected=True,
                        )
                    block_parts.append(part)
                    remaining -= len(part)
                    cur_block_remaining = remaining
                block_raw = b"".join(block_parts)
                if bi > 0 and bytes_received >= bytes_per_line:
                    prev_line = raw_view[bytes_received - bytes_per_line : bytes_received]
                    block_data, block_err, repaired, is_short = repair_esci2_block_packet_rotation(
                        block_raw,
                        cur_data_len,
                        prev_line,
                        bytes_per_line,
                        chunk_size=FS_G_READ_CHUNK_BYTES,
                        packet_size=pkt_size,
                    )
                    if repaired:
                        derotated_blocks.append(bi)
                        if is_short:
                            derotated_short_count += 1
                else:
                    block_data = block_raw[:cur_data_len]
                    block_err = block_raw[-1]

                if cancel_event is not None and cancel_event.is_set():
                    if bi < total_blocks - 1:
                        orig_r = int(getattr(self.transport, "_read_timeout_s", 90))
                        orig_w = int(getattr(self.transport, "_write_timeout_s", 15))
                        drained_can = b""
                        try:
                            self.transport.set_timeouts(3, 3, 3)
                            self.transport.write(bytes([CAN]))
                            drained_can = self._drain_short_reply(max_chunks=4)
                        finally:
                            try:
                                if self.transport.is_open:
                                    self.transport.set_timeouts(orig_r, orig_w)
                            except Exception:
                                pass
                        append_scan_debug_log(
                            "epson_fsg_graceful_cancel",
                            {
                                "label": label,
                                "block_idx": bi,
                                "total_blocks": total_blocks,
                                "drained_hex": drained_can[:16].hex(" "),
                                "is_open": self.transport.is_open,
                            },
                        )
                        time.sleep(self.RECOVERY_STEP_SETTLE_S)
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")

                if block_err != 0:
                    raise EpsonTransportError(f"ESC/I-2 블록 {bi} 오류 코드(0x{block_err:02x}): {label}")

                end_off = bytes_received + cur_data_len
                if end_off <= len(raw_buf):
                    raw_view[bytes_received:end_off] = block_data
                bytes_received = end_off

                if progress_cb is not None:
                    frac = min(1.0, bytes_received / total_bytes)
                    pct = min(100, bytes_received * 100 // total_bytes)
                    progress_cb(frac, f"{label} ({pct}%)")

                if bi < total_blocks - 1:
                    self.transport.write(bytes([ACK]))
        except EpsonTransportError as exc:
            append_scan_debug_log(
                "epson_fsg_read_error",
                {
                    "label": label,
                    "block_idx": cur_bi,
                    "total_blocks": total_blocks,
                    "block_size": cur_block_size,
                    "block_bytes_read": max(0, cur_block_to_read - cur_block_remaining),
                    "block_remaining": cur_block_remaining,
                    "block_elapsed_s": round(time.monotonic() - t_block0, 3),
                    "bytes_received": bytes_received,
                    "total_bytes": total_bytes,
                    "elapsed_s": round(time.monotonic() - t_loop0, 3),
                    "winerror": exc.winerror,
                    "errno": exc.errno,
                    "rx_buf_len": exc.rx_buf_len,
                    "req_size": exc.req_size,
                    "error": str(exc),
                },
            )
            if exc.is_disconnected:
                self.close()
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.") from exc
            raise
        finally:
            raw_view.release()
            try:
                if self.transport.is_open:
                    self._set_transport_timeouts(orig_read, orig_write)
                else:
                    if hasattr(self.transport, "_read_timeout_s"):
                        self.transport._read_timeout_s = orig_read
                    if hasattr(self.transport, "_write_timeout_s"):
                        self.transport._write_timeout_s = orig_write
            except Exception:
                pass

        if derotated_blocks:
            append_scan_debug_log(
                "epson_fsg_packet_derotate",
                {
                    "label": label,
                    "color_mode": color_mode,
                    "derotated_count": len(derotated_blocks),
                    "short_block_count": derotated_short_count,
                    "total_blocks": total_blocks,
                    "chunk_size": FS_G_READ_CHUNK_BYTES,
                    "pkt_size": pkt_size,
                    "sample_blocks": derotated_blocks[:12],
                },
            )
        if color_mode == "ir":
            self._last_ir_finished_mono = time.monotonic()
        return raw_buf

    def _clamp_scan_rect_px(
        self,
        x_px: int,
        y_px: int,
        w_px: int,
        h_px: int,
        dpi: int,
        option_unit: str = "tpu",
    ) -> tuple[int, int, int, int]:
        """Clamp scan window pixels to hardware FS I bounds and keep width even."""
        x0 = max(0, int(x_px))
        y0 = max(0, int(y_px))
        w = max(2, int(w_px) & ~1)
        h = max(1, int(h_px))

        ident = self._identity
        if ident is not None and ident.optical_dpi > 0:
            opt = str(option_unit).strip().lower()
            if opt == "flatbed":
                max_hw_w, max_hw_h = ident.max_flatbed_w_px, ident.max_flatbed_h_px
            elif opt == "tpu2":
                max_hw_w, max_hw_h = ident.max_tpu2_w_px, ident.max_tpu2_h_px
            else:
                max_hw_w, max_hw_h = ident.max_tpu_w_px, ident.max_tpu_h_px

            if max_hw_w > 0 and max_hw_h > 0:
                max_w_dpi = max(2, int(max_hw_w * dpi // ident.optical_dpi) & ~1)
                max_h_dpi = max(1, int(max_hw_h * dpi // ident.optical_dpi))
                x0 = min(x0, max(0, max_w_dpi - 2))
                y0 = min(y0, max(0, max_h_dpi - 1))
                w = max(2, min(w, (max_w_dpi - x0) & ~1))
                h = max(1, min(h, max_h_dpi - y0))
        return x0, y0, w, h

    def scan_overview(
        self,
        dpi: int = 150,
        film_type: str = "color_negative",
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[float, str], None]] = None,
        option_unit: str = "tpu",
    ) -> ScanResult:
        t0 = time.monotonic()
        self._ensure_open(verify=True)
        if self._identity is None:
            self.query_identity()
        optics = resolve_option_unit_optics(option_unit)
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)
        use_dpi = max(100, int(dpi))
        w_px = mm_to_epson_px(area_w_mm, use_dpi)
        h_px = mm_to_epson_px(area_h_mm, use_dpi)
        x_px, y_px, w_px, h_px = self._clamp_scan_rect_px(0, 0, w_px, h_px, use_dpi, optics.option_unit)
        raw_bytes = self._run_esci2_pass(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=use_dpi,
            color_mode="rgb",
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
            label=f"Epson 평판 전체 프리뷰 수신 중 ({use_dpi} DPI)",
            option_unit=optics.option_unit,
        )
        rgb = unpack_epson_16bit_rgb(raw_bytes, w_px, h_px)
        elapsed = time.monotonic() - t0
        append_scan_debug_log(
            "epson_scan_overview",
            {
                "dpi": use_dpi,
                "option_unit": optics.option_unit,
                "active_lens": optics.active_lens,
                "focus_plane_mm": optics.focus_plane_mm,
                "w_px": w_px,
                "h_px": h_px,
                "elapsed_s": round(elapsed, 3),
            },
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
            w_mm=area_w_mm,
            h_mm=area_h_mm,
            elapsed_s=elapsed,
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
        self._ensure_open(verify=True)
        if self._identity is None:
            self.query_identity()

        optics = resolve_option_unit_optics(str(kwargs.get("option_unit", "tpu")))
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)

        try:
            bx, by, bw, bh = validate_scan_window_mm(
                x_mm,
                y_mm,
                w_mm,
                h_mm,
                area_w_mm,
                area_h_mm,
                option_unit=optics.option_unit,
            )
        except ScanCoordinateError as exc:
            append_scan_debug_log(
                "epson_scan_coord_interlock",
                {
                    "stage": "scanner.scan_window",
                    "option_unit": optics.option_unit,
                    "area_w_mm": area_w_mm,
                    "area_h_mm": area_h_mm,
                    "x_mm": x_mm,
                    "y_mm": y_mm,
                    "w_mm": w_mm,
                    "h_mm": h_mm,
                    "dpi": dpi,
                    "error": str(exc),
                },
            )
            raise
        use_dpi = max(100, int(dpi))

        x_px = mm_to_epson_px(bx, use_dpi)
        y_px = mm_to_epson_px(by, use_dpi)
        w_px = mm_to_epson_px(bw, use_dpi)
        h_px = mm_to_epson_px(bh, use_dpi)
        x_px, y_px, w_px, h_px = self._clamp_scan_rect_px(x_px, y_px, w_px, h_px, use_dpi, optics.option_unit)

        is_bw_mono = str(film_type).strip().lower() == "bw_negative"
        scan_color_mode = "gray" if is_bw_mono else "rgb"
        pass_label = (
            f"Epson 16-bit 선형 흑백(1ch) 스캔 ({use_dpi} DPI)"
            if is_bw_mono
            else f"Epson 16-bit 선형 RGB 스캔 ({use_dpi} DPI)"
        )
        run_ir = bool(include_ir) and optics.supports_ir
        rgb_weight = 0.65 if run_ir else 1.0
        rgb_bytes = self._run_esci2_pass(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=use_dpi,
            color_mode=scan_color_mode,
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=(
                (lambda f, m: progress_cb(f * rgb_weight, m)) if progress_cb is not None else None
            ),
            label=pass_label,
            option_unit=optics.option_unit,
        )
        rgb = unpack_epson_16bit_gray(rgb_bytes, w_px, h_px) if is_bw_mono else unpack_epson_16bit_rgb(rgb_bytes, w_px, h_px)

        ir: Optional[np.ndarray] = None
        if run_ir:
            req_ir_dpi = kwargs.get("ir_dpi")
            ir_dpi = max(100, int(req_ir_dpi)) if req_ir_dpi is not None else (1200 if use_dpi >= 2400 else use_dpi)
            if ir_dpi != use_dpi:
                ix_px = mm_to_epson_px(bx, ir_dpi)
                iy_px = mm_to_epson_px(by, ir_dpi)
                iw_px = mm_to_epson_px(bw, ir_dpi)
                ih_px = mm_to_epson_px(bh, ir_dpi)
                ix_px, iy_px, iw_px, ih_px = self._clamp_scan_rect_px(
                    ix_px, iy_px, iw_px, ih_px, ir_dpi, optics.option_unit
                )
            else:
                ix_px, iy_px, iw_px, ih_px = x_px, y_px, w_px, h_px

            ir_bytes = self._run_esci2_pass(
                x_px=ix_px,
                y_px=iy_px,
                w_px=iw_px,
                h_px=ih_px,
                dpi=ir_dpi,
                color_mode="ir",
                film_type=film_type,
                cancel_event=cancel_event,
                progress_cb=(
                    (lambda f, m: progress_cb(rgb_weight + f * (1.0 - rgb_weight), m))
                    if progress_cb is not None
                    else None
                ),
                label=f"Epson 적외선(IR) 먼지 채널 스캔 ({ir_dpi} DPI)",
                option_unit=optics.option_unit,
            )
            ir = unpack_epson_16bit_ir(ir_bytes, iw_px, ih_px)
            if ir.shape != (h_px, w_px):
                import cv2

                ir = cv2.resize(ir, (w_px, h_px), interpolation=cv2.INTER_LINEAR)
            append_scan_debug_log(
                "epson_ir_raw_stats",
                {
                    "dpi": use_dpi,
                    "ir_dpi": ir_dpi,
                    "film_type": film_type,
                    "w_px": w_px,
                    "h_px": h_px,
                    "stats": compute_raw_ir_stats(ir),
                },
            )

        elapsed = time.monotonic() - t0
        append_scan_debug_log(
            "epson_scan_window",
            {
                "dpi": use_dpi,
                "option_unit": optics.option_unit,
                "active_lens": optics.active_lens,
                "focus_plane_mm": optics.focus_plane_mm,
                "x_mm": round(bx, 2),
                "y_mm": round(by, 2),
                "w_mm": round(bw, 2),
                "h_mm": round(bh, 2),
                "w_px": w_px,
                "h_px": h_px,
                "color_mode": scan_color_mode,
                "channels": 1 if is_bw_mono else 3,
                "include_ir": run_ir,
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
        """Scan only the 16-bit infrared (IR) dust channel for a window (used by 2-phase batch scanning)."""
        self._ensure_open(verify=True)
        if self._identity is None:
            self.query_identity()

        optics = resolve_option_unit_optics(str(kwargs.get("option_unit", "tpu")))
        if not optics.supports_ir:
            raise EpsonTransportError("현재 선택한 유닛은 적외선(IR) 스캔을 지원하지 않습니다.")
        area_w_mm, area_h_mm = self.area_bounds_mm(optics.option_unit)

        try:
            bx, by, bw, bh = validate_scan_window_mm(
                x_mm,
                y_mm,
                w_mm,
                h_mm,
                area_w_mm,
                area_h_mm,
                option_unit=optics.option_unit,
            )
        except ScanCoordinateError as exc:
            append_scan_debug_log(
                "epson_scan_coord_interlock",
                {
                    "stage": "scanner.scan_window_ir_only",
                    "option_unit": optics.option_unit,
                    "area_w_mm": area_w_mm,
                    "area_h_mm": area_h_mm,
                    "x_mm": x_mm,
                    "y_mm": y_mm,
                    "w_mm": w_mm,
                    "h_mm": h_mm,
                    "dpi": dpi,
                    "error": str(exc),
                },
            )
            raise

        use_dpi = max(100, int(dpi))
        if target_shape is not None:
            h_px, w_px = int(target_shape[0]), int(target_shape[1])
        else:
            _, _, w_px, h_px = self._clamp_scan_rect_px(
                mm_to_epson_px(bx, use_dpi),
                mm_to_epson_px(by, use_dpi),
                mm_to_epson_px(bw, use_dpi),
                mm_to_epson_px(bh, use_dpi),
                use_dpi,
                optics.option_unit,
            )

        req_ir_dpi = kwargs.get("ir_dpi")
        ir_dpi = max(100, int(req_ir_dpi)) if req_ir_dpi is not None else (1200 if use_dpi >= 2400 else use_dpi)
        ix_px = mm_to_epson_px(bx, ir_dpi)
        iy_px = mm_to_epson_px(by, ir_dpi)
        iw_px = mm_to_epson_px(bw, ir_dpi)
        ih_px = mm_to_epson_px(bh, ir_dpi)
        ix_px, iy_px, iw_px, ih_px = self._clamp_scan_rect_px(
            ix_px, iy_px, iw_px, ih_px, ir_dpi, optics.option_unit
        )

        ir_bytes = self._run_esci2_pass(
            x_px=ix_px,
            y_px=iy_px,
            w_px=iw_px,
            h_px=ih_px,
            dpi=ir_dpi,
            color_mode="ir",
            film_type=film_type,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
            label=f"Epson 적외선(IR) 먼지 채널 스캔 ({ir_dpi} DPI)",
            option_unit=optics.option_unit,
        )
        ir = unpack_epson_16bit_ir(ir_bytes, iw_px, ih_px)
        if ir.shape != (h_px, w_px):
            import cv2

            ir = cv2.resize(ir, (w_px, h_px), interpolation=cv2.INTER_LINEAR)
        append_scan_debug_log(
            "epson_ir_raw_stats",
            {
                "dpi": use_dpi,
                "ir_dpi": ir_dpi,
                "film_type": film_type,
                "w_px": w_px,
                "h_px": h_px,
                "stats": compute_raw_ir_stats(ir),
            },
        )
        return ir
