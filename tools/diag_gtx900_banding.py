# SPDX-License-Identifier: GPL-3.0-or-later
"""Standalone one-click diagnostic tool for Epson V700/GT-X900 FS G block banding & line-shift issues.

Runs a short A/B matrix across block_lines and bit_depth on the same TPU1 strip,
measures per-block USB transfer timings and block-boundary jump ratios, saves raw/preview
images plus a side-by-side comparison sheet, and bundles everything into a single ZIP file.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Optional
import zipfile

import cv2
import numpy as np

# Ensure repository root is importable when running as `python tools/diag_gtx900_banding.py`.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from epson_studio import __version__ as APP_VERSION
from epson_studio.esci2 import (
    ACK,
    CAN,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    EpsonIdentity,
    EpsonStatus,
    FS_G_HEADER_LEN,
    NAK,
    build_fs_scan_params,
    mm_to_epson_px,
    parse_fs_scan_header,
    resolve_option_unit_optics,
    unpack_epson_16bit_rgb,
)
from epson_studio.processing import develop_overview_preview
from epson_studio.scanner import EpsonScanner
from epson_studio.simulator import SimulatedEpsonScanner
from epson_studio.transport import EpsonTransportError


@dataclass(frozen=True)
class DiagCase:
    name: str
    dpi: int
    bit_depth: int
    block_lines: int
    description: str


DEFAULT_CASES: tuple[DiagCase, ...] = (
    DiagCase("case0_bl32_16bit", 150, 16, 32, "기본값 기준선 (v0.5.0 동일: 150 DPI, 16-bit, block_lines=32)"),
    DiagCase("case1_bl8_16bit", 150, 16, 8, "작은 블록 비교 (block_lines=8 → 줄무늬 폭 1/4 축소 여부)"),
    DiagCase("case2_bl64_16bit", 150, 16, 64, "큰 블록 비교 (block_lines=64 → 줄무늬 폭 2배 확대 여부)"),
    DiagCase("case3_bl0_16bit", 150, 16, 0, "연속 스트림 테스트 (block_lines=0 → 블록 분할 없이 수락/해소 여부)"),
    DiagCase("case4_bl32_8bit", 150, 8, 32, "8-bit 비교 (block_lines=32, 8-bit RGB)"),
    DiagCase("case5_bl254_16bit", 150, 16, 254, "최대 블록 비교 (block_lines=254, 16-bit RGB)"),
)


def _unpack_rgb(raw_bytes: bytes | bytearray, width: int, height: int, bit_depth: int) -> np.ndarray:
    """Unpack interleaved RGB buffer into (H, W, 3) uint16 or uint8 array."""
    w = max(1, int(width))
    h = max(1, int(height))
    if int(bit_depth) >= 16:
        return unpack_epson_16bit_rgb(raw_bytes, w, h)
    needed = w * h * 3
    buf = memoryview(raw_bytes)
    if len(buf) < needed:
        padded = bytearray(needed)
        padded[: len(buf)] = buf
        arr = np.frombuffer(padded, dtype=np.uint8, count=needed)
    else:
        arr = np.frombuffer(buf[:needed], dtype=np.uint8, count=needed)
    return arr.reshape((h, w, 3)).copy()


def _normalize_raw_u8(rgb: np.ndarray) -> np.ndarray:
    """Linearly map raw 8/16-bit RGB image to 8-bit using robust percentiles (no inversion)."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.size == 0:
        return np.zeros((16, 16, 3), dtype=np.uint8)
    scale = 65535.0 if np.asarray(rgb).dtype == np.uint16 else 255.0
    f = arr / scale
    lo = float(np.percentile(f, 1.0))
    hi = float(np.percentile(f, 99.5))
    if hi - lo < 1e-4:
        return np.clip(f * 255.0, 0.0, 255.0).astype(np.uint8)
    out = np.clip((f - lo) / (hi - lo), 0.0, 1.0)
    return np.clip(out * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)


def analyze_banding_metrics(rgb: np.ndarray, block_lines: int) -> dict[str, Any]:
    """Quantify periodic horizontal (scanner Y-axis) banding and block-boundary jumps."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim == 3:
        gray = arr.mean(axis=2)
    else:
        gray = arr
    h, w = gray.shape[:2]
    if h < 16 or w < 4:
        return {
            "h_px": int(h),
            "w_px": int(w),
            "block_lines": int(block_lines),
            "boundary_jump_ratio": 0.0,
            "boundary_jump_mean": 0.0,
            "interior_jump_mean": 0.0,
            "estimated_period_px": None,
            "line_mean_min": 0.0,
            "line_mean_max": 0.0,
            "line_mean_std": 0.0,
        }

    # Trim extreme left/right plastic border so stats focus on illuminated area when possible.
    x0 = int(w * 0.1)
    x1 = max(x0 + 1, int(w * 0.9))
    row_means = gray[:, x0:x1].mean(axis=1)
    diffs = np.abs(np.diff(row_means))

    bl = int(block_lines)
    if 0 < bl < h - 1:
        b_idx = np.arange(bl - 1, len(diffs), bl)
        b_mask = np.zeros(len(diffs), dtype=bool)
        b_mask[b_idx] = True
        b_mean = float(diffs[b_mask].mean()) if b_mask.any() else 0.0
        i_mean = float(diffs[~b_mask].mean()) if (~b_mask).any() else 0.0
        ratio = b_mean / max(i_mean, 1e-6)
    else:
        b_mean = 0.0
        i_mean = float(diffs.mean()) if diffs.size else 0.0
        ratio = 0.0

    # Estimate dominant periodic spacing via FFT on detrended row profile.
    sig = row_means - np.median(row_means)
    spec = np.abs(np.fft.rfft(sig))
    freqs = np.fft.rfftfreq(len(sig), d=1.0)
    est_period: Optional[float] = None
    if len(spec) > 4:
        # Ignore DC and very low frequencies (< 2 cycles across height).
        spec_m = spec.copy()
        spec_m[: max(2, int(len(spec_m) * 0.02))] = 0.0
        peak = int(np.argmax(spec_m))
        if spec_m[peak] > 0.0 and freqs[peak] > 0.0:
            est_period = round(float(1.0 / freqs[peak]), 2)

    return {
        "h_px": int(h),
        "w_px": int(w),
        "block_lines": bl,
        "boundary_jump_ratio": round(float(ratio), 3),
        "boundary_jump_mean": round(b_mean, 2),
        "interior_jump_mean": round(i_mean, 2),
        "estimated_period_px": est_period,
        "line_mean_min": round(float(row_means.min()), 2),
        "line_mean_max": round(float(row_means.max()), 2),
        "line_mean_std": round(float(row_means.std()), 2),
    }


def _build_params_unclamped_diag(
    x_px: int,
    y_px: int,
    w_px: int,
    h_px: int,
    dpi: int,
    bit_depth: int,
    block_lines: int,
    option_unit: str = "tpu",
) -> bytes:
    """Build FS W 64-byte params using build_fs_scan_params, allowing diagnostic block_lines overrides."""
    base = bytearray(
        build_fs_scan_params(
            x_px=x_px,
            y_px=y_px,
            w_px=w_px,
            h_px=h_px,
            dpi=dpi,
            bit_depth=bit_depth,
            color_mode="rgb",
            option_unit=option_unit,
            film_type="color_negative",
            linear_gamma=True,
            block_lines=0 if block_lines <= 0 else min(254, block_lines),
        )
    )
    # Explicitly write requested block_lines (up to 254) so diag cases like 64/254 are tested directly.
    base[28] = max(0, min(254, int(block_lines)))
    return bytes(base)


def _run_hardware_case(
    scanner: EpsonScanner,
    case: DiagCase,
    *,
    x_px: int,
    y_px: int,
    w_px: int,
    h_px: int,
    option_unit: str,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> tuple[Optional[np.ndarray], dict[str, Any]]:
    """Run one FS W / FS G pass with exact timing and raw header capture."""
    scanner._ensure_open(verify=True)
    params = _build_params_unclamped_diag(
        x_px=x_px,
        y_px=y_px,
        w_px=w_px,
        h_px=h_px,
        dpi=case.dpi,
        bit_depth=case.bit_depth,
        block_lines=case.block_lines,
        option_unit=option_unit,
    )
    bytes_per_sample = 2 if case.bit_depth >= 16 else 1
    bytes_per_line = w_px * 3 * bytes_per_sample
    expected_bytes = h_px * bytes_per_line

    info: dict[str, Any] = {
        "name": case.name,
        "description": case.description,
        "dpi": case.dpi,
        "bit_depth": case.bit_depth,
        "req_block_lines": case.block_lines,
        "x_px": x_px,
        "y_px": y_px,
        "w_px": w_px,
        "h_px": h_px,
        "bytes_per_line": bytes_per_line,
        "expected_bytes": expected_bytes,
        "fs_w_hex": params.hex(" "),
        "ok": False,
        "error": None,
    }

    t0 = time.monotonic()
    orig_read = int(getattr(scanner.transport, "_read_timeout_s", 120))
    orig_write = int(getattr(scanner.transport, "_write_timeout_s", 15))
    hdr = None
    hdr_raw = b""

    try:
        for attempt in range(4):
            scanner._set_transport_timeouts(25, 10, 5)
            scanner.transport.write(CMD_FS_SET_PARAMS)
            ack = scanner.transport.read(1, exact=True)
            if len(ack) == 1 and ack[0] == NAK:
                scanner.transport.write(bytes([CAN]))
                scanner._drain_short_reply(max_chunks=4)
                time.sleep(0.5)
                if attempt == 0:
                    continue
                raise EpsonTransportError(f"FS W 명령 거부(NAK), req_block_lines={case.block_lines}")
            if len(ack) != 1 or ack[0] != ACK:
                raise EpsonTransportError(f"FS W 응답 오류(reply={ack.hex()})")

            scanner.transport.write(params)
            ack2 = scanner.transport.read(1, exact=True)
            if len(ack2) != 1 or ack2[0] != ACK:
                raise EpsonTransportError(
                    f"FS W 파라미터 거부(reply={ack2.hex()}), req_block_lines={case.block_lines}"
                )

            scanner.transport.write(CMD_FS_SCAN)
            hdr_raw = scanner.transport.read(FS_G_HEADER_LEN, exact=False)
            info["fs_g_hdr_hex"] = hdr_raw.hex(" ")
            if not hdr_raw:
                raise EpsonTransportError("FS G 헤더 응답 없음", disconnected=True)
            if hdr_raw[0] == NAK:
                raise EpsonTransportError(f"FS G 명령 거부(NAK), req_block_lines={case.block_lines}")
            if len(hdr_raw) < FS_G_HEADER_LEN:
                raise EpsonTransportError(f"FS G 짧은 헤더({len(hdr_raw)}B): {hdr_raw.hex(' ')}")

            hdr = parse_fs_scan_header(hdr_raw)
            if hdr.is_empty_error:
                st, _, _ = scanner._query_status_nondestructive()
                if st is not None and st.warming_up:
                    if progress_cb:
                        progress_cb("램프 예열 중... 완료될 때까지 잠시 기다려 주세요.")
                    scanner.wait_until_warm(initial_delay=True)
                    continue
                if hdr.status == 146 and attempt < 3:
                    time.sleep(2.5)
                    continue
                raise EpsonTransportError(f"FS G 시작 오류(status=0x{hdr.status:02x})")
            if hdr.fatal_error:
                raise EpsonTransportError(f"FS G 하드웨어 오류(status=0x{hdr.status:02x})")
            break

        if hdr is None or hdr.total_bytes < expected_bytes:
            raise EpsonTransportError(f"FS G 비정상 헤더: {hdr_raw.hex(' ')}")

        info["block_size"] = hdr.block_size
        info["block_count"] = hdr.block_count
        info["last_block_size"] = hdr.last_block_size
        info["total_bytes"] = hdr.total_bytes
        info["bytes_match"] = (hdr.total_bytes == expected_bytes)

        scanner._set_transport_timeouts(60, orig_write)
        total_blocks = hdr.total_blocks
        raw_buf = bytearray(hdr.total_bytes)
        raw_view = memoryview(raw_buf)
        bytes_received = 0
        block_ms: list[float] = []
        ack_ms: list[float] = []
        t_stream0 = time.monotonic()

        for bi in range(total_blocks):
            cur_data_len = hdr.block_size if bi < hdr.block_count else hdr.last_block_size
            to_read = cur_data_len + 1
            remaining = to_read
            parts: list[bytes] = []
            tb0 = time.monotonic()
            while remaining > 0:
                part = scanner.transport.read(min(65536, remaining), exact=True)
                if not part:
                    raise EpsonTransportError(f"블록 {bi} 데이터 수신 중단", disconnected=True)
                parts.append(part)
                remaining -= len(part)
            block_ms.append((time.monotonic() - tb0) * 1000.0)
            block_raw = b"".join(parts)
            block_err = block_raw[-1]
            if block_err != 0:
                raise EpsonTransportError(f"블록 {bi} 오류 코드(0x{block_err:02x})")
            end_off = bytes_received + cur_data_len
            raw_view[bytes_received:end_off] = block_raw[:cur_data_len]
            bytes_received = end_off

            if bi < total_blocks - 1:
                ta0 = time.monotonic()
                scanner.transport.write(bytes([ACK]))
                ack_ms.append((time.monotonic() - ta0) * 1000.0)

            if progress_cb and (bi == total_blocks - 1 or bi % max(1, total_blocks // 5) == 0):
                pct = min(100, bytes_received * 100 // max(1, hdr.total_bytes))
                progress_cb(f"{case.name}: {pct}% ({bi + 1}/{total_blocks} 블록)")

        raw_view.release()
        rgb = _unpack_rgb(raw_buf, w_px, h_px, case.bit_depth)
        info["ok"] = True
        info["elapsed_s"] = round(time.monotonic() - t0, 3)
        info["stream_s"] = round(time.monotonic() - t_stream0, 3)
        info["total_blocks"] = total_blocks
        info["first_block_ms"] = round(block_ms[0], 1) if block_ms else 0.0
        info["block_ms_min"] = round(min(block_ms), 1) if block_ms else 0.0
        info["block_ms_avg"] = round(sum(block_ms) / len(block_ms), 1) if block_ms else 0.0
        info["block_ms_max"] = round(max(block_ms), 1) if block_ms else 0.0
        info["ack_ms_avg"] = round(sum(ack_ms) / len(ack_ms), 2) if ack_ms else 0.0
        return rgb, info
    except Exception as exc:
        info["error"] = str(exc)
        info["elapsed_s"] = round(time.monotonic() - t0, 3)
        # Attempt gentle recovery so subsequent test cases can still run.
        try:
            if scanner.transport.is_open:
                scanner.recover_stuck_session()
        except Exception:
            pass
        return None, info
    finally:
        try:
            if scanner.transport.is_open:
                scanner._set_transport_timeouts(orig_read, orig_write)
        except Exception:
            pass


def _run_simulator_case(
    sim: SimulatedEpsonScanner,
    case: DiagCase,
    *,
    y_mm: float,
    h_mm: float,
    option_unit: str,
) -> tuple[np.ndarray, dict[str, Any]]:
    t0 = time.monotonic()
    res = sim.scan_window(
        x_mm=0.0,
        y_mm=y_mm,
        w_mm=sim.bed_width_mm,
        h_mm=h_mm,
        dpi=case.dpi,
        bit_depth=case.bit_depth,
        include_ir=False,
        option_unit=option_unit,
    )
    rgb = res.rgb
    if case.bit_depth < 16 and rgb.dtype == np.uint16:
        rgb = (rgb >> 8).astype(np.uint8)
    bpl = rgb.shape[1] * 3 * (2 if case.bit_depth >= 16 else 1)
    expected = rgb.shape[0] * bpl
    info = {
        "name": case.name,
        "description": case.description,
        "dpi": case.dpi,
        "bit_depth": case.bit_depth,
        "req_block_lines": case.block_lines,
        "w_px": int(rgb.shape[1]),
        "h_px": int(rgb.shape[0]),
        "bytes_per_line": bpl,
        "expected_bytes": expected,
        "total_bytes": expected,
        "bytes_match": True,
        "ok": True,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "stream_s": round(time.monotonic() - t0, 3),
        "block_ms_avg": 0.0,
        "first_block_ms": 0.0,
        "block_ms_min": 0.0,
        "block_ms_max": 0.0,
        "ack_ms_avg": 0.0,
        "error": None,
        "simulated": True,
    }
    return rgb, info


def _make_comparison_sheet(rows: list[tuple[str, str, np.ndarray]]) -> np.ndarray:
    """Stack landscape preview tiles vertically with a clean diagnostic label bar."""
    if not rows:
        return np.zeros((120, 640, 3), dtype=np.uint8)
    target_w = 960
    tiles: list[np.ndarray] = []
    for title, subtitle, img_u8 in rows:
        # Rotate 90 deg CCW so layout matches the app's landscape flatbed view.
        land = np.rot90(img_u8, k=1)
        scale = target_w / max(1, land.shape[1])
        th = max(60, int(round(land.shape[0] * scale)))
        resized = cv2.resize(land, (target_w, th), interpolation=cv2.INTER_AREA)
        bar = np.full((48, target_w, 3), 24, dtype=np.uint8)
        cv2.putText(bar, title, (12, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (240, 248, 255), 1, cv2.LINE_AA)
        cv2.putText(bar, subtitle, (12, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (148, 163, 184), 1, cv2.LINE_AA)
        tiles.append(np.vstack([bar, resized]))
    return np.vstack(tiles)


def _format_summary(report: dict[str, Any]) -> str:
    lines = [
        "=== Scan Studio for Epson - GT-X900 / V-Series Banding Diagnostic Report ===",
        f"app_version : {report.get('app_version')}",
        f"timestamp   : {report.get('timestamp')}",
        f"platform    : {report.get('platform')}",
        f"mode        : {report.get('mode')}",
    ]
    ident = report.get("identity") or {}
    if ident:
        lines += [
            f"model       : {ident.get('model_name')} (rom={ident.get('rom_version')}, cmd={ident.get('command_level')})",
            f"optical_dpi : {ident.get('optical_dpi')} | tpu_px={ident.get('max_tpu_w_px')}x{ident.get('max_tpu_h_px')} | tpu2_px={ident.get('max_tpu2_w_px')}x{ident.get('max_tpu2_h_px')}",
            f"depth       : in={ident.get('input_depth')} out={ident.get('output_depth')}",
        ]
    lines.append("")
    lines.append(f"{'CASE':<18} {'OK':<4} {'BL':>3} {'BIT':>3} {'TIME(s)':>7} {'BLK(ms)':>8} {'JMP_RAT':>8} {'PERIOD':>7} {'NOTE'}")
    lines.append("-" * 88)
    for c in report.get("cases", []):
        m = c.get("metrics") or {}
        note = c.get("error") or ("MATCH" if c.get("bytes_match") else "BYTE_MISMATCH")
        lines.append(
            f"{c.get('name', ''):<18} "
            f"{'YES' if c.get('ok') else 'NO':<4} "
            f"{str(c.get('req_block_lines', '')):>3} "
            f"{str(c.get('bit_depth', '')):>3} "
            f"{float(c.get('elapsed_s') or 0.0):>7.2f} "
            f"{float(c.get('block_ms_avg') or 0.0):>8.1f} "
            f"{float(m.get('boundary_jump_ratio') or 0.0):>8.2f} "
            f"{str(m.get('estimated_period_px') if m.get('estimated_period_px') is not None else '-'):>7} "
            f"{note}"
        )
    return "\n".join(lines) + "\n"


def _identity_to_dict(ident: Optional[EpsonIdentity]) -> dict[str, Any]:
    if ident is None:
        return {}
    return {
        "model_name": ident.model_name,
        "rom_version": ident.rom_version,
        "command_level": ident.command_level,
        "optical_dpi": ident.optical_dpi,
        "max_flatbed_w_px": ident.max_flatbed_w_px,
        "max_flatbed_h_px": ident.max_flatbed_h_px,
        "max_tpu_w_px": ident.max_tpu_w_px,
        "max_tpu_h_px": ident.max_tpu_h_px,
        "max_tpu2_w_px": ident.max_tpu2_w_px,
        "max_tpu2_h_px": ident.max_tpu2_h_px,
        "output_depth": ident.output_depth,
        "input_depth": ident.input_depth,
        "raw_hex": ident.raw.hex(" "),
    }


def _status_to_dict(st: Optional[EpsonStatus]) -> dict[str, Any]:
    if st is None:
        return {}
    return {
        "tpu_installed": st.tpu_installed,
        "tpu2_installed": st.tpu2_installed,
        "tpu_cover_open": st.tpu_cover_open,
        "warming_up": st.warming_up,
        "fatal_error": st.fatal_error,
        "raw_hex": st.raw.hex(" "),
    }


def run_diagnostic(
    *,
    output_root: Path,
    simulator: bool = False,
    y_mm: float = 50.0,
    h_mm: float = 90.0,
    option_unit: str = "tpu",
    cases: tuple[DiagCase, ...] = DEFAULT_CASES,
    printer: Callable[[str], None] = print,
) -> Path:
    """Execute the full diagnostic matrix and return the path to the generated ZIP bundle."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = output_root / f"diag_gtx900_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    optics = resolve_option_unit_optics(option_unit)

    report: dict[str, Any] = {
        "app_version": APP_VERSION,
        "timestamp": stamp,
        "platform": sys.platform,
        "mode": "simulator" if simulator else "hardware",
        "option_unit": optics.option_unit,
        "scan_y_mm": y_mm,
        "scan_h_mm": h_mm,
        "identity": {},
        "status": {},
        "cases": [],
    }
    sheet_rows: list[tuple[str, str, np.ndarray]] = []

    if simulator:
        sim = SimulatedEpsonScanner()
        sim.open()
        report["identity"] = _identity_to_dict(sim._identity) if hasattr(sim, "_identity") else {"model_name": "SIM-V700"}
        printer("[모드] 시뮬레이터로 진단 도구를 점검합니다.")
        for idx, case in enumerate(cases, start=1):
            printer(f"[{idx}/{len(cases)}] {case.name} - {case.description}")
            rgb, info = _run_simulator_case(sim, case, y_mm=y_mm, h_mm=h_mm, option_unit=optics.option_unit)
            metrics = analyze_banding_metrics(rgb, case.block_lines)
            info["metrics"] = metrics
            raw_u8 = _normalize_raw_u8(rgb)
            prev_u8 = develop_overview_preview(rgb, film_type="color_negative")
            cv2.imwrite(str(out_dir / f"{case.name}_raw.png"), cv2.cvtColor(raw_u8, cv2.COLOR_RGB2BGR))
            cv2.imwrite(str(out_dir / f"{case.name}_preview.png"), cv2.cvtColor(prev_u8, cv2.COLOR_RGB2BGR))
            sub = f"bl={case.block_lines} bit={case.bit_depth} {info['elapsed_s']:.2f}s jmp={metrics['boundary_jump_ratio']:.2f} per={metrics['estimated_period_px']}"
            sheet_rows.append((case.name, sub, raw_u8))
            report["cases"].append(info)
    else:
        scanner = EpsonScanner()
        try:
            printer("Epson 스캐너에 연결하는 중...")
            summary = scanner.open()
            ident = scanner.query_identity()
            st = scanner.query_status()
            report["device_summary"] = asdict(summary)
            report["identity"] = _identity_to_dict(ident)
            report["status"] = _status_to_dict(st)
            printer(
                f"연결 완료: {ident.model_name} (ROM={ident.rom_version}, "
                f"TPU={ident.max_tpu_w_px}x{ident.max_tpu_h_px}, path={summary.device_path})"
            )

            area_w_mm, area_h_mm = scanner.area_bounds_mm(optics.option_unit)
            sy = max(0.0, min(area_h_mm - 20.0, float(y_mm)))
            sh = max(20.0, min(area_h_mm - sy, float(h_mm)))
            w_px = mm_to_epson_px(area_w_mm, 150)
            y_px = mm_to_epson_px(sy, 150)
            h_px = mm_to_epson_px(sh, 150)
            x_px, y_px, w_px, h_px = scanner._clamp_scan_rect_px(0, y_px, w_px, h_px, 150, optics.option_unit)
            report["scan_rect_px"] = {"x_px": x_px, "y_px": y_px, "w_px": w_px, "h_px": h_px}

            for idx, case in enumerate(cases, start=1):
                printer(f"\n[{idx}/{len(cases)}] {case.name} 실행 중... ({case.description})")
                cw_px = mm_to_epson_px(area_w_mm, case.dpi)
                cy_px = mm_to_epson_px(sy, case.dpi)
                ch_px = mm_to_epson_px(sh, case.dpi)
                cx_px, cy_px, cw_px, ch_px = scanner._clamp_scan_rect_px(0, cy_px, cw_px, ch_px, case.dpi, optics.option_unit)

                rgb, info = _run_hardware_case(
                    scanner,
                    case,
                    x_px=cx_px,
                    y_px=cy_px,
                    w_px=cw_px,
                    h_px=ch_px,
                    option_unit=optics.option_unit,
                    progress_cb=lambda msg: printer(f"  -> {msg}"),
                )
                if rgb is not None and info.get("ok"):
                    metrics = analyze_banding_metrics(rgb, case.block_lines)
                    info["metrics"] = metrics
                    raw_u8 = _normalize_raw_u8(rgb)
                    prev_u8 = develop_overview_preview(rgb, film_type="color_negative")
                    cv2.imwrite(str(out_dir / f"{case.name}_raw.png"), cv2.cvtColor(raw_u8, cv2.COLOR_RGB2BGR))
                    cv2.imwrite(str(out_dir / f"{case.name}_preview.png"), cv2.cvtColor(prev_u8, cv2.COLOR_RGB2BGR))
                    # Save lossless 16-bit raw PNG for baseline & continuous stream for exact byte inspection.
                    if case.name in ("case0_bl32_16bit", "case3_bl0_16bit") and rgb.dtype == np.uint16:
                        cv2.imwrite(str(out_dir / f"{case.name}_raw16.png"), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
                    sub = (
                        f"bl={case.block_lines} bit={case.bit_depth} {info['elapsed_s']:.1f}s "
                        f"blk={info['block_ms_avg']:.0f}ms jmp={metrics['boundary_jump_ratio']:.2f} "
                        f"per={metrics['estimated_period_px']}"
                    )
                    sheet_rows.append((case.name, sub, raw_u8))
                    printer(f"  완료: {info['elapsed_s']:.2f}s | blk_avg={info['block_ms_avg']:.1f}ms | jmp_ratio={metrics['boundary_jump_ratio']:.2f} | period={metrics['estimated_period_px']}")
                else:
                    printer(f"  실패/거부: {info.get('error')}")
                report["cases"].append(info)
        finally:
            try:
                scanner.close()
            except Exception:
                pass

    if sheet_rows:
        sheet = _make_comparison_sheet(sheet_rows)
        cv2.imwrite(str(out_dir / "comparison_sheet.png"), cv2.cvtColor(sheet, cv2.COLOR_RGB2BGR))

    summary_txt = _format_summary(report)
    (out_dir / "summary.txt").write_text(summary_txt, encoding="utf-8")
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    zip_path = output_root / f"diag_gtx900_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(out_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=f"{out_dir.name}/{p.name}")

    printer("\n" + summary_txt)
    printer(f"생성 완료! 아래 파일 1개만 전달해 주세요:\n  {zip_path}")
    return zip_path


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Epson GT-X900 / V700 줄무늬 원인 진단 원클릭 도구")
    parser.add_argument("--simulator", action="store_true", help="실기기 없이 시뮬레이터로 동작 검증")
    parser.add_argument("--y-mm", type=float, default=50.0, help="테스트 시작 Y 좌표(mm)")
    parser.add_argument("--h-mm", type=float, default=90.0, help="테스트 스캔 높이(mm)")
    parser.add_argument("--out-dir", type=str, default="", help="결과 저장 폴더 (기본: 실행 파일 위치)")
    parser.add_argument("--no-pause", action="store_true", help="종료 시 대기(Enter) 생략")
    args = parser.parse_args(argv)

    if args.out_dir:
        out_root = Path(args.out_dir).resolve()
    elif getattr(sys, "frozen", False):
        out_root = Path(sys.executable).resolve().parent
    else:
        out_root = _REPO_ROOT

    print("============================================================")
    print("  Scan Studio for Epson - GT-X900 줄무늬 원클릭 진단 도구")
    print("============================================================")
    print("필름 홀더(필름 1줄 이상 장착)를 올려둔 상태에서 실행하세요.")
    print("약 1~3분 동안 6가지 설정으로 짧은 구간을 자동 스캔합니다.\n")

    rc = 0
    try:
        run_diagnostic(
            output_root=out_root,
            simulator=args.simulator,
            y_mm=args.y_mm,
            h_mm=args.h_mm,
        )
    except Exception as exc:
        print(f"\n[오류] 진단 중 문제가 발생했습니다: {exc}")
        rc = 1

    if not args.no_pause and sys.stdin and sys.stdin.isatty():
        try:
            input("\n종료하려면 Enter 키를 누르세요...")
        except EOFError:
            pass
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
