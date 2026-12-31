# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit & headless GUI tests for Scan Studio for Epson."""
from __future__ import annotations

import os
import struct
import tempfile
import threading
import time
import unittest

import cv2
import numpy as np
from PyQt5.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication

from epson_studio.esci2 import (
    ACK,
    CAN,
    CMD_ESC_ENABLE_IR,
    CMD_FS_GET_PARAMS,
    CMD_FS_IDENTITY,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    CMD_FS_STATUS,
    ESCI2_IR_UNLOCK_KEY,
    NAK,
    STX,
    build_fs_scan_params,
    build_ir_unlock_payload,
    mm_to_epson_px,
    parse_fs_identity,
    parse_fs_scan_header,
    parse_fs_status,
    unpack_epson_16bit_ir,
    unpack_epson_16bit_rgb,
)
from epson_studio.focus import (
    FocusMeasurement,
    compute_laplacian_variance,
    compute_tenengrad_score,
    find_best_focus_measurement,
)
from epson_studio.gui.flatbed_canvas import FlatbedCanvasWidget, build_epson_holder_preset
from epson_studio.gui.focus_cal_dialog import FocusCalibrationDialog, SharpnessChartWidget
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.gui.noritsu_pad import apply_cmyd_delta, parse_noritsu_key_event
from epson_studio.gui.overview_grading import build_frame_annotation, render_graded_overview
from epson_studio.gui.preview_view import compute_straighten_delta_deg
from epson_studio.models import FrameBox
from epson_studio.processing import (
    RenderParams,
    apply_frame_orientation,
    develop_film_frame,
    develop_overview_preview,
    prepare_linear_raw_frame,
)
from epson_studio.scanner import EpsonScanner
from epson_studio.i18n import get_language, set_language
from epson_studio.simulator import SimulatedEpsonScanner
from epson_studio.transport import EpsonDeviceSummary, EpsonTransport, EpsonTransportError


_PREV_LANG: str = "ko"


def setUpModule() -> None:
    global _PREV_LANG
    _PREV_LANG = get_language()
    set_language("ko", notify=False)


def tearDownModule() -> None:
    set_language(_PREV_LANG, notify=False)


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestEpsonStudioCore(unittest.TestCase):
    def setUp(self) -> None:
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)

    def test_esci2_encoding_and_unpacking(self) -> None:
        self.assertEqual(mm_to_epson_px(25.4, 2400), 2400)
        blk = build_fs_scan_params(
            100,
            200,
            1200,
            1800,
            2400,
            bit_depth=16,
            color_mode="rgb",
            option_unit="tpu",
            film_type="color_negative",
            linear_gamma=True,
        )
        self.assertEqual(len(blk), 64)
        self.assertEqual(struct.unpack_from("<IIIIII", blk, 0), (2400, 2400, 100, 200, 1200, 1800))
        self.assertEqual(blk[24], 0x13)
        self.assertEqual(blk[25], 16)
        self.assertEqual(blk[26], 0x01)
        self.assertGreater(blk[28], 0)
        self.assertEqual(blk[29], 0x00)
        self.assertEqual(blk[31], 0x00)
        self.assertEqual(blk[33], 0x80)
        self.assertEqual(blk[37], 0x00)

        blk_nl = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="tpu", film_type="color_negative", linear_gamma=False)
        self.assertEqual(blk_nl[37], 0x01)

        blk_pos = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="tpu", film_type="positive")
        self.assertEqual(blk_pos[26], 0x01)
        self.assertEqual(blk_pos[37], 0x00)

        blk_fb = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="flatbed")
        self.assertEqual(blk_fb[26], 0x00)

        blk_tpu2 = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="tpu2")
        self.assertEqual(blk_tpu2[26], 0x05)

        blk_ir = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="ir", option_unit="tpu")
        self.assertEqual(blk_ir[24], 0x00)
        self.assertEqual(blk_ir[26], 0x03)
        self.assertEqual(blk_ir[32], 0x01)
        self.assertEqual(blk_ir[33], 0x00)
        self.assertEqual(blk_ir[37], 0x00)

        blk_ir_tpu2 = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="ir", option_unit="tpu2")
        self.assertEqual(blk_ir_tpu2[24], 0x00)
        self.assertEqual(blk_ir_tpu2[26], 0x06)

        self.assertEqual(build_ir_unlock_payload(bytes(64)), ESCI2_IR_UNLOCK_KEY)
        sample_fss = bytes(range(64))
        self.assertEqual(
            build_ir_unlock_payload(sample_fss),
            bytes(k ^ b for k, b in zip(ESCI2_IR_UNLOCK_KEY, sample_fss[:32])),
        )
        with self.assertRaises(ValueError):
            build_ir_unlock_payload(b"\x00" * 16)

        real_v700_fs_i = bytes.fromhex(
            "42380000c01200001900000000320000609f0000609f000060db000000000000"
            "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
            "303610100096000080bb000000000000"
        )
        ident = parse_fs_identity(real_v700_fs_i)
        self.assertEqual(ident.command_level, "B8")
        self.assertEqual(ident.model_name, "GT-X900")
        self.assertEqual(ident.rom_version, "1.06")
        self.assertEqual(ident.optical_dpi, 4800)
        self.assertEqual((ident.min_dpi, ident.max_dpi), (25, 12800))
        self.assertEqual((ident.max_flatbed_w_px, ident.max_flatbed_h_px), (40800, 56160))
        self.assertEqual((ident.max_tpu_w_px, ident.max_tpu_h_px), (28320, 46560))
        self.assertEqual((ident.max_tpu2_w_px, ident.max_tpu2_h_px), (38400, 48000))
        self.assertEqual((ident.output_depth, ident.input_depth), (16, 16))
        self.assertTrue(ident.has_tpu and ident.has_ir)

        real_v700_fs_f = bytes.fromhex("01008000000000000080000000000000")
        st = parse_fs_status(real_v700_fs_f)
        self.assertTrue(st.tpu_installed and st.tpu2_installed)
        self.assertFalse(st.tpu_cover_open or st.warming_up or st.fatal_error)

        st_open = parse_fs_status(bytes([0x00, 0x00, 0x84]))
        self.assertTrue(st_open.tpu_installed and st_open.tpu_cover_open)
        st_err = parse_fs_status(bytes([0x80, 0x00, 0x80]))
        self.assertTrue(st_err.fatal_error)

        hdr1 = parse_fs_scan_header(bytes.fromhex("0212402c00000700000098100000"))
        self.assertTrue(hdr1.is_valid_stx and not hdr1.fatal_error and not hdr1.is_empty_error)
        self.assertEqual((hdr1.block_size, hdr1.block_count, hdr1.last_block_size), (11328, 7, 4248))
        self.assertEqual((hdr1.total_blocks, hdr1.total_bytes), (8, 83544))

        hdr_err = parse_fs_scan_header(bytes.fromhex("0292000000000000000000000000"))
        self.assertTrue(hdr_err.is_valid_stx and hdr_err.fatal_error and hdr_err.is_empty_error)
        self.assertEqual((hdr_err.total_blocks, hdr_err.total_bytes), (0, 0))

        rgb_src = np.arange(12, dtype="<u2").reshape((2, 2, 3))
        np.testing.assert_array_equal(unpack_epson_16bit_rgb(rgb_src.tobytes(), 2, 2), rgb_src)
        ir_src = np.arange(4, dtype="<u2").reshape((2, 2))
        np.testing.assert_array_equal(unpack_epson_16bit_ir(ir_src.tobytes(), 2, 2), ir_src)

    def test_epson_scanner_fsg_multiblock_handshake(self) -> None:
        w_px, h_px = 2, 3
        expected_rgb = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        row_bytes = w_px * 3 * 2  # 12 bytes/row

        hdr = struct.pack("<BBIII", STX, 0x12, row_bytes * 2, 1, row_bytes)
        block0 = expected_rgb[0:2].tobytes() + b"\x00"  # 24 + 1 = 25 bytes
        block1 = expected_rgb[2:3].tobytes() + b"\x00"  # 12 + 1 = 13 bytes

        class _MockTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self.writes: list[bytes] = []
                self._rx = bytearray()

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                self.writes.append(bytes(data))
                if data == CMD_FS_SET_PARAMS:
                    self._rx.append(ACK)
                elif len(data) == 64:
                    self._rx.append(ACK)
                elif data == CMD_FS_SCAN:
                    self._rx.extend(hdr)
                    self._rx.extend(block0)
                elif data == bytes([ACK]):
                    self._rx.extend(block1)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _MockTransport()
        scanner = EpsonScanner(tr)
        scanner.STATUS_146_RETRY_DELAY_S = 0.001
        scanner.IR_STATUS_146_RETRY_DELAY_S = 0.001
        scanner.open()
        raw = scanner._run_esci2_pass(
            x_px=0,
            y_px=0,
            w_px=w_px,
            h_px=h_px,
            dpi=300,
            color_mode="rgb",
            film_type="color_negative",
            cancel_event=None,
            progress_cb=None,
            label="mock",
        )
        got = unpack_epson_16bit_rgb(raw, w_px, h_px)
        np.testing.assert_array_equal(got, expected_rgb)
        self.assertEqual(tr.writes[0], CMD_FS_SET_PARAMS)
        self.assertEqual(len(tr.writes[1]), 64)
        self.assertEqual(tr.writes[2], CMD_FS_SCAN)
        self.assertEqual(tr.writes[3], bytes([ACK]))
        self.assertEqual(len(tr.writes), 4)

    def test_epson_scanner_ir_unlock_handshake(self) -> None:
        w_px, h_px = 4, 2
        expected_ir = np.arange(h_px * w_px, dtype="<u2").reshape((h_px, w_px))
        fss_params = bytes((i * 7) & 0xFF for i in range(64))
        expected_unlock = build_ir_unlock_payload(fss_params)
        hdr = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 2, 1, 0)
        block = expected_ir.tobytes() + b"\x00"

        class _IrUnlockMockTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self.writes: list[bytes] = []

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                self.writes.append(payload)
                if payload == CMD_FS_GET_PARAMS:
                    self._rx.extend(fss_params)
                elif payload in (CMD_ESC_ENABLE_IR, CMD_FS_SET_PARAMS) or len(payload) in (32, 64):
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self._rx.extend(hdr)
                    self._rx.extend(block)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _IrUnlockMockTransport()
        scanner = EpsonScanner(tr)
        scanner.STATUS_146_RETRY_DELAY_S = 0.001
        scanner.IR_STATUS_146_RETRY_DELAY_S = 0.001
        scanner.open()
        raw = scanner._run_esci2_pass(
            x_px=0,
            y_px=0,
            w_px=w_px,
            h_px=h_px,
            dpi=300,
            color_mode="ir",
            film_type="color_negative",
            cancel_event=None,
            progress_cb=None,
            label="mock-ir",
        )
        got = unpack_epson_16bit_ir(raw, w_px, h_px)
        np.testing.assert_array_equal(got, expected_ir)
        self.assertEqual(len(tr.writes), 6)
        self.assertEqual(tr.writes[0], CMD_FS_GET_PARAMS)
        self.assertEqual(tr.writes[1], CMD_ESC_ENABLE_IR)
        self.assertEqual(tr.writes[2], expected_unlock)
        self.assertEqual(tr.writes[3], CMD_FS_SET_PARAMS)
        self.assertEqual(len(tr.writes[4]), 64)
        self.assertEqual(tr.writes[4][24], 0x00)
        self.assertEqual(tr.writes[4][26], 0x03)
        self.assertEqual(tr.writes[5], CMD_FS_SCAN)

    def test_v700_ir_near_saturated_dust_and_fast_ir_dpi(self) -> None:
        from epson_studio.processing import remove_dust_ir

        # 1. Near-saturated V700 IR baseline (>= 62000) should detect ~0.04 log10 dust drop without border leaks
        h, w = 240, 240
        rgb = np.full((h, w, 3), 38000, dtype=np.uint16)
        rgb[:, :, 1] = 22000
        rgb[:, :, 2] = 15000
        ir = np.full((h, w), 65500, dtype=np.uint16)
        ir[:12, :] = 100  # soft holder border
        ir[12:18, :] = np.linspace(100, 65500, 6, dtype=np.uint16)[:, None]
        ir[120:124, 120:124] = 59000  # ~0.045 log10 dust speck
        diag: dict = {}
        _, mask = remove_dust_ir(rgb, ir, sensitivity=0.55, dpi=1200, film_type="color_negative", diag=diag)
        self.assertIsNotNone(mask)
        assert mask is not None
        self.assertGreater(int(np.count_nonzero(mask[115:130, 115:130])), 4)
        self.assertEqual(int(np.count_nonzero(mask[:25, :])), 0)

        # 2. Fast-IR: scan_window(dpi=2400, include_ir=True) captures IR at 1200 DPI and resizes to RGB shape
        calls: list[tuple[str, int, int, int]] = []
        sc = EpsonScanner(EpsonTransport())
        sc._ensure_open = lambda verify=False: EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")  # type: ignore[method-assign]
        sc.query_identity = lambda: None  # type: ignore[method-assign]

        def _fake_pass(*, x_px, y_px, w_px, h_px, dpi, color_mode, **_kw):
            calls.append((color_mode, dpi, w_px, h_px))
            ch = 3 if color_mode == "rgb" else 1
            return np.full((h_px, w_px, ch) if ch == 3 else (h_px, w_px), 40000, dtype="<u2").tobytes()

        sc._run_esci2_pass = _fake_pass  # type: ignore[method-assign]
        res = sc.scan_window(x_mm=50.0, y_mm=60.0, w_mm=2.0, h_mm=2.0, dpi=2400, include_ir=True, option_unit="tpu")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0:2], ("rgb", 2400))
        self.assertEqual(calls[1][0:2], ("ir", 1200))
        self.assertIsNotNone(res.ir)
        assert res.ir is not None
        self.assertEqual(res.ir.shape, res.rgb.shape[:2])

    def test_epson_scanner_midscan_timeout_auto_retry(self) -> None:
        w_px, h_px = 2, 2
        expected_rgb = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        hdr = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        block = expected_rgb.tobytes() + b"\x00"

        blk_big_rgb = build_fs_scan_params(0, 0, 5600, 5600, 2400, color_mode="rgb", option_unit="tpu", block_lines=32)
        self.assertLessEqual(int(blk_big_rgb[28]) * 5600 * 3 * 2, 512 * 1024)

        sc = EpsonScanner(EpsonTransport())
        attempts = 0
        recovers = 0

        def _fake_once(**_kw):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121, timeout=True)
            return expected_rgb.tobytes()

        def _fake_recover() -> bool:
            nonlocal recovers
            recovers += 1
            return True

        sc._run_esci2_pass_once = _fake_once  # type: ignore[method-assign]
        sc.recover_stuck_session = _fake_recover  # type: ignore[method-assign]
        raw = sc._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=2400, color_mode="rgb",
            film_type="color_negative", cancel_event=None, progress_cb=None, label="retry-test",
        )
        np.testing.assert_array_equal(unpack_epson_16bit_rgb(raw, w_px, h_px), expected_rgb)
        self.assertEqual(attempts, 2)
        self.assertEqual(recovers, 1)

    def test_epson_scanner_fsg_warmup_retry(self) -> None:
        w_px, h_px = 2, 2
        expected_rgb = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        row_bytes = w_px * 3 * 2  # 12 bytes/row

        hdr_wu = bytes.fromhex("0292000000000000000000000000")
        hdr_ok = struct.pack("<BBIII", STX, 0x12, row_bytes * 2, 1, 0)
        block_ok = expected_rgb.tobytes() + b"\x00"  # 24 + 1 = 25 bytes

        class _WarmupMockTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._fsg_calls = 0
                self._fsf_calls = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                if data == CMD_FS_SET_PARAMS or len(data) == 64:
                    self._rx.append(ACK)
                elif data == CMD_FS_SCAN:
                    self._fsg_calls += 1
                    if self._fsg_calls == 1:
                        self._rx.extend(hdr_wu)
                    else:
                        self._rx.extend(hdr_ok)
                        self._rx.extend(block_ok)
                elif data == CMD_FS_STATUS:
                    self._fsf_calls += 1
                    if self._fsf_calls == 1:
                        self._rx.extend(bytes.fromhex("0300c000000000000080000000000000"))
                    else:
                        self._rx.extend(bytes.fromhex("0100c000000000000080000000000000"))
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _WarmupMockTransport()
        scanner = EpsonScanner(tr)
        scanner.STATUS_146_RETRY_DELAY_S = 0.001
        scanner.IR_STATUS_146_RETRY_DELAY_S = 0.001
        scanner.open()
        orig_wait = scanner.wait_until_warm
        scanner.wait_until_warm = lambda **kw: orig_wait(poll_interval_s=0.001, **kw)  # type: ignore[method-assign]
        raw = scanner._run_esci2_pass(
            x_px=0,
            y_px=0,
            w_px=w_px,
            h_px=h_px,
            dpi=300,
            color_mode="rgb",
            film_type="color_negative",
            cancel_event=None,
            progress_cb=None,
            label="mock-warmup",
        )
        got = unpack_epson_16bit_rgb(raw, w_px, h_px)
        np.testing.assert_array_equal(got, expected_rgb)
        self.assertEqual(tr._fsg_calls, 2)
        self.assertEqual(tr._fsf_calls, 2)

    def test_epson_scanner_can_stuck_session_recovery(self) -> None:
        real_v700_fs_i = bytes.fromhex(
            "42380000c01200001900000000320000609f0000609f000060db000000000000"
            "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
            "303610100096000080bb000000000000"
        )
        real_v700_fs_f = bytes.fromhex("0100c000000000000080000000000000")
        can_reply = bytes.fromhex("02120100")

        w_px, h_px = 2, 2
        expected_rgb = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        hdr_ok = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        block_ok = expected_rgb.tobytes() + b"\x00"

        class _StuckMockTransport(EpsonTransport):
            def __init__(self, *, permanent_stuck: bool = False) -> None:
                super().__init__()
                self._open = False
                self.stuck = True
                self.permanent_stuck = permanent_stuck
                self.can_count = 0
                self.timeouts_log: list[tuple[int, int]] = []
                self._read_timeout_s = 60
                self._write_timeout_s = 15
                self._rx = bytearray()

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan3", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False
                self.summary = None

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)
                self.timeouts_log.append((int(read_s), int(write_s)))

            def write(self, data: bytes) -> int:
                if data == bytes([CAN]):
                    self.can_count += 1
                    self._rx.extend(can_reply)
                    if not self.permanent_stuck:
                        self.stuck = False
                elif self.stuck:
                    self._rx.append(NAK)
                elif data == CMD_FS_IDENTITY:
                    self._rx.extend(real_v700_fs_i)
                elif data == CMD_FS_STATUS:
                    self._rx.extend(real_v700_fs_f)
                elif data == CMD_FS_SET_PARAMS or len(data) == 64:
                    self._rx.append(ACK)
                elif data == CMD_FS_SCAN:
                    self._rx.extend(hdr_ok)
                    self._rx.extend(block_ok)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # 1. NAK on FS I -> CAN + drain 02 12 01 00 -> recovers GT-X900 / 4800 DPI / TPU1
        tr1 = _StuckMockTransport()
        sc1 = EpsonScanner(tr1)
        diag = sc1.collect_diagnostics()
        self.assertEqual(tr1.can_count, 1)
        self.assertEqual(diag.model_name, "GT-X900")
        self.assertEqual(diag.optical_dpi, 4800)
        self.assertTrue(diag.tpu_installed and diag.tpu2_installed)
        self.assertEqual(tr1.timeouts_log[-1], (60, 15))

        # 2. NAK on FS F -> CAN + drain -> recovers status
        tr2 = _StuckMockTransport()
        sc2 = EpsonScanner(tr2)
        sc2.open()
        st = sc2.query_status()
        self.assertEqual(tr2.can_count, 1)
        self.assertTrue(st.tpu_installed and st.tpu2_installed)

        # 3. NAK on FS W -> CAN + drain -> retries FS W and completes scan pass
        tr3 = _StuckMockTransport()
        sc3 = EpsonScanner(tr3)
        sc3.open()
        raw = sc3._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-nak-fsw",
        )
        self.assertEqual(tr3.can_count, 1)
        np.testing.assert_array_equal(unpack_epson_16bit_rgb(raw, w_px, h_px), expected_rgb)

        # 4. Permanently stuck NAK raises EpsonTransportError instead of silent bogus 6400 DPI / flatbed
        tr4 = _StuckMockTransport(permanent_stuck=True)
        sc4 = EpsonScanner(tr4)
        sc4.REOPEN_RECOVERY_DELAY_S = 0.001
        sc4.open()
        with self.assertRaises(EpsonTransportError):
            sc4.query_identity()
        self.assertGreaterEqual(tr4.can_count, 1)

    def test_epson_scanner_wedged_usb_timeout_recovery_and_guidance(self) -> None:
        real_v700_fs_i = bytes.fromhex(
            "42380000c01200001900000000320000609f0000609f000060db000000000000"
            "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
            "303610100096000080bb000000000000"
        )
        real_v700_fs_f = bytes.fromhex("0100c000000000000080000000000000")

        class _WedgedTransport(EpsonTransport):
            def __init__(self, *, unstick_on_reset: bool) -> None:
                super().__init__()
                self._open = False
                self.unstick_on_reset = unstick_on_reset
                self.wedged = True
                self.reset_calls = 0
                self._read_timeout_s = 90
                self._write_timeout_s = 15
                self._rx = bytearray()

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan3", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False
                self.summary = None

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def reset_pipe(self) -> bool:
                self.reset_calls += 1
                if self.unstick_on_reset:
                    self.wedged = False
                return True

            def write(self, data: bytes) -> int:
                if self.wedged:
                    self.close()
                    raise EpsonTransportError("Epson USB 쓰기 실패 (WinError=995)", winerror=995)
                if data == bytes([CAN]):
                    self._rx.append(ACK)
                elif data == CMD_FS_IDENTITY:
                    self._rx.extend(real_v700_fs_i)
                elif data == CMD_FS_STATUS:
                    self._rx.extend(real_v700_fs_f)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if self.wedged:
                    self.close()
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=995)", winerror=995)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # Case A: Stage 2 reset_pipe recovers Bulk-OUT WinError=995
        tr_ok = _WedgedTransport(unstick_on_reset=True)
        sc_ok = EpsonScanner(tr_ok)
        diag = sc_ok.collect_diagnostics()
        self.assertEqual(tr_ok.reset_calls, 1)
        self.assertEqual(diag.model_name, "GT-X900")
        self.assertEqual(diag.optical_dpi, 4800)
        self.assertEqual((tr_ok._read_timeout_s, tr_ok._write_timeout_s), (90, 15))

        # Case B: Hard-wedged firmware fails cleanly with explicit power-cycle guidance
        tr_hard = _WedgedTransport(unstick_on_reset=False)
        sc_hard = EpsonScanner(tr_hard)
        sc_hard.REOPEN_RECOVERY_DELAY_S = 0.001
        with self.assertRaises(EpsonTransportError) as ctx:
            sc_hard.collect_diagnostics()
        self.assertGreaterEqual(tr_hard.reset_calls, 1)
        self.assertFalse(tr_hard.is_open)
        self.assertIn("스캐너 USB 펌웨어가 응답하지 않습니다", str(ctx.exception))
        self.assertIn("전원을 껐다 켠", str(ctx.exception))

    def test_epson_scanner_graceful_block_boundary_cancel(self) -> None:
        # Simulate a 2-block FS G stream where cancel_event is set mid-block 0 (>64 KiB read).
        # Scanner MUST finish reading all cur_data_len+1 bytes of block 0, send CAN (0x18) at the
        # block boundary, drain 02 12 01 00, keep handle open & synchronized for an immediate FS F,
        # and NEVER call cancel_io() or reset_pipe().
        block_size = 70000  # forces 2 read() iterations (65536 + 4465)
        hdr = struct.pack("<BBIII", STX, 0x12, block_size, 2, 0)
        block0 = (b"\xaa" * block_size) + b"\x00"
        can_reply = bytes.fromhex("02120100")
        real_v700_fs_f = bytes.fromhex("0100c000000000000080000000000000")
        cancel_ev = threading.Event()
        prog_msgs: list[str] = []

        class _BlockBoundaryTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self.writes: list[bytes] = []
                self.cancel_io_calls = 0
                self.reset_pipe_calls = 0
                self.block0_bytes_remaining = 0
                self._read_timeout_s = 90
                self._write_timeout_s = 15

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False
                self.summary = None

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def cancel_io(self) -> None:
                self.cancel_io_calls += 1

            def reset_pipe(self) -> bool:
                self.reset_pipe_calls += 1
                return True

            def write(self, data: bytes) -> int:
                self.writes.append(bytes(data))
                if data == CMD_FS_SET_PARAMS or len(data) == 64:
                    self._rx.append(ACK)
                elif data == CMD_FS_SCAN:
                    self._rx.extend(hdr)
                    self._rx.extend(block0)
                    self.block0_bytes_remaining = len(block0)
                elif data == bytes([CAN]):
                    # Hardware requires block 0 to be fully drained before CAN is accepted
                    if self.block0_bytes_remaining > 0:
                        raise EpsonTransportError("Bulk-OUT blocked mid-block", winerror=995)
                    self._rx.extend(can_reply)
                elif data == CMD_FS_STATUS:
                    self._rx.extend(real_v700_fs_f)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                if self.block0_bytes_remaining > 0 and size >= 4096:
                    self.block0_bytes_remaining = max(0, self.block0_bytes_remaining - len(out))
                    if self.block0_bytes_remaining > 0:
                        # Trigger user cancel right in the middle of block 0!
                        cancel_ev.set()
                return out

        tr = _BlockBoundaryTransport()
        sc = EpsonScanner(tr)
        sc.open()
        with self.assertRaises(InterruptedError):
            sc._run_esci2_pass(
                x_px=0, y_px=0, w_px=100, h_px=100, dpi=300,
                color_mode="rgb", film_type="color_negative",
                cancel_event=cancel_ev,
                progress_cb=lambda _f, m: prog_msgs.append(m),
                label="graceful-cancel",
            )

        self.assertEqual(tr.block0_bytes_remaining, 0)
        self.assertEqual(tr.writes[-1], bytes([CAN]))
        self.assertNotIn(bytes([ACK]), tr.writes)
        self.assertEqual(tr.cancel_io_calls, 0)
        self.assertEqual(tr.reset_pipe_calls, 0)
        self.assertTrue(tr.is_open)
        self.assertEqual((tr._read_timeout_s, tr._write_timeout_s), (90, 15))
        self.assertTrue(any("현재 블록 마무리" in m for m in prog_msgs))

        # Immediate follow-up FS F succeeds on the still-open synchronized handle
        st = sc.query_status()
        self.assertTrue(st.tpu_installed and st.tpu2_installed)

    def test_simulator_develop_linear_raw_and_ir_mismatch_guard(self) -> None:
        sim = SimulatedEpsonScanner()
        ov = sim.scan_overview(dpi=150)
        self.assertEqual(ov.rgb.dtype, np.uint16)
        self.assertIsNone(ov.ir)

        win = sim.scan_window(x_mm=24.0, y_mm=10.0, w_mm=24.0, h_mm=36.0, dpi=300, include_ir=True)
        self.assertEqual(win.rgb.dtype, np.uint16)
        self.assertIsNotNone(win.ir)
        self.assertEqual(win.ir.shape, win.rgb.shape[:2])

        dev16 = develop_film_frame(
            win.rgb,
            RenderParams(film_type="color_negative", ir_dust_removal=True),
            raw_ir=win.ir,
            dpi=win.dpi,
            output_16bit=True,
        )
        self.assertEqual(dev16.dtype, np.uint16)

        lin16 = prepare_linear_raw_frame(win.rgb, rotation_deg=0, flip_horizontal=False)
        self.assertEqual(lin16.dtype, np.uint16)

        half_ir = win.ir[::2, ::2].copy()
        dev_mismatch = develop_film_frame(
            win.rgb,
            RenderParams(film_type="color_negative", ir_dust_removal=True),
            raw_ir=half_ir,
            dpi=win.dpi,
            output_16bit=False,
        )
        self.assertEqual(dev_mismatch.dtype, np.uint8)

    def test_focus_sharpness_peaks_at_3mm(self) -> None:
        sim = SimulatedEpsonScanner()
        scores = {}
        for h_mm in (1.0, 2.0, 3.0, 4.0, 5.0):
            crop = sim.scan_focus_crop(36.0, 28.0, crop_mm=8.0, dpi=1200, holder_height_mm=h_mm)
            scores[h_mm] = compute_laplacian_variance(crop.rgb)
            self.assertGreater(compute_tenengrad_score(crop.rgb), 0.0)
        self.assertGreater(scores[3.0], scores[2.0])
        self.assertGreater(scores[3.0], scores[4.0])
        self.assertGreater(scores[2.0], scores[1.0])
        self.assertGreater(scores[4.0], scores[5.0])

    def test_develop_overview_preview_negative(self) -> None:
        raw = np.full((120, 180, 3), 62000, dtype=np.uint16)  # bare glass
        raw[15:105, 15:165] = (800, 700, 600)  # black holder plastic
        raw[30:90, 35:145] = (38000, 23000, 16000)  # orange C-41 film base
        raw[40:80, 55:125] = (14000, 10000, 7500)  # denser negative subject
        prev = develop_overview_preview(raw, film_type="color_negative")
        self.assertEqual(prev.dtype, np.uint8)
        self.assertEqual(prev.shape, (120, 180, 3))
        self.assertGreater(int(prev[40:80, 55:125].mean()), int(prev[30:90, 35:45].mean()) + 20)
        self.assertLess(int(prev[0:10, 0:10].max()), 80)

    def test_fine_rotation_orientation_and_linear_raw(self) -> None:
        # Sharp high-contrast 16-bit pattern to exercise cubic ringing clamping & border fill/crop
        img16 = np.zeros((160, 220, 3), dtype=np.uint16)
        img16[20:140, 30:190] = 65535
        img16[60:100, 90:130] = 12000

        bf = apply_frame_orientation(img16, rotation_deg=0, fine_rotation_deg=3.5, flip_horizontal=False, border_mode="black_fill")
        self.assertEqual(bf.dtype, np.uint16)
        self.assertEqual(bf.shape, img16.shape)
        self.assertEqual(int(bf[0, 0, 0]), 0)
        self.assertGreater(int(bf[80, 50, 0]), 60000)

        ac = apply_frame_orientation(img16, rotation_deg=0, fine_rotation_deg=3.5, flip_horizontal=False, border_mode="auto_crop")
        self.assertEqual(ac.dtype, np.uint16)
        self.assertLess(ac.shape[0], img16.shape[0])
        self.assertLess(ac.shape[1], img16.shape[1])
        self.assertGreaterEqual(ac.shape[0], 8)
        self.assertGreaterEqual(ac.shape[1], 8)

        # Verify no black border wedge survives inside auto_crop on a solid bright frame
        solid16 = np.full((160, 220, 3), 50000, dtype=np.uint16)
        solid_ac = apply_frame_orientation(solid16, fine_rotation_deg=4.0, border_mode="auto_crop")
        self.assertGreater(int(solid_ac.min()), 40000)

        # Consistency between prepare_linear_raw_frame and develop_film_frame across rotation + fine angle + crop mode
        sim = SimulatedEpsonScanner()
        win = sim.scan_window(x_mm=24.0, y_mm=10.0, w_mm=24.0, h_mm=36.0, dpi=300, include_ir=False)
        for mode in ("black_fill", "auto_crop"):
            params = RenderParams(
                film_type="color_negative",
                ir_dust_removal=False,
                rotation_deg=90,
                fine_rotation_deg=2.5,
                flip_horizontal=True,
                rotation_crop_mode=mode,
            )
            lin16 = prepare_linear_raw_frame(
                win.rgb,
                rotation_deg=params.rotation_deg,
                flip_horizontal=params.flip_horizontal,
                fine_rotation_deg=params.fine_rotation_deg,
                border_mode=params.rotation_crop_mode,
            )
            dev16 = develop_film_frame(win.rgb, params, raw_ir=None, dpi=win.dpi, output_16bit=True)
            self.assertEqual(lin16.dtype, np.uint16)
            self.assertEqual(lin16.shape, dev16.shape)
            if mode == "auto_crop":
                self.assertLess(lin16.shape[0], win.rgb.shape[1])
                self.assertLess(lin16.shape[1], win.rgb.shape[0])
            else:
                self.assertEqual(lin16.shape[:2], (win.rgb.shape[1], win.rgb.shape[0]))

    def test_straighten_math_and_noritsu_helpers(self) -> None:
        # Straighten delta: <8 px ignored, horizontal/vertical snap, direction invariance, ±15° clamp
        self.assertIsNone(compute_straighten_delta_deg(3.0, 4.0))
        d_h1 = compute_straighten_delta_deg(100.0, 10.0)
        d_h2 = compute_straighten_delta_deg(-100.0, -10.0)
        self.assertEqual(d_h1, -5.7)
        self.assertEqual(d_h2, -5.7)
        self.assertEqual(compute_straighten_delta_deg(10.0, 100.0), 5.7)
        self.assertEqual(compute_straighten_delta_deg(-10.0, -100.0), 5.7)
        self.assertEqual(compute_straighten_delta_deg(100.0, 60.0), -15.0)
        self.assertEqual(compute_straighten_delta_deg(60.0, 100.0), 15.0)

        # Noritsu key mapping (1..9, Shift ±5, shifted top-row symbols, Ctrl ignored)
        ev_map = [
            (Qt.Key_7, Qt.NoModifier, ("c", -1)),
            (Qt.Key_8, Qt.NoModifier, ("m", -1)),
            (Qt.Key_9, Qt.NoModifier, ("y", -1)),
            (Qt.Key_4, Qt.NoModifier, ("c", 1)),
            (Qt.Key_5, Qt.NoModifier, ("m", 1)),
            (Qt.Key_6, Qt.NoModifier, ("y", 1)),
            (Qt.Key_1, Qt.NoModifier, ("d", -1)),
            (Qt.Key_2, Qt.NoModifier, ("reset", 0)),
            (Qt.Key_3, Qt.NoModifier, ("d", 1)),
            (Qt.Key_4, Qt.ShiftModifier, ("c", 5)),
            (Qt.Key_Dollar, Qt.ShiftModifier, ("c", 5)),
            (Qt.Key_Exclam, Qt.ShiftModifier, ("d", -5)),
            (Qt.Key_At, Qt.ShiftModifier, ("reset", 0)),
            (Qt.Key_4, Qt.ControlModifier, None),
        ]
        for key, mod, expected in ev_map:
            ev = QKeyEvent(QEvent.KeyPress, key, mod)
            self.assertEqual(parse_noritsu_key_event(ev, check_focus=False), expected)

        # apply_cmyd_delta clamping [-50, +50] and reset
        p = RenderParams()
        p = apply_cmyd_delta(p, "c", 48)
        p = apply_cmyd_delta(p, "c", 10)
        self.assertEqual(p.cmy_c, 50)
        p = apply_cmyd_delta(p, "d", -60)
        self.assertEqual(p.cmy_d, -50)
        p = apply_cmyd_delta(p, "m", 5)
        p = apply_cmyd_delta(p, "y", -3)
        self.assertEqual((p.cmy_m, p.cmy_y), (5, -3))
        p_rst = apply_cmyd_delta(p, "reset", 0)
        self.assertEqual((p_rst.cmy_c, p_rst.cmy_m, p_rst.cmy_y, p_rst.cmy_d), (0, 0, 0, 0))

    def test_overview_grading_and_annotations(self) -> None:
        box = FrameBox(index=1, x_mm=20.0, y_mm=20.0, w_mm=50.0, h_mm=50.0, enabled=True)
        self.assertEqual(build_frame_annotation(box, None), "F1")
        p = RenderParams(rotation_deg=90, fine_rotation_deg=1.5, cmy_c=2, cmy_d=-1, exposure_ev=0.35)
        ann = build_frame_annotation(box, p)
        self.assertIn("F1", ann)
        self.assertIn("↻90°", ann)
        self.assertIn("+1.5°", ann)
        self.assertIn("C+2", ann)
        self.assertIn("D-1", ann)
        self.assertIn("SLD", ann)

        base = np.full((100, 100, 3), 120, dtype=np.uint8)
        graded, anns = render_graded_overview(
            base,
            None,
            [box],
            {1: RenderParams(cmy_c=10, cmy_d=-6)},
            bed_w_mm=100.0,
            bed_h_mm=100.0,
            film_type="color_negative",
        )
        self.assertEqual(graded.shape, base.shape)
        self.assertEqual(anns[1], "F1 C+10 D-6")
        # Inside ROI changed (red reduced by +C, brightness raised by -D), outside ROI untouched
        self.assertTrue(np.array_equal(graded[0:10, 0:10], base[0:10, 0:10]))
        self.assertFalse(np.array_equal(graded[30:60, 30:60], base[30:60, 30:60]))
        self.assertGreater(int(graded[45, 45, 1]), int(graded[45, 45, 0]))

    def test_rotated_frame_aabb_and_crop_alignment(self) -> None:
        from PyQt5.QtGui import QImage
        from epson_studio.frame_geometry import (
            compute_rotated_aabb_mm,
            extract_rotated_scan_result,
            frame_center_mm,
            frame_corners_mm,
        )
        from epson_studio.models import ScanResult

        # Default backwards compatibility
        b0 = FrameBox(1, 10.0, 20.0, 24.0, 36.0, True)
        self.assertEqual(b0.rotation_deg, 0.0)

        bed_w, bed_h = 149.0, 246.0
        dpi = 300
        px_per_mm = dpi / 25.4

        for rot_deg, bx, by in ((18.0, 60.0, 80.0), (-22.0, 4.0, 8.0)):
            box = FrameBox(2, bx, by, 24.0, 36.0, True, rotation_deg=rot_deg)
            ax, ay, aw, ah = compute_rotated_aabb_mm(box, bed_w, bed_h, dpi)
            # Clamped inside bed bounds
            self.assertGreaterEqual(ax, 0.0)
            self.assertGreaterEqual(ay, 0.0)
            self.assertLessEqual(ax + aw, bed_w + 1e-6)
            self.assertLessEqual(ay + ah, bed_h + 1e-6)

            # Interior frame AABB encloses all 4 rotated corners
            if bx > 20.0 and by > 20.0:
                for cx_k, cy_k in frame_corners_mm(box):
                    self.assertGreaterEqual(cx_k, ax)
                    self.assertLessEqual(cx_k, ax + aw)
                    self.assertGreaterEqual(cy_k, ay)
                    self.assertLessEqual(cy_k, ay + ah)

            # Build synthetic 16-bit RGB + IR bed containing tilted asymmetric target
            bed_w_px = mm_to_epson_px(bed_w, dpi)
            bed_h_px = mm_to_epson_px(bed_h, dpi)
            bed_rgb = np.zeros((bed_h_px, bed_w_px, 3), dtype=np.uint16)
            bed_ir = np.full((bed_h_px, bed_w_px), 60000, dtype=np.uint16)

            fcx, fcy = frame_center_mm(box)
            rad = np.deg2rad(rot_deg)
            cos_a, sin_a = float(np.cos(rad)), float(np.sin(rad))

            def _to_bed_px(lx_mm: float, ly_mm: float) -> tuple[float, float]:
                mx = fcx + lx_mm * cos_a - ly_mm * sin_a
                my = fcy + lx_mm * sin_a + ly_mm * cos_a
                return (mx * px_per_mm, my * px_per_mm)

            # Top half bright (50000), bottom half dark (12000) in frame local coords
            top_poly = np.array(
                [_to_bed_px(-12, -18), _to_bed_px(12, -18), _to_bed_px(12, 0), _to_bed_px(-12, 0)],
                dtype=np.int32,
            )
            bot_poly = np.array(
                [_to_bed_px(-12, 0), _to_bed_px(12, 0), _to_bed_px(12, 18), _to_bed_px(-12, 18)],
                dtype=np.int32,
            )
            cv2.fillConvexPoly(bed_rgb, top_poly, (50000, 48000, 46000))
            cv2.fillConvexPoly(bed_rgb, bot_poly, (12000, 14000, 16000))

            # Place a distinct RGB + IR dust speck at local (+6mm, -9mm) (upper-right quadrant)
            sx_px, sy_px = _to_bed_px(6.0, -9.0)
            cv2.circle(bed_rgb, (int(round(sx_px)), int(round(sy_px))), 5, (5000, 5000, 5000), -1)
            cv2.circle(bed_ir, (int(round(sx_px)), int(round(sy_px))), 5, 10000, -1)

            x0_p = mm_to_epson_px(ax, dpi)
            y0_p = mm_to_epson_px(ay, dpi)
            w_p = min(bed_w_px - x0_p, mm_to_epson_px(aw, dpi))
            h_p = min(bed_h_px - y0_p, mm_to_epson_px(ah, dpi))
            sub_rgb = bed_rgb[y0_p : y0_p + h_p, x0_p : x0_p + w_p].copy()
            sub_ir = bed_ir[y0_p : y0_p + h_p, x0_p : x0_p + w_p].copy()

            raw_res = ScanResult(
                rgb=sub_rgb, ir=sub_ir, dpi=dpi, bit_depth=16,
                width_px=w_p, height_px=h_p,
                x_mm=ax, y_mm=ay, w_mm=w_p / px_per_mm, h_mm=h_p / px_per_mm,
            )
            out = extract_rotated_scan_result(raw_res, box)
            exp_w = mm_to_epson_px(box.w_mm, dpi)
            exp_h = mm_to_epson_px(box.h_mm, dpi)
            self.assertEqual(out.rgb.shape[:2], (exp_h, exp_w))
            self.assertEqual(out.rgb.dtype, np.uint16)
            self.assertIsNotNone(out.ir)
            assert out.ir is not None
            self.assertEqual(out.ir.shape[:2], (exp_h, exp_w))
            self.assertEqual(out.ir.dtype, np.uint16)
            self.assertAlmostEqual(float(out.stitch_info["pre_rotated_deg"]), rot_deg, places=2)

            # Top half must be bright and bottom half dark (verifies exact straightening sign)
            self.assertGreater(float(out.rgb[exp_h // 4, exp_w // 4, 0]), 40000.0)
            self.assertLess(float(out.rgb[(3 * exp_h) // 4, exp_w // 2, 0]), 22000.0)

            # IR speck must align with upright RGB marker in upper-right quadrant (+6mm, -9mm)
            exp_sx = int(round(exp_w * 0.5 + 6.0 * px_per_mm))
            exp_sy = int(round(exp_h * 0.5 - 9.0 * px_per_mm))
            self.assertLess(int(out.rgb[exp_sy, exp_sx, 0]), 15000)
            self.assertLess(int(out.ir[exp_sy, exp_sx]), 20000)

    def test_scan_window_coordinate_interlock(self) -> None:
        from PyQt5.QtGui import QImage
        from epson_studio.frame_geometry import (
            ScanCoordinateError,
            validate_rotated_frame_scan_window,
            validate_scan_window_mm,
        )
        from epson_studio.gui.workers import FlatbedScanWorker

        # 1. validate_scan_window_mm unit checks
        self.assertEqual(
            validate_scan_window_mm(10.0, 20.0, 24.0, 36.0, 149.0, 246.0, option_unit="tpu"),
            (10.0, 20.0, 24.0, 36.0),
        )
        for bad in (
            (-1.0, 10.0, 24.0, 36.0),
            (10.0, -0.5, 24.0, 36.0),
            (10.0, 10.0, 0.0, 36.0),
            (10.0, 10.0, 24.0, -5.0),
            (130.0, 10.0, 24.0, 36.0),
            (10.0, 220.0, 24.0, 36.0),
            (float("nan"), 10.0, 24.0, 36.0),
        ):
            with self.assertRaises(ScanCoordinateError):
                validate_scan_window_mm(*bad, 149.0, 246.0, option_unit="tpu")

        # 2. EpsonScanner.scan_window blocks invalid coordinates before ANY transport write / FS W
        class _WriteSpyTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self.writes: list[bytes] = []

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def write(self, data: bytes) -> int:
                self.writes.append(bytes(data))
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                return b""

        tr = _WriteSpyTransport()
        sc = EpsonScanner(tr)
        sc.open()
        sc.query_identity = lambda: None  # type: ignore[method-assign]
        for bad_unit, bx, by, bw, bh in (
            ("tpu", -2.0, 10.0, 24.0, 36.0),
            ("tpu", 140.0, 10.0, 24.0, 36.0),
            ("tpu2", 190.0, 10.0, 24.0, 36.0),
            ("flatbed", 10.0, 290.0, 24.0, 20.0),
        ):
            with self.assertRaises(ScanCoordinateError):
                sc.scan_window(bx, by, bw, bh, dpi=300, include_ir=False, option_unit=bad_unit)
        self.assertEqual(tr.writes, [])

        # 3. Rotated frame interlock rejects edge-clipped & oversized AABBs before calling scan_window
        edge_box = FrameBox(1, 2.0, 4.0, 24.0, 36.0, True, rotation_deg=-25.0)
        with self.assertRaises(ScanCoordinateError):
            validate_rotated_frame_scan_window(edge_box, 149.0, 246.0, 300, option_unit="tpu")

        oversize_box = FrameBox(2, 60.0, 80.0, 10.0, 60.0, True, rotation_deg=45.0)
        with self.assertRaises(ScanCoordinateError):
            validate_rotated_frame_scan_window(oversize_box, 149.0, 246.0, 300, option_unit="tpu")

        scan_calls: list = []

        class _NoCallSim(SimulatedEpsonScanner):
            def scan_window(self, *args, **kwargs):
                scan_calls.append((args, kwargs))
                return super().scan_window(*args, **kwargs)

        _ensure_qapp()
        finished_events: list[tuple[str, bool, str]] = []
        worker = FlatbedScanWorker(
            _NoCallSim(),
            "scan_frames",
            frames=[edge_box],
            scan_cfg={"dpi": 300, "include_ir": False, "option_unit": "tpu"},
        )
        worker.finishedTask.connect(lambda act, ok, msg: finished_events.append((act, ok, msg)))
        worker.run()
        QCoreApplication.processEvents()

        self.assertEqual(scan_calls, [])
        self.assertEqual(len(finished_events), 1)
        self.assertFalse(finished_events[0][1])
        self.assertIn("[좌표 안전차단]", finished_events[0][2])

    def test_ir_mode_transition_settle_delays_and_status_146_retry(self) -> None:
        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        expected_rgb = np.zeros((h_px, w_px, 3), dtype="<u2")
        expected_ir = np.full((h_px, w_px), 50000, dtype="<u2")
        fss_params = bytes(64)
        hdr_rgb = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        blk_rgb = expected_rgb.tobytes() + b"\x00"
        hdr_146 = bytes.fromhex("0292000000000000000000000000")
        hdr_ir = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 2, 1, 0)
        blk_ir = expected_ir.tobytes() + b"\x00"
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")
        fsf_warm = bytes.fromhex("0300c000000000000080000000000000")

        for warm_flag in (False, True):
            timeline: list[tuple[str, object]] = []

            class _IrSettleTransport(EpsonTransport):
                def __init__(self) -> None:
                    super().__init__()
                    self._open = False
                    self._rx = bytearray()
                    self._fsg_count = 0
                    self._fsf_count = 0

                @property
                def is_open(self) -> bool:
                    return self._open

                def open(self) -> EpsonDeviceSummary:
                    self._open = True
                    self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                    return self.summary

                def close(self) -> None:
                    self._open = False

                def write(self, data: bytes) -> int:
                    payload = bytes(data)
                    if payload == CMD_FS_GET_PARAMS:
                        timeline.append(("FS_S", None))
                        self._rx.extend(fss_params)
                    elif payload == CMD_ESC_ENABLE_IR:
                        timeline.append(("ESC_HASH", None))
                        self._rx.append(ACK)
                    elif payload == CMD_FS_SET_PARAMS:
                        timeline.append(("FS_W", None))
                        self._rx.append(ACK)
                    elif len(payload) in (32, 64):
                        self._rx.append(ACK)
                    elif payload == CMD_FS_STATUS:
                        self._fsf_count += 1
                        if warm_flag and self._fsf_count == 1:
                            self._rx.extend(fsf_warm)
                        else:
                            self._rx.extend(fsf_ready)
                    elif payload == CMD_FS_SCAN:
                        self._fsg_count += 1
                        if self._fsg_count == 1:
                            timeline.append(("FS_G_RGB", None))
                            self._rx.extend(hdr_rgb)
                            self._rx.extend(blk_rgb)
                        elif self._fsg_count == 2:
                            timeline.append(("FS_G_IR_146", None))
                            self._rx.extend(hdr_146)
                        else:
                            timeline.append(("FS_G_IR_OK", None))
                            self._rx.extend(hdr_ir)
                            self._rx.extend(blk_ir)
                    return len(payload)

                def read(self, size: int, exact: bool = False) -> bytes:
                    out = bytes(self._rx[:size])
                    del self._rx[:size]
                    return out

            tr = _IrSettleTransport()
            sc = EpsonScanner(tr)
            sc.open()
            sc.query_identity = lambda: None  # type: ignore[method-assign]
            sc._settle_delay = lambda secs, cancel_event=None: timeline.append(("DELAY", float(secs)))  # type: ignore[method-assign]
            orig_wait = sc.wait_until_warm
            sc.wait_until_warm = lambda **kw: orig_wait(poll_interval_s=0.001, **kw)  # type: ignore[method-assign]

            res = sc.scan_window(10.0, 20.0, 2.0, 2.0, dpi=300, include_ir=True, option_unit="tpu")
            self.assertIsNotNone(res.ir)
            assert res.ir is not None
            self.assertEqual(res.rgb.shape, (h_px, w_px, 3))
            self.assertEqual(res.ir.shape, (h_px, w_px))

            # Verify >= 0.5s settle before ESC #, >= 0.5s settle after ESC # before IR FS W, and 0.5..1.0s on status=146 retry
            idx_rgb_done = next(i for i, e in enumerate(timeline) if e[0] == "FS_G_RGB")
            idx_esc_hash = next(i for i, e in enumerate(timeline) if e[0] == "ESC_HASH")
            idx_ir_fsw = next(i for i in range(idx_esc_hash + 1, len(timeline)) if timeline[i][0] == "FS_W")
            idx_ir_146 = next(i for i, e in enumerate(timeline) if e[0] == "FS_G_IR_146")
            idx_ir_retry_esc = next(i for i in range(idx_ir_146 + 1, len(timeline)) if timeline[i][0] == "ESC_HASH")

            pre_delays = [float(v) for k, v in timeline[idx_rgb_done:idx_esc_hash] if k == "DELAY"]
            post_delays = [float(v) for k, v in timeline[idx_esc_hash:idx_ir_fsw] if k == "DELAY"]
            retry_delays = [float(v) for k, v in timeline[idx_ir_146:idx_ir_retry_esc] if k == "DELAY"]

            self.assertTrue(any(d >= 0.5 for d in pre_delays), f"Expected >=0.5s pre-unlock delay, got {pre_delays}")
            self.assertTrue(
                any(0.1 <= d <= 0.25 for d in post_delays),
                f"Expected 0.1..0.25s post-unlock delay, got {post_delays}",
            )
            self.assertTrue(any(d >= 2.5 for d in retry_delays), f"Expected >=2.5s status=146 retry delay, got {retry_delays}")

    def test_inter_cut_post_ir_cooldown_and_rgb_status_146_retry(self) -> None:
        self.assertGreaterEqual(EpsonScanner.POST_IR_COOLDOWN_DELAY_S, 2.0)
        self.assertGreaterEqual(EpsonScanner.STATUS_146_RETRY_DELAY_S, 2.5)
        self.assertGreaterEqual(EpsonScanner.REOPEN_RECOVERY_DELAY_S, 1.5)

        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        hdr_rgb = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        blk_rgb = np.zeros((h_px, w_px, 3), dtype="<u2").tobytes() + b"\x00"
        hdr_146 = bytes.fromhex("0292000000000000000000000000")
        hdr_ir = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 2, 1, 0)
        blk_ir = np.full((h_px, w_px), 50000, dtype="<u2").tobytes() + b"\x00"
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")
        fss_params = bytes(64)

        timeline: list[tuple[str, float]] = []

        class _TwoCutMock(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._fsg_count = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_GET_PARAMS:
                    self._rx.extend(fss_params)
                elif payload in (CMD_ESC_ENABLE_IR, CMD_FS_SET_PARAMS) or len(payload) in (32, 64):
                    self._rx.append(ACK)
                elif payload == CMD_FS_STATUS:
                    self._rx.extend(fsf_ready)
                elif payload == CMD_FS_SCAN:
                    self._fsg_count += 1
                    if self._fsg_count == 1:
                        timeline.append(("CUT1_RGB", 0.0))
                        self._rx.extend(hdr_rgb)
                        self._rx.extend(blk_rgb)
                    elif self._fsg_count == 2:
                        timeline.append(("CUT1_IR", 0.0))
                        self._rx.extend(hdr_ir)
                        self._rx.extend(blk_ir)
                    elif self._fsg_count == 3:
                        timeline.append(("CUT2_RGB_146", 0.0))
                        self._rx.extend(hdr_146)
                    else:
                        timeline.append(("CUT2_RGB_OK", 0.0))
                        self._rx.extend(hdr_rgb)
                        self._rx.extend(blk_rgb)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        sc = EpsonScanner(_TwoCutMock())
        sc.open()
        sc.query_identity = lambda: None  # type: ignore[method-assign]
        sc._settle_delay = lambda secs, cancel_event=None: timeline.append(("DELAY", float(secs)))  # type: ignore[method-assign]

        sc.scan_window(10.0, 20.0, 2.0, 2.0, dpi=300, include_ir=True, option_unit="tpu")
        sc.scan_window(10.0, 40.0, 2.0, 2.0, dpi=300, include_ir=False, option_unit="tpu")

        idx_ir1 = next(i for i, e in enumerate(timeline) if e[0] == "CUT1_IR")
        idx_rgb2_146 = next(i for i, e in enumerate(timeline) if e[0] == "CUT2_RGB_146")
        idx_rgb2_ok = next(i for i, e in enumerate(timeline) if e[0] == "CUT2_RGB_OK")
        cooldown_delays = [v for k, v in timeline[idx_ir1:idx_rgb2_146] if k == "DELAY"]
        retry_delays = [v for k, v in timeline[idx_rgb2_146:idx_rgb2_ok] if k == "DELAY"]
        self.assertTrue(any(d >= 1.9 for d in cooldown_delays), f"Expected ~2.0s post-IR cooldown, got {cooldown_delays}")
        self.assertTrue(any(d >= 2.5 for d in retry_delays), f"Expected >=2.5s RGB status=146 retry delay, got {retry_delays}")

    def test_recover_stuck_session_reopen_handle_fallback(self) -> None:
        real_v700_fs_f = bytes.fromhex("0100c000000000000080000000000000")
        events: list[tuple[str, float]] = []

        class _ReopenRecoveryTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._reopened = False
                self._reset_calls = 0
                self._rx = bytearray()

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                events.append(("open", time.monotonic()))
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan3", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False
                events.append(("close", time.monotonic()))

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def reset_pipe(self) -> bool:
                self._reset_calls += 1
                events.append(("reset_pipe", time.monotonic()))
                return False

            def reopen(self, delay_s: float = 1.5, cancel_event=None) -> EpsonDeviceSummary:
                events.append(("reopen_delay", float(delay_s)))
                self.close()
                self._reopened = True
                return self.open()

            def write(self, data: bytes) -> int:
                if not self._reopened:
                    self.close()
                    raise EpsonTransportError("Epson USB 쓰기 실패 (WinError=995)", winerror=995)
                if data == CMD_FS_STATUS:
                    self._rx.extend(real_v700_fs_f)
                elif data == bytes([CAN]):
                    self._rx.append(ACK)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self._reopened:
                    self.close()
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=995)", winerror=995)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # Sub-case 1: non-destructive Stage 2 reopen_handle recovers WITHOUT calling reset_pipe()
        tr = _ReopenRecoveryTransport()
        sc = EpsonScanner(tr)
        sc.open()
        self.assertTrue(sc.recover_stuck_session())
        self.assertEqual(tr._reset_calls, 0)
        self.assertTrue(tr.is_open)
        reopen_delays = [v for k, v in events if k == "reopen_delay"]
        self.assertTrue(reopen_delays and reopen_delays[0] >= 1.5)

        # Sub-case 2: if reopen_handle still fails, Stage 3 reset_pipe() runs AFTER reopen_handle as last resort
        events2: list[tuple[str, float]] = []

        class _ResetLastResortTransport(_ReopenRecoveryTransport):
            def __init__(self) -> None:
                super().__init__()
                self._pipe_reset_done = False

            def reset_pipe(self) -> bool:
                self._reset_calls += 1
                self._pipe_reset_done = True
                events2.append(("reset_pipe", time.monotonic()))
                return True

            def reopen(self, delay_s: float = 1.5, cancel_event=None) -> EpsonDeviceSummary:
                events2.append(("reopen_delay", float(delay_s)))
                self.close()
                self._reopened = True
                return self.open()

            def write(self, data: bytes) -> int:
                if not self._pipe_reset_done:
                    raise EpsonTransportError("Epson USB 쓰기 실패 (WinError=995)", winerror=995)
                if data == CMD_FS_STATUS:
                    self._rx.extend(real_v700_fs_f)
                elif data == bytes([CAN]):
                    self._rx.append(ACK)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self._pipe_reset_done:
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=995)", winerror=995)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr2 = _ResetLastResortTransport()
        sc2 = EpsonScanner(tr2)
        sc2.open()
        self.assertTrue(sc2.recover_stuck_session())
        self.assertEqual(tr2._reset_calls, 1)
        idx_reopen = next(i for i, e in enumerate(events2) if e[0] == "reopen_delay")
        idx_reset = next(i for i, e in enumerate(events2) if e[0] == "reset_pipe")
        self.assertLess(idx_reopen, idx_reset)

    def test_ir_fsg_desync_header_immediate_resync_and_retry(self) -> None:
        w_px = mm_to_epson_px(4.0, 300)
        h_px = mm_to_epson_px(4.0, 300)
        expected_ir = np.full((h_px, w_px), 42000, dtype="<u2")
        hdr_ok = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 2, 1, 0)
        blk_ok = expected_ir.tobytes() + b"\x00"
        desync_14b = bytes.fromhex("0200000000000000000002120100")
        short_4b = bytes.fromhex("02120100")

        for bad_reply in (desync_14b, short_4b):
            events: list[str] = []

            class _DesyncIrTransport(EpsonTransport):
                def __init__(self) -> None:
                    super().__init__()
                    self._open = False
                    self._rx = bytearray()
                    self._fsg_calls = 0

                @property
                def is_open(self) -> bool:
                    return self._open

                def open(self) -> EpsonDeviceSummary:
                    self._open = True
                    self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                    return self.summary

                def close(self) -> None:
                    self._open = False

                def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                    return

                def write(self, data: bytes) -> int:
                    payload = bytes(data)
                    if payload == CMD_FS_GET_PARAMS:
                        self._rx.extend(bytes(64))
                    elif payload == CMD_ESC_ENABLE_IR:
                        events.append("ESC_HASH")
                        self._rx.append(ACK)
                    elif payload == CMD_FS_SET_PARAMS:
                        events.append("FS_W")
                        self._rx.append(ACK)
                    elif len(payload) in (32, 64):
                        self._rx.append(ACK)
                    elif payload == bytes([CAN]):
                        events.append("CAN")
                        self._rx.extend(short_4b)
                    elif payload == CMD_FS_SCAN:
                        self._fsg_calls += 1
                        if self._fsg_calls == 1:
                            events.append("FS_G_BAD")
                            self._rx.extend(bad_reply)
                        else:
                            events.append("FS_G_OK")
                            self._rx.extend(hdr_ok)
                            self._rx.extend(blk_ok)
                    return len(payload)

                def read(self, size: int, exact: bool = False) -> bytes:
                    if size == 70147:
                        raise AssertionError("Must NEVER block reading 70147 bytes from desynced FS G header!")
                    out = bytes(self._rx[:size])
                    del self._rx[:size]
                    return out

            sc = EpsonScanner(_DesyncIrTransport())
            sc.open()
            sc._settle_delay = lambda secs, cancel_event=None: events.append(f"DELAY:{secs}")  # type: ignore[method-assign]
            raw = sc._run_esci2_pass(
                x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
                color_mode="ir", film_type="color_negative",
                cancel_event=None, progress_cb=None, label="mock-desync-ir",
            )
            np.testing.assert_array_equal(unpack_epson_16bit_ir(raw, w_px, h_px), expected_ir)
            self.assertIn("CAN", events)
            self.assertEqual(events.count("ESC_HASH"), 2)
            self.assertEqual(events.count("FS_W"), 2)
            self.assertIn("FS_G_BAD", events)
            self.assertIn("FS_G_OK", events)


class TestEpsonStudioGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)

    def test_canvas_presets_and_focus_dialog(self) -> None:
        canvas = FlatbedCanvasWidget()
        self.assertTrue(canvas.is_landscape())
        canvas.resize(800, 480)
        boxes = build_epson_holder_preset("v700_35mm_12")
        self.assertEqual(len(boxes), 12)
        self.assertEqual(len(build_epson_holder_preset("v700_120_6x6")), 3)
        canvas.set_frames(boxes, select_idx=0)
        self.assertFalse(canvas.grab().isNull())

        for land in (True, False):
            canvas.set_landscape(land)
            bed = canvas._bed_rect()
            b = boxes[0]
            rect = canvas._box_to_rect(b, bed)
            tl_mm = canvas._px_to_mm(rect.topLeft(), bed)
            br_mm = canvas._px_to_mm(rect.bottomRight(), bed)
            if land:
                self.assertAlmostEqual(tl_mm.y(), b.x_mm * 0 + b.y_mm, places=1)
                self.assertAlmostEqual(br_mm.x(), b.x_mm, places=1)
            else:
                self.assertAlmostEqual(tl_mm.x(), b.x_mm, places=1)
                self.assertAlmostEqual(tl_mm.y(), b.y_mm, places=1)

        dlg = FocusCalibrationDialog(scanner=SimulatedEpsonScanner(), usb_lock=threading.Lock())
        dlg.record_measurement(FocusMeasurement(2.0, 12.0, 4.0, 3200))
        dlg.record_measurement(FocusMeasurement(3.0, 45.0, 14.0, 3200))
        dlg.record_measurement(FocusMeasurement(4.0, 19.0, 6.0, 3200))
        best = find_best_focus_measurement(dlg.measurements)
        self.assertIsNotNone(best)
        self.assertEqual(best.height_mm, 3.0)
        chart = SharpnessChartWidget()
        chart.set_measurements(dlg.measurements)
        self.assertFalse(chart.grab().isNull())
        dlg.close()

    def test_main_window_e2e_simulation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=False, auto_connect=False, settings=s)
            try:
                win._chk_sim.setChecked(True)
                win._edit_dir.setText(tmpdir)
                ov = win.sim_scanner.scan_overview(dpi=150)
                win._on_overview_ready(ov)
                box = win._canvas.frames[0]
                fr = win.sim_scanner.scan_window(box.x_mm, box.y_mm, box.w_mm, box.h_mm, dpi=300, include_ir=True)
                win._on_frame_scanned(box.index, fr)
                self.assertIn(box.index, win._scanned_frames)
                QCoreApplication.processEvents()
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_focus_cal_dialog_cancel_and_close_safety(self) -> None:
        started = threading.Event()
        cancel_seen = threading.Event()
        cancelled_io = threading.Event()

        class _SlowCancelScanner(SimulatedEpsonScanner):
            def cancel_pending_io(self) -> None:
                cancelled_io.set()

            def scan_focus_crop(self, *args, cancel_event=None, progress_cb=None, **kwargs):
                started.set()
                if progress_cb:
                    progress_cb(0.2, "크롭 스캔 대기")
                if cancel_event is not None:
                    cancel_event.wait(3.0)
                    if cancel_event.is_set():
                        cancel_seen.set()
                        raise InterruptedError("중단됨")
                return super().scan_focus_crop(*args, cancel_event=cancel_event, progress_cb=progress_cb, **kwargs)

        dlg = FocusCalibrationDialog(scanner=_SlowCancelScanner(), usb_lock=threading.Lock())
        dlg._on_scan_clicked()
        self.assertTrue(started.wait(2.0))
        self.assertTrue(dlg._btn_cancel.isEnabled())
        dlg.close()
        QCoreApplication.processEvents()
        self.assertTrue(cancel_seen.is_set())
        self.assertFalse(cancelled_io.is_set())
        self.assertIsNone(dlg._worker)

    def test_main_window_wave2_e2e_optics_noritsu_rotation_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_w2.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            exported: list[tuple[int, str]] = []
            failed: list[tuple[int, str]] = []
            win._export_worker.frameExported.connect(lambda idx, paths: exported.append((idx, paths)))
            win._export_worker.exportFailed.connect(lambda idx, err: failed.append((idx, err)))

            def _wait_exports(target_count: int, timeout_s: float = 10.0) -> None:
                deadline = time.monotonic() + timeout_s
                while len(exported) + len(failed) < target_count and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.02)
                QCoreApplication.processEvents()

            try:
                win._edit_dir.setText(tmpdir)
                win._edit_prefix.setText("w2test")

                # 1. Scan source switching: tpu -> tpu2 -> flatbed -> tpu
                win._combo_dpi.setCurrentIndex(win._combo_dpi.findData(6400))
                self.assertEqual(int(win._combo_dpi.currentData()), 6400)
                self.assertTrue(win._chk_ir.isEnabled())
                self.assertIn("6400", win._canvas._optics_badge_text)
                self.assertIsNone(win._canvas._sub_rect_mm)

                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu2"))
                self.assertAlmostEqual(win._canvas.bed_width_mm, 203.2, places=1)
                self.assertAlmostEqual(win._canvas.bed_height_mm, 254.0, places=1)
                self.assertIn("4800", win._canvas._optics_badge_text)
                self.assertIsNotNone(win._canvas._sub_rect_mm)
                self.assertLessEqual(int(win._combo_dpi.currentData()), 4800)
                self.assertFalse(win._chk_ir.isEnabled())
                self.assertFalse(win._chk_ir.isChecked())

                win._combo_source.setCurrentIndex(win._combo_source.findData("flatbed"))
                self.assertAlmostEqual(win._canvas.bed_width_mm, 215.9, places=1)
                self.assertAlmostEqual(win._canvas.bed_height_mm, 297.18, places=1)
                self.assertIsNotNone(win._canvas._sub_rect_mm)
                self.assertLessEqual(int(win._combo_dpi.currentData()), 4800)
                self.assertFalse(win._chk_ir.isEnabled())

                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu"))
                self.assertTrue(win._chk_ir.isEnabled())
                win._chk_ir.setChecked(True)

                # 2. B&W film IR guard
                win._combo_film.setCurrentIndex(win._combo_film.findData("bw_negative"))
                self.assertFalse(win._chk_ir.isChecked())
                self.assertIn("[IR 안내]", win._log_box.toPlainText())
                win._combo_film.setCurrentIndex(win._combo_film.findData("color_negative"))
                win._chk_ir.setChecked(True)

                # 3. Tab 1 FlatbedGradeBarWidget CMY+D + rotation + holder color lock sync
                win._apply_preset("v700_120_6x6")
                ov = win.sim_scanner.scan_overview(dpi=150, option_unit="tpu")
                win._on_overview_ready(ov)
                f1 = win._canvas.frames[0].index
                win._grade_bar.adjusted.emit("c", 4)
                win._grade_bar.adjusted.emit("d", -2)
                win._grade_bar.rotateDeltaRequested.emit(90)
                win._grade_bar.lockToggled.emit(True)
                QCoreApplication.processEvents()

                p1 = win._develop_panel.get_params(f1)
                self.assertEqual((p1.cmy_c, p1.cmy_d, p1.rotation_deg), (4, -2, 90))
                self.assertIsNotNone(p1.locked_calibration)
                ann1 = win._canvas._frame_annotations.get(f1, "")
                self.assertIn("↻90°", ann1)
                self.assertIn("C+4", ann1)
                self.assertIn("D-2", ann1)

                # 4. Tab 2 fine rotation + ExportWorker ("both" -> tif+jpg, "linear_tif" -> rotated 16-bit TIFF)
                box = win._canvas.frames[0]
                fr = win.sim_scanner.scan_window(box.x_mm, box.y_mm, box.w_mm, box.h_mm, dpi=300, include_ir=True, option_unit="tpu")
                win._combo_fmt.setCurrentIndex(win._combo_fmt.findData("both"))
                win._on_frame_scanned(f1, fr)
                _wait_exports(1)
                self.assertEqual(failed, [])

                # Update fine rotation + auto_crop in Tab 2 and manually re-export "both"
                p_rot = win._develop_panel.get_params(f1)
                p_rot.fine_rotation_deg = 2.5
                p_rot.rotation_crop_mode = "auto_crop"
                win._develop_panel.set_params(f1, p_rot)
                win._develop_panel.exportFrameRequested.emit(f1)
                _wait_exports(2)
                self.assertEqual(failed, [])

                tif_path = os.path.join(tmpdir, "w2test_F01.tif")
                jpg_path = os.path.join(tmpdir, "w2test_F01.jpg")
                self.assertTrue(os.path.isfile(tif_path) and os.path.getsize(tif_path) > 0)
                self.assertTrue(os.path.isfile(jpg_path) and os.path.getsize(jpg_path) > 0)

                # Export "linear_tif" with fine rotation & auto_crop
                win._combo_fmt.setCurrentIndex(win._combo_fmt.findData("linear_tif"))
                win._develop_panel.exportFrameRequested.emit(f1)
                _wait_exports(3)
                self.assertEqual(failed, [])

                lin_path = os.path.join(tmpdir, "w2test_F01_linear.tif")
                self.assertTrue(os.path.isfile(lin_path) and os.path.getsize(lin_path) > 0)
                lin_loaded = cv2.imread(lin_path, cv2.IMREAD_UNCHANGED)
                self.assertIsNotNone(lin_loaded)
                self.assertEqual(lin_loaded.dtype, np.uint16)
                expected_lin = prepare_linear_raw_frame(
                    fr.rgb,
                    rotation_deg=win._develop_panel.effective_params(f1).rotation_deg,
                    flip_horizontal=p_rot.flip_horizontal,
                    fine_rotation_deg=p_rot.fine_rotation_deg,
                    border_mode=p_rot.rotation_crop_mode,
                )
                self.assertEqual(lin_loaded.shape, expected_lin.shape)
                np.testing.assert_array_equal(cv2.cvtColor(lin_loaded, cv2.COLOR_BGR2RGB), expected_lin)
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_focus_cal_dialog_cancel_and_close_safety(self) -> None:
        started = threading.Event()
        cancel_seen = threading.Event()
        cancelled_io = threading.Event()

        class _SlowCancelScanner(SimulatedEpsonScanner):
            def cancel_pending_io(self) -> None:
                cancelled_io.set()

            def scan_focus_crop(self, *args, cancel_event=None, progress_cb=None, **kwargs):
                started.set()
                if progress_cb:
                    progress_cb(0.2, "크롭 스캔 대기")
                if cancel_event is not None:
                    cancel_event.wait(3.0)
                    if cancel_event.is_set():
                        cancel_seen.set()
                        raise InterruptedError("중단됨")
                return super().scan_focus_crop(*args, cancel_event=cancel_event, progress_cb=progress_cb, **kwargs)

        dlg = FocusCalibrationDialog(scanner=_SlowCancelScanner(), usb_lock=threading.Lock())
        dlg._on_scan_clicked()
        self.assertTrue(started.wait(2.0))
        self.assertTrue(dlg._btn_cancel.isEnabled())
        dlg.close()
        QCoreApplication.processEvents()
        self.assertTrue(cancel_seen.is_set())
        self.assertFalse(cancelled_io.is_set())
        self.assertIsNone(dlg._worker)

    def test_ir_preview_helpers_and_synthetic_dust(self) -> None:
        from epson_studio.ir_preview import (
            build_preview_proxy,
            compute_proxy_ir_entry,
            format_ir_mask_label,
            ir_to_u8,
            render_ir_mask_overlay,
        )

        rgb_big = np.full((3000, 4000, 3), 32000, dtype=np.uint16)
        ir_big = np.full((3000, 4000), 50000, dtype=np.uint16)
        p_rgb, p_ir, p_dpi = build_preview_proxy(rgb_big, ir_big, dpi=4800, max_dim=2400)
        self.assertEqual(max(p_rgb.shape[:2]), 2400)
        self.assertEqual(p_ir.shape[:2], p_rgb.shape[:2])
        self.assertEqual(p_dpi, 2880)

        u8 = ir_to_u8(np.array([[0, 65535]], dtype=np.uint16))
        self.assertEqual(u8.dtype, np.uint8)
        self.assertEqual(int(u8[0, 1]), 255)

        mask = np.zeros((4, 4), dtype=np.uint8)
        mask[1, 2] = 255
        ov = render_ir_mask_overlay(np.full((4, 4), 120, dtype=np.uint8), mask)
        self.assertEqual(ov[1, 2].tolist(), [255, 64, 64])
        self.assertEqual(ov[0, 0].tolist(), [120, 120, 120])

        self.assertIn("흑백", format_ir_mask_label(None, {"skipped_reason": "bw_negative"}))
        self.assertIn("51000", format_ir_mask_label(None, {"skipped_reason": "dark_leader", "ir_base_dn": 51000}))
        self.assertIn(">22%", format_ir_mask_label(None, {"skipped_reason": "defect_ratio_gt_0.22"}))
        self.assertIn("0", format_ir_mask_label(None, {"skipped_reason": "defect_ratio_zero"}))
        self.assertIn("1", format_ir_mask_label(mask, {}))

        # Synthetic 2400 DPI C-41 frame with dust line in IR
        h, w = 240, 320
        rng = np.random.default_rng(42)
        syn_rgb = np.zeros((h, w, 3), dtype=np.uint16)
        syn_rgb[:, :, 0] = 38000
        syn_rgb[:, :, 1] = 22000
        syn_rgb[:, :, 2] = 14000
        syn_rgb += rng.integers(-120, 120, size=syn_rgb.shape, dtype=np.int32).astype(np.uint16)
        syn_ir = np.full((h, w), 54000, dtype=np.uint16)
        syn_ir[100:104, 80:160] = 26000
        syn_rgb[100:104, 80:160, :] = 12000

        entry = compute_proxy_ir_entry(syn_rgb, syn_ir, 2400, RenderParams(film_type="color_negative"))
        self.assertIsNotNone(entry["defect_mask"])
        self.assertGreater(int(np.count_nonzero(entry["defect_mask"])), 0)

    def test_export_settings_group_counter_and_qsettings(self) -> None:
        from epson_studio.gui.export_controls import ExportSettingsGroup

        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "export.ini")
            s1 = QSettings(ini_path, QSettings.IniFormat)
            eg = ExportSettingsGroup(tmpdir, settings=s1)
            self.assertEqual(eg.spin_jpg_quality.value(), 100)
            self.assertFalse(eg.spin_jpg_quality.isEnabled())

            eg.combo_fmt.setCurrentIndex(eg.combo_fmt.findData("jpg"))
            self.assertTrue(eg.spin_jpg_quality.isEnabled())
            eg.combo_fmt.setCurrentIndex(eg.combo_fmt.findData("both"))
            self.assertTrue(eg.spin_jpg_quality.isEnabled())
            eg.spin_jpg_quality.setValue(85)
            eg.spin_start.setValue(10)

            eg.begin_batch()
            eg.record_scanned(2)
            eg.record_scanned(5)
            self.assertEqual(eg.save_num_for(2), 10)
            self.assertEqual(eg.save_num_for(5), 11)
            msg = eg.finish_batch()
            self.assertIsNotNone(msg)
            self.assertEqual(eg.spin_start.value(), 12)
            eg.save_settings()
            s1.sync()

            s2 = QSettings(ini_path, QSettings.IniFormat)
            eg2 = ExportSettingsGroup(tmpdir, settings=s2)
            self.assertEqual(eg2.spin_start.value(), 12)
            self.assertEqual(eg2.spin_jpg_quality.value(), 85)
            self.assertEqual(eg2.combo_fmt.currentData(), "both")

    def test_export_worker_jpeg_quality_and_prevent_overwrite(self) -> None:
        from epson_studio.gui.scan_controls_panel import build_export_job
        from epson_studio.gui.workers import ExportWorker
        from epson_studio.models import ScanResult

        with tempfile.TemporaryDirectory() as tmpdir:
            rng = np.random.default_rng(7)
            rgb = rng.integers(8000, 52000, size=(120, 160, 3), dtype=np.uint16)
            res = ScanResult(
                rgb=rgb, ir=None, dpi=300, bit_depth=16,
                width_px=160, height_px=120, x_mm=0.0, y_mm=0.0,
                w_mm=24.0, h_mm=36.0, elapsed_s=0.1,
            )
            params = RenderParams(ir_dust_removal=False)
            worker = ExportWorker()
            done: list[tuple[int, str]] = []
            worker.frameExported.connect(lambda idx, msg: done.append((idx, msg)))
            worker.start()
            try:
                worker.enqueue(
                    build_export_job(
                        1, 1, res, params, tmpdir, "qtest", "jpg",
                        jpeg_quality=100, prevent_overwrite=True, dump_raw_ir=False,
                    )
                )
                worker.enqueue(
                    build_export_job(
                        1, 1, res, params, tmpdir, "qtest", "jpg",
                        jpeg_quality=30, prevent_overwrite=True, dump_raw_ir=False,
                    )
                )
                deadline = time.monotonic() + 5.0
                while len(done) < 2 and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.02)
                self.assertEqual(len(done), 2)
                p100 = os.path.join(tmpdir, "qtest_F01.jpg")
                p30 = os.path.join(tmpdir, "qtest_F01_2.jpg")
                self.assertTrue(os.path.isfile(p100))
                self.assertTrue(os.path.isfile(p30))
                self.assertGreater(os.path.getsize(p100), os.path.getsize(p30))
            finally:
                worker.stop()
                worker.wait(2000)

    def test_develop_preview_worker_ir_mask_mode(self) -> None:
        from epson_studio.gui.workers import DevelopPreviewWorker

        h, w = 160, 200
        rgb = np.full((h, w, 3), 30000, dtype=np.uint16)
        rgb[:, :, 1] = 20000
        rgb[:, :, 2] = 14000
        ir = np.full((h, w), 52000, dtype=np.uint16)
        ir[70:73, 40:120] = 22000
        rgb[70:73, 40:120, :] = 10000

        worker = DevelopPreviewWorker()
        results: list[tuple[int, int, object, object, object]] = []
        worker.previewReady.connect(lambda g, f, d, e, i: results.append((g, f, d, e, i)))
        worker.start()
        try:
            worker.enqueue(1, 1, rgb, ir, 2400, RenderParams(ir_dust_removal=True), "ir_mask")
            deadline = time.monotonic() + 5.0
            while not results and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(results), 1)
            _g, _f, disp, err, info = results[0]
            self.assertIsNone(err)
            self.assertIsNotNone(disp)
            self.assertIn("IR 마스크", str(info.get("ir_label", "")))
            red_px = np.count_nonzero((disp[:, :, 0] == 255) & (disp[:, :, 1] == 64) & (disp[:, :, 2] == 64))
            self.assertGreater(int(red_px), 0)
        finally:
            worker.stop()
            worker.wait(2000)

    def test_flatbed_and_develop_preview_zoom(self) -> None:
        from PyQt5.QtCore import QPoint
        from PyQt5.QtGui import QPixmap, QWheelEvent
        from epson_studio.gui.preview_view import DevelopPreviewCanvas

        canvas = FlatbedCanvasWidget()
        canvas.resize(600, 400)
        ev = QWheelEvent(
            QPoint(300, 200),
            QPoint(300, 200),
            QPoint(0, 0),
            QPoint(0, 120),
            120,
            Qt.Vertical,
            Qt.NoButton,
            Qt.ControlModifier,
        )
        canvas.wheelEvent(ev)
        self.assertGreater(canvas.zoom_level(), 1.0)
        canvas.set_zoom(1.0)
        self.assertAlmostEqual(canvas.zoom_level(), 1.0, places=3)

        pv = DevelopPreviewCanvas()
        pv.resize(500, 400)
        pv.set_pixmap(QPixmap(1000, 800))
        pv.zoom_by(1.5)
        self.assertAlmostEqual(pv.zoom_level(), 1.5, places=3)
        pv.set_zoom_one_to_one()
        self.assertGreater(pv.zoom_level(), 1.5)
        pv.set_zoom_fit()
        self.assertAlmostEqual(pv.zoom_level(), 1.0, places=3)

    def test_v700_dual_pass_ir_registration_and_restoration(self) -> None:
        from PyQt5.QtCore import QCoreApplication
        from epson_studio.gui.workers import DevelopPreviewWorker

        H, W = 640, 640
        rng = np.random.default_rng(7)
        # Smooth C-41 orange-mask negative background with slight grain
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        base_r = 38000.0 + 3000.0 * np.sin(xx / 90.0) + rng.normal(0.0, 120.0, (H, W))
        base_g = 28000.0 + 2500.0 * np.cos(yy / 90.0) + rng.normal(0.0, 100.0, (H, W))
        base_b = 22000.0 + 2000.0 * np.sin((xx + yy) / 120.0) + rng.normal(0.0, 90.0, (H, W))
        rgb = np.stack(
            [
                np.clip(base_r, 1000, 65000).astype(np.uint16),
                np.clip(base_g, 1000, 65000).astype(np.uint16),
                np.clip(base_b, 1000, 65000).astype(np.uint16),
            ],
            axis=-1,
        )
        ir = np.full((H, W), 65535, dtype=np.uint16)

        # Simulate V700 dual-pass shift: dust at (r_ir, c_ir) in IR appears at (r_ir + 3, c_ir - 2) in RGB
        dy_true, dx_true = 3, -2
        specks = [(140, 150), (180, 480), (320, 310), (470, 160), (500, 490), (250, 220), (410, 400), (150, 330)]
        for r_ir, c_ir in specks:
            r_rgb, c_rgb = r_ir + dy_true, c_ir + dx_true
            d2_ir = (yy - r_ir) ** 2 + (xx - c_ir) ** 2
            d2_rgb = (yy - r_rgb) ** 2 + (xx - c_rgb) ** 2
            # Shallow near-saturated IR drop (~61500) + stronger visible RGB dust occlusion
            ir_drop = np.exp(-d2_ir / (2.0 * 1.4 * 1.4))
            rgb_drop = np.exp(-d2_rgb / (2.0 * 1.6 * 1.6))
            ir = np.clip(ir.astype(np.float32) - 4200.0 * ir_drop, 0, 65535).astype(np.uint16)
            for ch in range(3):
                rgb[..., ch] = np.clip(
                    rgb[..., ch].astype(np.float32) * (1.0 - 0.35 * rgb_drop), 0, 65535
                ).astype(np.uint16)

        p_no = RenderParams(film_type="color_negative", ir_dust_removal=False)
        p_yes = RenderParams(film_type="color_negative", ir_dust_removal=True, ir_sensitivity=0.55)
        out_no = develop_film_frame(rgb, p_no, raw_ir=None, dpi=2400, output_16bit=False)
        diag: dict = {}
        out_yes = develop_film_frame(rgb, p_yes, raw_ir=ir, dpi=2400, output_16bit=False, ir_diag=diag)

        self.assertTrue(diag.get("v700_ir_mode"))
        self.assertFalse(diag.get("reg_fallback"))
        self.assertAlmostEqual(float(diag.get("d_row0", 0.0)), float(dy_true), delta=0.6)
        self.assertAlmostEqual(float(diag.get("d_col", 0.0)), float(dx_true), delta=0.6)
        self.assertGreater(int(diag.get("defect_px", 0)), 40)

        # Verify every dust speck center was restored close to its local clean ring
        for r_ir, c_ir in specks:
            rr, cc = r_ir + dy_true, c_ir + dx_true
            ring = np.median(
                np.concatenate(
                    [out_no[rr - 10 : rr - 6, cc - 10 : cc + 11].reshape(-1, 3), out_no[rr + 7 : rr + 11, cc - 10 : cc + 11].reshape(-1, 3)],
                    axis=0,
                ),
                axis=0,
            )
            ctr_no = np.mean(out_no[rr - 1 : rr + 2, cc - 1 : cc + 2], axis=(0, 1))
            ctr_yes = np.mean(out_yes[rr - 1 : rr + 2, cc - 1 : cc + 2], axis=(0, 1))
            err_before = float(np.max(np.abs(ctr_no - ring)))
            err_after = float(np.max(np.abs(ctr_yes - ring)))
            self.assertGreater(err_before, 100.0)
            self.assertLess(err_after, 20.0)

        # Verify DevelopPreviewWorker 'result' mode also applies IR restoration
        worker = DevelopPreviewWorker()
        results: list = []
        worker.previewReady.connect(lambda g, f, d, e, info: results.append((g, f, d, e, info)))
        worker.start()
        try:
            worker.enqueue(1, 1, rgb, ir, 2400, p_yes, "result")
            deadline = time.monotonic() + 5.0
            while not results and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(results), 1)
            _g, _f, disp, err, info = results[0]
            self.assertIsNone(err)
            self.assertIsNotNone(disp)
            self.assertIn("검출 픽셀:", str(info.get("ir_label", "")))
            rr, cc = specks[0][0] + dy_true, specks[0][1] + dx_true
            ring = np.median(
                np.concatenate(
                    [out_no[rr - 10 : rr - 6, cc - 10 : cc + 11].reshape(-1, 3), out_no[rr + 7 : rr + 11, cc - 10 : cc + 11].reshape(-1, 3)],
                    axis=0,
                ),
                axis=0,
            )
            ctr_prev = np.mean(disp[rr - 1 : rr + 2, cc - 1 : cc + 2], axis=(0, 1))
            self.assertLess(float(np.max(np.abs(ctr_prev - ring))), 20.0)
        finally:
            worker.stop()
            worker.wait(2000)

    def test_develop_panel_slider_readouts_direction_and_style(self) -> None:
        from epson_studio.gui.develop_controls import (
            CONTRAST_UI_DEFAULT,
            CONTRAST_UI_MAX,
            CONTRAST_UI_MIN,
            contrast_param_to_slider,
            contrast_slider_to_param,
        )
        from epson_studio.gui.develop_panel import DevelopPanel
        from epson_studio.gui.theme import DARK_STYLESHEET
        from epson_studio.models import ScanResult

        # 1. Shared QSS removes blue sub-page fill
        self.assertIn("QSlider::sub-page:horizontal", DARK_STYLESHEET)
        self.assertIn("background: transparent;", DARK_STYLESHEET)
        sub_page_idx = DARK_STYLESHEET.index("QSlider::sub-page:horizontal")
        sub_page_block = DARK_STYLESHEET[sub_page_idx : DARK_STYLESHEET.index("}", sub_page_idx)]
        self.assertIn("background: transparent", sub_page_block)
        self.assertNotIn("#0ea5e9", sub_page_block)
        self.assertNotIn("#38bdf8", sub_page_block)

        # 2. Bidirectional contrast mapping round-trips across full range
        self.assertEqual(contrast_slider_to_param(CONTRAST_UI_DEFAULT), 1.0)
        self.assertEqual(contrast_param_to_slider(1.0), CONTRAST_UI_DEFAULT)
        for s_val in range(CONTRAST_UI_MIN, CONTRAST_UI_MAX + 1):
            p_val = contrast_slider_to_param(s_val)
            self.assertEqual(contrast_param_to_slider(p_val), s_val)

        # 3. Empirical contrast direction: right (+) increases separation, left (-) decreases it
        # Use positive film with slide_auto_levels=False and midtone patches (~0.25 and ~0.75 in Epson gamma space)
        img = np.empty((64, 64, 3), dtype=np.uint16)
        low_dn = int(round(0.25 * 65535))
        high_dn = int(round(0.75 * 65535))
        img[:, :32, :] = low_dn
        img[:, 32:, :] = high_dn

        def _spread(ui_val: int) -> float:
            out = develop_film_frame(
                img,
                RenderParams(
                    film_type="positive",
                    slide_auto_levels=False,
                    ir_dust_removal=False,
                    contrast=contrast_slider_to_param(ui_val),
                ),
                output_16bit=False,
            )
            return float(out[:, 48, 0].mean() - out[:, 16, 0].mean())

        spread_neg = _spread(-40)
        spread_zero = _spread(0)
        spread_pos = _spread(30)
        self.assertLess(spread_neg, spread_zero)
        self.assertGreater(spread_pos, spread_zero)

        # 4. DevelopPanel live readouts, inverted contrast wiring, set_params sync, and reset
        panel = DevelopPanel()
        try:
            rgb = np.full((80, 100, 3), 30000, dtype=np.uint16)
            res = ScanResult(
                rgb=rgb,
                ir=None,
                dpi=300,
                bit_depth=16,
                width_px=100,
                height_px=80,
                x_mm=0.0,
                y_mm=0.0,
                w_mm=24.0,
                h_mm=36.0,
                elapsed_s=0.05,
            )
            panel.set_frame_result(1, res)

            self.assertEqual(panel._lbl_exp.text(), "+0.00")
            self.assertEqual(panel._lbl_con.text(), "0")
            self.assertEqual(panel._lbl_temp.text(), "0")
            self.assertEqual(panel._lbl_tint.text(), "0")
            self.assertEqual(panel._lbl_sat.text(), "1.00")
            self.assertEqual(panel._lbl_sharp.text(), "0.00")
            self.assertEqual(panel._lbl_ir.text(), "0.55")

            # Dragging / setting sliders updates labels & internal params immediately
            panel._sld_exp.setValue(125)
            panel._sld_con.setValue(30)
            panel._sld_temp.setValue(-20)
            panel._sld_tint.setValue(15)
            panel._sld_sat.setValue(150)
            panel._sld_sharp.setValue(80)
            panel._sld_ir.setValue(70)
            self.assertEqual(panel._lbl_exp.text(), "+1.25")
            self.assertEqual(panel._lbl_con.text(), "+30")
            self.assertEqual(panel._lbl_temp.text(), "-20")
            self.assertEqual(panel._lbl_tint.text(), "+15")
            self.assertEqual(panel._lbl_sat.text(), "1.50")
            self.assertEqual(panel._lbl_sharp.text(), "0.80")
            self.assertEqual(panel._lbl_ir.text(), "0.70")
            p = panel.get_params(1)
            self.assertAlmostEqual(p.exposure_ev, 1.25, places=3)
            self.assertAlmostEqual(p.contrast, 0.70, places=3)
            self.assertAlmostEqual(p.temperature, -20.0, places=3)
            self.assertAlmostEqual(p.tint, 15.0, places=3)
            self.assertAlmostEqual(p.saturation, 1.50, places=3)
            self.assertAlmostEqual(p.sharpness, 0.80, places=3)
            self.assertAlmostEqual(p.ir_sensitivity, 0.70, places=3)

            panel._sld_con.setValue(-40)
            self.assertEqual(panel._lbl_con.text(), "-40")
            self.assertAlmostEqual(panel.get_params(1).contrast, 1.40, places=3)

            # Programmatic set_params syncs sliders & labels
            panel.set_params(
                1,
                RenderParams(
                    exposure_ev=-0.75,
                    contrast=0.65,
                    temperature=25.0,
                    tint=-15.0,
                    saturation=1.4,
                    sharpness=0.6,
                    ir_sensitivity=0.8,
                ),
            )
            self.assertEqual(panel._lbl_exp.text(), "-0.75")
            self.assertEqual(panel._lbl_con.text(), "+35")
            self.assertEqual(panel._lbl_temp.text(), "+25")
            self.assertEqual(panel._lbl_tint.text(), "-15")
            self.assertEqual(panel._lbl_sat.text(), "1.40")
            self.assertEqual(panel._lbl_sharp.text(), "0.60")
            self.assertEqual(panel._lbl_ir.text(), "0.80")

            # Reset restores defaults on sliders, labels, and params
            panel._reset_current()
            self.assertEqual(panel._sld_con.value(), 0)
            self.assertEqual(panel._lbl_exp.text(), "+0.00")
            self.assertEqual(panel._lbl_con.text(), "0")
            self.assertEqual(panel._lbl_temp.text(), "0")
            self.assertEqual(panel._lbl_tint.text(), "0")
            self.assertEqual(panel._lbl_sat.text(), "1.00")
            self.assertEqual(panel._lbl_sharp.text(), "0.00")
            self.assertEqual(panel._lbl_ir.text(), "0.55")
            p_rst = panel.get_params(1)
            self.assertAlmostEqual(p_rst.exposure_ev, 0.0, places=3)
            self.assertAlmostEqual(p_rst.contrast, 1.0, places=3)
            self.assertAlmostEqual(p_rst.temperature, 0.0, places=3)
            self.assertAlmostEqual(p_rst.tint, 0.0, places=3)
            self.assertAlmostEqual(p_rst.saturation, 1.0, places=3)
            self.assertAlmostEqual(p_rst.sharpness, 0.0, places=3)
            self.assertAlmostEqual(p_rst.ir_sensitivity, 0.55, places=3)
        finally:
            panel.stop_worker()
            QCoreApplication.processEvents()

    def test_right_sidebar_resize_wordwrap_and_elided_status(self) -> None:
        from PyQt5.QtGui import QTextOption
        from PyQt5.QtWidgets import QPlainTextEdit

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_sidebar.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win.resize(1340, 840)
                win.show()
                QCoreApplication.processEvents()

                # 1. Log box word-wrap and scrollbar policy
                self.assertEqual(win._log_box.lineWrapMode(), QPlainTextEdit.WidgetWidth)
                self.assertEqual(win._log_box.wordWrapMode(), QTextOption.WrapAtWordBoundaryOrAnywhere)
                self.assertEqual(win._log_box.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)

                win_w0 = win.width()
                side_w0 = win._controls.width()
                sizes0 = list(win._splitter.sizes())

                # 2. Long status/log messages must NOT auto-expand sidebar or window
                long_msg = (
                    "[저장 완료] F1 → "
                    + r"C:\Users\VeryLongUserName\Documents\FilmScans\Roll_2026_12_21_SuperLongFolderName"
                    + r"\epson_scan_F01_super_long_filename_without_spaces_1234567890_abcdefghijklmnopqrstuvwxyz.tif"
                    + " | "
                    + "상세상태정보" * 12
                )
                win._on_progress(50, long_msg)
                win._log(long_msg)
                win._on_worker_finished("diagnostics", True, long_msg)
                QCoreApplication.processEvents()

                self.assertEqual(win.width(), win_w0)
                self.assertEqual(win._controls.width(), side_w0)
                self.assertEqual(list(win._splitter.sizes()), sizes0)

                # 3. Single-line status label above log box elides with tooltip
                self.assertEqual(win._lbl_prog.fullText(), long_msg)
                self.assertLess(len(win._lbl_prog.text()), len(long_msg))
                self.assertTrue(win._lbl_prog.text().endswith(("…", "...")))
                self.assertEqual(win._lbl_prog.toolTip(), long_msg)

                # 4. Manual splitter resizing still works freely and re-elides status text
                win._splitter.setSizes([420, 640, 276])
                QCoreApplication.processEvents()
                wide_w = win._controls.width()
                wide_len = len(win._lbl_prog.text())
                self.assertGreater(wide_w, side_w0)

                win._splitter.setSizes([230, 830, 276])
                QCoreApplication.processEvents()
                narrow_w = win._controls.width()
                narrow_len = len(win._lbl_prog.text())
                self.assertLess(narrow_w, side_w0)
                self.assertLess(narrow_len, wide_len)

                # 5. Short status message displays completely and clears tooltip
                win._on_progress(100, "완료")
                QCoreApplication.processEvents()
                self.assertEqual(win._lbl_prog.text(), "완료")
                self.assertEqual(win._lbl_prog.toolTip(), "")
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_flatbed_canvas_rotation_handle_and_worker_integration(self) -> None:
        from PyQt5.QtGui import QImage, QMouseEvent
        from epson_studio.frame_geometry import frame_center_mm
        from epson_studio.gui.develop_panel import DevelopPanel
        from epson_studio.gui.workers import FlatbedScanWorker
        from epson_studio.models import ScanResult

        def _mev(etype, pt, btn=Qt.LeftButton, btns=Qt.LeftButton, mod=Qt.NoModifier):
            return QMouseEvent(etype, pt, btn, btns, mod)

        # 1. Canvas rotation handle hit-test, drag, Shift snap, double-click reset, landscape/portrait/zoom
        canvas = FlatbedCanvasWidget()
        canvas.resize(800, 520)
        for land in (True, False):
            canvas.set_landscape(land)
            canvas.set_zoom(2.0 if land else 1.0)
            box = FrameBox(1, 50.0, 80.0, 24.0, 36.0, True, 0.0)
            canvas.set_frames([box], select_idx=0)
            orig_center = frame_center_mm(canvas.frames[0])
            bed = canvas._bed_rect()
            knob = canvas._rot_knob_px(canvas.frames[0], bed)
            center_px, _, _ = canvas._box_geom_px(canvas.frames[0], bed)

            self.assertEqual(canvas._hit_test(knob), (0, "rotate"))
            canvas.mousePressEvent(_mev(QEvent.MouseButtonPress, knob))
            # Drag to ~30 deg CW with Shift snap
            rad = np.deg2rad(32.0)
            drag_pt = type(knob)(
                center_px.x() + 80.0 * float(np.sin(rad)),
                center_px.y() - 80.0 * float(np.cos(rad)),
            )
            canvas.mouseMoveEvent(_mev(QEvent.MouseMove, drag_pt, Qt.NoButton, Qt.LeftButton, Qt.ShiftModifier))
            canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, drag_pt, Qt.LeftButton, Qt.NoButton))
            self.assertAlmostEqual(canvas.frames[0].rotation_deg, 30.0, places=1)
            self.assertEqual(frame_center_mm(canvas.frames[0]), orig_center)
            self.assertFalse(canvas.grab().isNull())

            # Double-click rotated knob resets rotation_deg to 0.0
            knob_rot = canvas._rot_knob_px(canvas.frames[0], bed)
            self.assertEqual(canvas._hit_test(knob_rot), (0, "rotate"))
            canvas.mouseDoubleClickEvent(_mev(QEvent.MouseButtonDblClick, knob_rot))
            self.assertEqual(canvas.frames[0].rotation_deg, 0.0)

        # 2. Worker integration: 0 deg keeps exact coords; rotated uses AABB and returns upright cropped result
        calls: list[tuple[float, float, float, float]] = []

        class _RecordingSim(SimulatedEpsonScanner):
            def scan_window(self, x_mm, y_mm, w_mm, h_mm, dpi=300, include_ir=True, **kw):
                calls.append((float(x_mm), float(y_mm), float(w_mm), float(h_mm)))
                return super().scan_window(x_mm, y_mm, w_mm, h_mm, dpi=dpi, include_ir=include_ir, **kw)

        sim = _RecordingSim()
        b_zero = FrameBox(1, 24.0, 10.0, 24.0, 36.0, True, 0.0)
        b_rot = FrameBox(2, 60.0, 80.0, 24.0, 36.0, True, 15.0)
        emitted: list[tuple[int, ScanResult]] = []
        worker = FlatbedScanWorker(sim, "scan_frames", frames=[b_zero, b_rot], scan_cfg={"dpi": 300, "include_ir": True})
        worker.frameScanned.connect(lambda idx, r: emitted.append((idx, r)))
        worker.start()
        worker.wait(5000)
        QCoreApplication.processEvents()

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], (24.0, 10.0, 24.0, 36.0))
        self.assertGreater(calls[1][2], b_rot.w_mm)
        self.assertGreater(calls[1][3], b_rot.h_mm)
        self.assertEqual(len(emitted), 2)
        res_rot = emitted[1][1]
        self.assertEqual(res_rot.rgb.shape[:2], (mm_to_epson_px(36.0, 300), mm_to_epson_px(24.0, 300)))
        self.assertIsNotNone(res_rot.ir)
        assert res_rot.ir is not None
        self.assertEqual(res_rot.ir.shape[:2], res_rot.rgb.shape[:2])
        self.assertAlmostEqual(float(res_rot.stitch_info["pre_rotated_deg"]), 15.0, places=2)

        # 3. DevelopPanel resets fine_rotation_deg to 0.0 on pre-rotated ScanResult
        panel = DevelopPanel()
        try:
            panel.set_params(2, RenderParams(fine_rotation_deg=4.5))
            panel.set_frame_result(2, res_rot)
            self.assertEqual(panel.get_params(2).fine_rotation_deg, 0.0)
        finally:
            panel.stop_worker()
            QCoreApplication.processEvents()

    def test_preview_landscape_portrait_rotation_consistency(self) -> None:
        from PyQt5.QtGui import QImage
        from epson_studio.frame_geometry import (
            compute_effective_rotation_deg,
            extract_rotated_scan_result,
            preview_base_rotation_deg,
        )
        from epson_studio.models import ScanResult
        from epson_studio.processing import apply_frame_orientation

        self.assertEqual(preview_base_rotation_deg(True), 270)
        self.assertEqual(preview_base_rotation_deg(False), 0)
        for land, base in ((True, 270), (False, 0)):
            for user_rot in (0, 90, 180, 270):
                self.assertEqual(compute_effective_rotation_deg(user_rot, land), (base + user_rot) % 360)

        # Asymmetric 4-quadrant marker image (distinct color per corner)
        h_raw, w_raw = 40, 60
        raw_u16 = np.zeros((h_raw, w_raw, 3), dtype=np.uint16)
        raw_u16[: h_raw // 2, : w_raw // 2] = (60000, 4000, 4000)      # TL: Red
        raw_u16[: h_raw // 2, w_raw // 2 :] = (4000, 60000, 4000)      # TR: Green
        raw_u16[h_raw // 2 :, : w_raw // 2] = (4000, 4000, 60000)      # BL: Blue
        raw_u16[h_raw // 2 :, w_raw // 2 :] = (60000, 60000, 4000)     # BR: Yellow
        raw_u8 = (raw_u16 >> 8).astype(np.uint8)

        def _corner_signature(arr: np.ndarray) -> tuple[tuple[int, int, int], ...]:
            hh, ww = arr.shape[:2]
            pts = [(2, 2), (2, ww - 3), (hh - 3, 2), (hh - 3, ww - 3)]
            return tuple(tuple(int(c > 120) for c in arr[r, col]) for r, col in pts)

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_orient.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            exported: list[tuple[int, str]] = []
            failed: list[tuple[int, str]] = []
            win._export_worker.frameExported.connect(lambda idx, paths: exported.append((idx, paths)))
            win._export_worker.exportFailed.connect(lambda idx, err: failed.append((idx, err)))
            try:
                win._edit_dir.setText(tmpdir)
                win._edit_prefix.setText("orient")
                res = ScanResult(raw_u16, None, 300, 16, w_raw, h_raw, 58.82, 182.82, 59.47, 44.25)
                win._on_frame_scanned(1, res)
                win._combo_fmt.setCurrentIndex(win._combo_fmt.findData("linear_tif"))

                expected_export_count = 1
                for land in (True, False):
                    win._btn_landscape.setChecked(land)
                    win._canvas.set_bed_image(raw_u8, 149.0, 246.0)
                    assert win._canvas._pixmap is not None
                    qimg = win._canvas._pixmap.toImage().convertToFormat(QImage.Format_RGB888)
                    ptr = qimg.bits()
                    ptr.setsize(qimg.byteCount())
                    tab1_disp = np.frombuffer(ptr, dtype=np.uint8).reshape((qimg.height(), qimg.width(), 3)).copy()
                    # Compare Tab 1 base orientation directly against develop primitive
                    base_rot = preview_base_rotation_deg(land)
                    self.assertEqual(
                        _corner_signature(tab1_disp),
                        _corner_signature(apply_frame_orientation(raw_u8, rotation_deg=base_rot)),
                    )

                    for user_rot in (0, 90, 180, 270):
                        win._develop_panel.set_params(1, RenderParams(rotation_deg=user_rot))
                        expected_view = apply_frame_orientation(tab1_disp, rotation_deg=user_rot)
                        eff = win._develop_panel.effective_params(1)
                        self.assertEqual(eff.rotation_deg, (base_rot + user_rot) % 360)

                        # Tab 2 develop preview (negative view matches raw colors without inversion)
                        tab2_preview = apply_frame_orientation(raw_u8, rotation_deg=eff.rotation_deg)
                        self.assertEqual(_corner_signature(tab2_preview), _corner_signature(expected_view))
                        self.assertEqual(tab2_preview.shape, expected_view.shape)

                        # Exported linear TIFF matches Tab 1 view rotated by user_rot
                        expected_export_count += 1
                        win._enqueue_frame_export(1)
                        deadline = time.monotonic() + 10.0
                        while len(exported) + len(failed) < expected_export_count and time.monotonic() < deadline:
                            QCoreApplication.processEvents()
                            time.sleep(0.02)
                        self.assertEqual(failed, [])
                        last_path = exported[-1][1].split(", ")[0]
                        lin = cv2.imread(last_path, cv2.IMREAD_UNCHANGED)
                        self.assertIsNotNone(lin)
                        lin_u8 = (cv2.cvtColor(lin, cv2.COLOR_BGR2RGB) >> 8).astype(np.uint8)
                        self.assertEqual(_corner_signature(lin_u8), _corner_signature(expected_view))
                        self.assertEqual(lin_u8.shape, expected_view.shape)

                # Combined free rotation (12 deg) + landscape (True) + 180 deg (epson_scan_F24 style)
                box_free = FrameBox(2, 58.82, 182.82, 59.47, 44.25, True, rotation_deg=12.0)
                pre_rot = extract_rotated_scan_result(res, box_free)
                self.assertEqual(pre_rot.stitch_info["upright"], True)
                win._btn_landscape.setChecked(True)
                self.assertEqual(compute_effective_rotation_deg(180, True), 90)
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_frame_add_remove_buttons_and_delete_shortcut(self) -> None:
        from PyQt5.QtGui import QKeyEvent
        from epson_studio.frame_geometry import validate_rotated_frame_scan_window

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_crud.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win._apply_preset("v700_120_6x6")
                self.assertEqual(len(win._canvas.frames), 3)

                # + button adds valid bounded frame and selects it
                win._btn_add_frame.click()
                QCoreApplication.processEvents()
                self.assertEqual(len(win._canvas.frames), 4)
                added = win._canvas.frames[-1]
                self.assertEqual(win._canvas.selected_idx, 3)
                validate_rotated_frame_scan_window(
                    added, win._canvas.bed_width_mm, win._canvas.bed_height_mm, 300, option_unit="tpu"
                )

                # Delete key inside text input must NOT remove frames
                win.show()
                win._edit_prefix.setFocus()
                QCoreApplication.processEvents()
                win.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier))
                self.assertEqual(len(win._canvas.frames), 4)

                # - button removes selected frame
                win._btn_remove_frame.click()
                QCoreApplication.processEvents()
                self.assertEqual(len(win._canvas.frames), 3)

                # Multi-select + - button removes all selected frames
                win._canvas.set_selected_indices([0, 2], primary_idx=2)
                win._btn_remove_frame.click()
                QCoreApplication.processEvents()
                self.assertEqual(len(win._canvas.frames), 1)

                # Delete key on canvas removes remaining frame
                win._canvas.setFocus()
                QCoreApplication.processEvents()
                win._canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier))
                self.assertEqual(len(win._canvas.frames), 0)
                self.assertFalse(win._btn_remove_frame.isEnabled())

                # + button on empty frame list creates a default in-bounds frame
                win._btn_add_frame.click()
                self.assertEqual(len(win._canvas.frames), 1)
                self.assertTrue(win._btn_remove_frame.isEnabled())
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_canvas_ctrl_click_multiselect_and_batch_rotation(self) -> None:
        from PyQt5.QtGui import QImage, QMouseEvent
        from epson_studio.frame_geometry import frame_center_mm

        def _mev(etype, pt, btn=Qt.LeftButton, btns=Qt.LeftButton, mod=Qt.NoModifier):
            return QMouseEvent(etype, pt, btn, btns, mod)

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_multi.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win._apply_preset("v700_120_6x6")
                canvas = win._canvas
                canvas.resize(800, 520)
                canvas.set_landscape(True)
                canvas.frames[0].rotation_deg = 0.0
                canvas.frames[1].rotation_deg = 10.0
                canvas.frames[2].rotation_deg = -5.0
                canvas.select_frame(0)

                bed = canvas._bed_rect()
                c1_px, _, _ = canvas._box_geom_px(canvas.frames[1], bed)
                c0_orig = frame_center_mm(canvas.frames[0])
                c1_orig = frame_center_mm(canvas.frames[1])

                # Ctrl+Click adds frame 1 to selection without moving it
                canvas.mousePressEvent(_mev(QEvent.MouseButtonPress, c1_px, Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
                canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, c1_px, Qt.LeftButton, Qt.NoButton, Qt.ControlModifier))
                self.assertEqual(canvas.get_selected_indices(), [0, 1])
                self.assertEqual(frame_center_mm(canvas.frames[1]), c1_orig)
                self.assertIn("2개", win._frame_panel.lbl_selection.text())

                # Drag frame 0's rotation knob by +30 deg with Shift snap -> both selected rotate +30 deg
                knob0 = canvas._rot_knob_px(canvas.frames[0], bed)
                c0_px, _, _ = canvas._box_geom_px(canvas.frames[0], bed)
                self.assertEqual(canvas._hit_test(knob0), (0, "rotate"))
                canvas.mousePressEvent(_mev(QEvent.MouseButtonPress, knob0))
                rad = np.deg2rad(32.0)
                drag_pt = type(knob0)(
                    c0_px.x() + 80.0 * float(np.sin(rad)),
                    c0_px.y() - 80.0 * float(np.cos(rad)),
                )
                canvas.mouseMoveEvent(_mev(QEvent.MouseMove, drag_pt, Qt.NoButton, Qt.LeftButton, Qt.ShiftModifier))
                canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, drag_pt, Qt.LeftButton, Qt.NoButton))

                self.assertAlmostEqual(canvas.frames[0].rotation_deg, 30.0, places=1)
                self.assertAlmostEqual(canvas.frames[1].rotation_deg, 40.0, places=1)
                self.assertAlmostEqual(canvas.frames[2].rotation_deg, -5.0, places=1)  # unselected untouched
                self.assertEqual(frame_center_mm(canvas.frames[0]), c0_orig)
                self.assertEqual(frame_center_mm(canvas.frames[1]), c1_orig)

                # Border-only check: interior pixels of selected frame match blank canvas bed color (#222222).
                # Recompute geometry after grab() because grab() activates parent window layout, and sample
                # inside the frame's lower interior (clear of both the corner label pill and centered bed text).
                pix = canvas.grab()
                dpr = float(pix.devicePixelRatio() or 1.0)
                pix_img = pix.toImage().convertToFormat(QImage.Format_RGB888)
                bed_grab = canvas._bed_rect()
                c0_grab, _, hh_grab = canvas._box_geom_px(canvas.frames[0], bed_grab)
                sample_x = int(round(c0_grab.x() * dpr))
                sample_y = int(round((c0_grab.y() + hh_grab * 0.45) * dpr))
                px_col = pix_img.pixelColor(sample_x, sample_y)
                self.assertEqual((px_col.red(), px_col.green(), px_col.blue()), (0x22, 0x22, 0x22))

                # Grade bar 90 deg rotation applies to all selected frames
                win._grade_bar.rotateDeltaRequested.emit(90)
                self.assertEqual(win._develop_panel.get_params(canvas.frames[0].index).rotation_deg, 90)
                self.assertEqual(win._develop_panel.get_params(canvas.frames[1].index).rotation_deg, 90)
                self.assertEqual(win._develop_panel.get_params(canvas.frames[2].index).rotation_deg, 0)

                # Double-click rotation knob resets all selected frames to 0.0 deg
                bed_now = canvas._bed_rect()
                knob0_rot = canvas._rot_knob_px(canvas.frames[0], bed_now)
                canvas.mouseDoubleClickEvent(_mev(QEvent.MouseButtonDblClick, knob0_rot))
                self.assertEqual(canvas.frames[0].rotation_deg, 0.0)
                self.assertEqual(canvas.frames[1].rotation_deg, 0.0)
                self.assertAlmostEqual(canvas.frames[2].rotation_deg, -5.0, places=1)

                # Ctrl+Click frame 1 again toggles it off
                c1_now, _, _ = canvas._box_geom_px(canvas.frames[1], bed_now)
                canvas.mousePressEvent(_mev(QEvent.MouseButtonPress, c1_now, Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
                canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, c1_now, Qt.LeftButton, Qt.NoButton, Qt.ControlModifier))
                self.assertEqual(canvas.get_selected_indices(), [0])
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_develop_slider_double_click_reset(self) -> None:
        from PyQt5.QtCore import QPointF
        from PyQt5.QtGui import QMouseEvent
        from epson_studio.gui.develop_panel import DevelopPanel
        from epson_studio.models import ScanResult

        def _dbl(widget, button=Qt.LeftButton) -> QMouseEvent:
            pt = QPointF(widget.width() * 0.5, widget.height() * 0.5)
            return QMouseEvent(QEvent.MouseButtonDblClick, pt, button, button, Qt.NoModifier)

        panel = DevelopPanel()
        try:
            rgb = np.full((32, 32, 3), 32000, dtype=np.uint16)
            res = ScanResult(rgb, None, 300, 16, 32, 32, 0.0, 0.0, 24.0, 24.0)
            panel.set_frame_result(1, res)
            QCoreApplication.processEvents()

            specs = [
                (panel._sld_exp, panel._lbl_exp, 125, 0, "+0.00", lambda p: p.exposure_ev, 0.0),
                (panel._sld_con, panel._lbl_con, 30, 0, "0", lambda p: p.contrast, 1.0),
                (panel._sld_temp, panel._lbl_temp, 25, 0, "0", lambda p: p.temperature, 0.0),
                (panel._sld_tint, panel._lbl_tint, -20, 0, "0", lambda p: p.tint, 0.0),
                (panel._sld_sat, panel._lbl_sat, 165, 100, "1.00", lambda p: p.saturation, 1.0),
                (panel._sld_sharp, panel._lbl_sharp, 85, 0, "0.00", lambda p: p.sharpness, 0.0),
                (panel._sld_ir, panel._lbl_ir, 90, 55, "0.55", lambda p: p.ir_sensitivity, 0.55),
            ]

            # Right double-click must NOT reset slider
            panel._sld_exp.setValue(125)
            panel._sld_exp.mouseDoubleClickEvent(_dbl(panel._sld_exp, Qt.RightButton))
            self.assertEqual(panel._sld_exp.value(), 125)

            for sld, lbl, non_def, def_val, def_txt, getter, param_def in specs:
                sibling = panel._sld_temp if sld is not panel._sld_temp else panel._sld_exp
                sibling.setValue(33)
                sld.setValue(non_def)
                QCoreApplication.processEvents()
                gen_before = panel._preview_gen

                sld.mouseDoubleClickEvent(_dbl(sld, Qt.LeftButton))
                self.assertEqual(sld.value(), def_val)
                self.assertEqual(lbl.text(), def_txt)
                self.assertAlmostEqual(float(getter(panel.get_params(1))), param_def, places=2)
                self.assertGreater(panel._preview_gen, gen_before)
                self.assertEqual(sibling.value(), 33)

            # Fine rotation slider double-click reset
            panel._sld_fine.setValue(45)
            panel._sld_exp.setValue(50)
            gen_before = panel._preview_gen
            panel._sld_fine.mouseDoubleClickEvent(_dbl(panel._sld_fine, Qt.LeftButton))
            self.assertEqual(panel._sld_fine.value(), 0)
            self.assertAlmostEqual(panel._spin_fine.value(), 0.0, places=1)
            self.assertAlmostEqual(panel.get_params(1).fine_rotation_deg, 0.0, places=1)
            self.assertGreater(panel._preview_gen, gen_before)
            self.assertEqual(panel._sld_exp.value(), 50)

            # '보정값 초기화' button still resets all controls together
            panel._sld_exp.setValue(75)
            panel._sld_con.setValue(20)
            panel._sld_sat.setValue(140)
            panel._sld_ir.setValue(80)
            panel._reset_current()
            self.assertEqual(panel._sld_exp.value(), 0)
            self.assertEqual(panel._sld_con.value(), 0)
            self.assertEqual(panel._sld_sat.value(), 100)
            self.assertEqual(panel._sld_ir.value(), 55)
            self.assertEqual(panel._lbl_exp.text(), "+0.00")
            self.assertEqual(panel._lbl_sat.text(), "1.00")
            self.assertEqual(panel._lbl_ir.text(), "0.55")
        finally:
            panel.stop_worker()
            QCoreApplication.processEvents()

    def test_holder_color_lock_excludes_borders_empty_slots_and_rotated_frames(self) -> None:
        from epson_studio.frame_geometry import extract_overview_frame_crop
        from epson_studio.gui.scan_controls_panel import extract_holder_calibration
        from epson_studio.models import ScanResult
        from epson_studio.processing import develop_film_frame, extract_strip_calibration

        # Build 16-bit synthetic C-41 overview (150 DPI approx 880x1453 for 149x246 mm)
        bed_w_mm, bed_h_mm = 149.0, 246.0
        oh, ow = 738, 447
        ov_rgb = np.full((oh, ow, 3), 1200, dtype=np.uint16)  # dark holder border (lum ~ 0.018 > 0.015!)

        def _paint_mm_rect(arr, x0, y0, w, h, rgb_val):
            c0 = max(0, int(round(x0 / bed_w_mm * ow)))
            c1 = min(ow, int(round((x0 + w) / bed_w_mm * ow)))
            r0 = max(0, int(round(y0 / bed_h_mm * oh)))
            r1 = min(oh, int(round((y0 + h) / bed_h_mm * oh)))
            arr[r0:r1, c0:c1] = rgb_val

        # Frame 1: real C-41 frame with thick black holder border inside box (border ~ 8% each side)
        b1 = FrameBox(1, 20.0, 20.0, 56.0, 56.0, True, 0.0)
        grad_y = np.linspace(0.22, 0.92, 120, dtype=np.float32)[:, None]
        grad_x = np.linspace(0.85, 0.40, 120, dtype=np.float32)[None, :]
        base_c41 = np.array([0.66, 0.40, 0.29], dtype=np.float32)
        tone = np.clip(grad_y * 0.75 + grad_x * 0.25, 0.18, 1.0)
        c1_in, c1_out = (20.0 + 4.5, 20.0 + 4.5), (56.0 - 9.0, 56.0 - 9.0)
        r0 = int(round(c1_in[1] / bed_h_mm * oh))
        r1 = int(round((c1_in[1] + c1_out[1]) / bed_h_mm * oh))
        c0 = int(round(c1_in[0] / bed_w_mm * ow))
        c1 = int(round((c1_in[0] + c1_out[0]) / bed_w_mm * ow))
        patch = cv2.resize(tone, (c1 - c0, r1 - r0), interpolation=cv2.INTER_LINEAR)
        film_u16 = np.clip(patch[..., None] * base_c41[None, None, :] * 65535.0, 0, 65535).astype(np.uint16)
        ov_rgb[r0:r1, c0:c1] = film_u16

        # Frame 2: rotated C-41 frame (15 deg) sitting inside dark holder plastic
        b2 = FrameBox(2, 20.0, 100.0, 56.0, 56.0, True, 15.0)
        cx_px = (20.0 + 28.0) / bed_w_mm * ow
        cy_px = (100.0 + 28.0) / bed_h_mm * oh
        rad = np.deg2rad(15.0)
        hw_p = 23.0 / bed_w_mm * ow
        hh_p = 23.0 / bed_h_mm * oh
        pts = np.array([
            [cx_px + lx * np.cos(rad) - ly * np.sin(rad), cy_px + lx * np.sin(rad) + ly * np.cos(rad)]
            for lx, ly in ((-hw_p, -hh_p), (hw_p, -hh_p), (hw_p, hh_p), (-hw_p, hh_p))
        ], dtype=np.int32)
        cv2.fillConvexPoly(ov_rgb, pts, (int(0.60 * 65535), int(0.36 * 65535), int(0.26 * 65535)))

        # Frame 3: unloaded black holder slot
        b3 = FrameBox(3, 82.0, 20.0, 56.0, 56.0, True, 0.0)
        # Frame 4: unloaded bare TPU backlight glass slot (lum ~ 0.99)
        b4 = FrameBox(4, 82.0, 100.0, 56.0, 56.0, True, 0.0)
        _paint_mm_rect(ov_rgb, 82.0, 100.0, 56.0, 56.0, (65000, 65000, 65000))

        # Verify rotated overview crop excludes dark holder corners
        rot_crop = extract_overview_frame_crop(ov_rgb, b2, bed_w_mm, bed_h_mm, inner_margin_frac=0.12, out_size=64)
        self.assertIsNotNone(rot_crop)
        assert rot_crop is not None
        self.assertGreater(float(rot_crop[..., 0].min()) / 65535.0, 0.50)

        ov = ScanResult(ov_rgb, None, 150, 16, ow, oh, 0.0, 0.0, bed_w_mm, bed_h_mm)
        cal, used_cnt = extract_holder_calibration(ov, {}, [b1, b2, b3, b4], "color_negative")
        self.assertIsNotNone(cal)
        assert cal is not None
        self.assertEqual(used_cnt, 2)  # excludes unloaded black & bare glass slots
        self.assertLess(cal["base_rgb_norm"][0], 0.75)
        self.assertLess(cal["base_rgb_norm"][2], 0.40)  # not pulled toward bare glass B=1.0
        self.assertLess(max(cal["d_high"]), 1.30)       # not inflated by black holder borders

        # Compare locked develop on bordered frame vs unlocked develop on clean border-free film interior
        full_frame = np.full((300, 300, 3), 1200, dtype=np.uint16)
        full_inner = cv2.resize(film_u16, (260, 260), interpolation=cv2.INTER_LINEAR)
        full_frame[20:280, 20:280] = full_inner
        res_locked = develop_film_frame(full_frame, RenderParams(film_type="color_negative", locked_calibration=cal))
        res_clean_unlock = develop_film_frame(full_inner, RenderParams(film_type="color_negative", locked_calibration=None))
        mid_locked = float(np.median(res_locked[60:240, 60:240]))
        mid_clean_unlock = float(np.median(res_clean_unlock[40:220, 40:220]))
        self.assertLess(abs(mid_locked - mid_clean_unlock), 25.0)
        self.assertGreater(mid_locked, 80.0)

        # Backwards compatibility: single ndarray extract_strip_calibration for negative & positive
        cal_neg_single = extract_strip_calibration(full_frame, film_type="color_negative")
        self.assertIn("base_rgb_norm", cal_neg_single)
        self.assertLess(max(cal_neg_single["d_high"]), 1.30)
        pos_img = np.full((64, 64, 3), 30000, dtype=np.uint16)
        cal_pos_single = extract_strip_calibration(pos_img, film_type="positive")
        self.assertIn("pos_lo", cal_pos_single)
        self.assertIn("pos_hi", cal_pos_single)

    def test_batch_scan_serializes_previous_export_before_next_usb_scan(self) -> None:
        from epson_studio.gui.workers import ExportWorker, FlatbedScanWorker

        self.assertGreaterEqual(FlatbedScanWorker.INTER_FRAME_EXPORT_SETTLE_S, 1.5)
        order: list[tuple[str, int]] = []

        class _SlowExportWorker(ExportWorker):
            def run(self) -> None:
                while True:
                    job = self._queue.get()
                    if job is None:
                        with self._state_lock:
                            self._pending_jobs = 0
                            self._idle_event.set()
                        return
                    try:
                        fidx = int(job["frame_index"])
                        time.sleep(0.15)
                        order.append(("export_done", fidx))
                    finally:
                        with self._state_lock:
                            self._pending_jobs = max(0, self._pending_jobs - 1)
                            if self._pending_jobs == 0:
                                self._idle_event.set()

        class _TrackingSim(SimulatedEpsonScanner):
            def __init__(self) -> None:
                super().__init__()
                self._n = 0

            def scan_window(self, *args, **kwargs):
                self._n += 1
                order.append(("scan_start", self._n))
                return super().scan_window(*args, **kwargs)

        exp = _SlowExportWorker()
        exp.start()
        sync_ev = threading.Event()
        frames = [FrameBox(1, 24.0, 10.0, 24.0, 36.0, True), FrameBox(2, 24.0, 48.5, 24.0, 36.0, True)]
        worker = FlatbedScanWorker(
            _TrackingSim(),
            "scan_frames",
            frames=frames,
            scan_cfg={"dpi": 300, "include_ir": False},
            export_worker=exp,
            export_sync_event=sync_ev,
            inter_frame_delay_s=0.05,
            strip_oneshot=False,
        )

        def _on_frame(fidx: int, _res) -> None:
            exp.enqueue({"frame_index": fidx})
            sync_ev.set()

        worker.frameScanned.connect(_on_frame)
        try:
            worker.start()
            while worker.isRunning():
                QCoreApplication.processEvents()
                time.sleep(0.01)
            QCoreApplication.processEvents()
            exp.wait_until_idle(timeout_s=5.0)
            self.assertEqual(order, [("scan_start", 1), ("export_done", 1), ("scan_start", 2), ("export_done", 2)])
        finally:
            exp.stop()
            exp.wait(2000)

    def test_wait_until_warm_ignores_transient_nak_without_reset_pipe(self) -> None:
        fsf_warm = bytes.fromhex("0300c000000000000080000000000000")
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _TransientWarmTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.fsf_calls = 0
                self.reset_pipe_calls = 0
                self.can_calls = 0
                self.timeout_history: list[tuple[int, int]] = []

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)
                self.timeout_history.append((int(read_s), int(write_s)))

            def reset_pipe(self) -> bool:
                self.reset_pipe_calls += 1
                return True

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == bytes([CAN]):
                    self.can_calls += 1
                    self._rx.extend(bytes.fromhex("02120100"))
                elif payload == CMD_FS_STATUS:
                    self.fsf_calls += 1
                    if self.fsf_calls == 1:
                        self._rx.extend(fsf_warm)
                    elif self.fsf_calls == 2:
                        self._rx.append(NAK)
                    elif self.fsf_calls == 3:
                        self._rx.extend(b"\x01\x00")
                    else:
                        self._rx.extend(fsf_ready)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _TransientWarmTransport()
        sc = EpsonScanner(tr)
        sc.open()
        st = sc.wait_until_warm(poll_interval_s=0.001)
        self.assertFalse(st.warming_up)
        self.assertEqual(tr.fsf_calls, 4)
        self.assertEqual(tr.reset_pipe_calls, 0)
        self.assertEqual(tr.can_calls, 0)
        self.assertEqual((tr._read_timeout_s, tr._write_timeout_s), (120, 15))
        self.assertGreaterEqual(EpsonScanner.WARMUP_POLL_READ_TIMEOUT_S, 25)
        self.assertGreaterEqual(EpsonScanner.WARMUP_POLL_WRITE_TIMEOUT_S, 10)
        self.assertIn((EpsonScanner.WARMUP_POLL_READ_TIMEOUT_S, EpsonScanner.WARMUP_POLL_WRITE_TIMEOUT_S), tr.timeout_history)

        # Verify initial_delay=True waits before the first FS F and respects cancel_event
        order: list[tuple[str, float]] = []
        tr_init = _TransientWarmTransport()
        tr_init.fsf_calls = 3  # next call returns fsf_ready
        orig_write = tr_init.write

        def _spy_write(data: bytes) -> int:
            if data == CMD_FS_STATUS:
                order.append(("FS_F", 0.0))
            return orig_write(data)

        tr_init.write = _spy_write  # type: ignore[method-assign]
        sc_init = EpsonScanner(tr_init)
        sc_init.open()
        sc_init._settle_delay = lambda secs, cancel_event=None: order.append(("DELAY", float(secs)))  # type: ignore[method-assign]
        st_init = sc_init.wait_until_warm(poll_interval_s=3.0, initial_delay=True)
        self.assertFalse(st_init.warming_up)
        self.assertEqual(order[0], ("DELAY", 3.0))
        self.assertEqual(order[1], ("FS_F", 0.0))

        order.clear()
        cancel_ev = threading.Event()
        cancel_ev.set()
        with self.assertRaises(InterruptedError):
            sc_init.wait_until_warm(cancel_event=cancel_ev, poll_interval_s=3.0, initial_delay=True)
        self.assertEqual(order, [])

        # Verify _run_esci2_pass_once() calls wait_until_warm(..., initial_delay=True) on status=146 + warming_up
        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        hdr_146 = bytes.fromhex("0292000000000000000000000000")
        hdr_ok = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        blk_ok = np.zeros((h_px, w_px, 3), dtype="<u2").tobytes() + b"\x00"

        class _InitDelaySpyTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self.fsg_calls = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self.fsg_calls += 1
                    if self.fsg_calls == 1:
                        self._rx.extend(hdr_146)
                    else:
                        self._rx.extend(hdr_ok)
                        self._rx.extend(blk_ok)
                elif payload == CMD_FS_STATUS:
                    self._rx.extend(fsf_warm)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr_pass = _InitDelaySpyTransport()
        sc_pass = EpsonScanner(tr_pass)
        sc_pass.open()
        seen_initial_delay: list[bool] = []

        def _fake_wait(**kw):
            seen_initial_delay.append(bool(kw.get("initial_delay", False)))
            return parse_fs_status(fsf_ready)

        sc_pass.wait_until_warm = _fake_wait  # type: ignore[method-assign]
        raw_pass = sc_pass._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-init-delay",
        )
        self.assertEqual(len(raw_pass), w_px * h_px * 3 * 2)
        self.assertEqual(seen_initial_delay, [True])

    def test_handshake_uses_short_timeout_and_restores_before_block_read(self) -> None:
        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        fss_params = bytes(64)
        expected_ir = np.full((h_px, w_px), 42000, dtype="<u2")
        hdr_ir = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 2, 1, 0)
        blk_ir = expected_ir.tobytes() + b"\x00"

        class _TimeoutSpyTransport(EpsonTransport):
            def __init__(self, *, timeout_first_fsg: bool = False) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.step_timeouts: list[tuple[str, int]] = []
                self.timeout_first_fsg = timeout_first_fsg
                self.fsg_calls = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_GET_PARAMS:
                    self._rx.extend(fss_params)
                elif payload == CMD_ESC_ENABLE_IR:
                    self.step_timeouts.append(("ESC_HASH", self._read_timeout_s))
                    self._rx.append(ACK)
                elif payload == CMD_FS_SET_PARAMS:
                    self.step_timeouts.append(("FS_W", self._read_timeout_s))
                    self._rx.append(ACK)
                elif len(payload) in (32, 64):
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self.fsg_calls += 1
                    self.step_timeouts.append(("FS_G", self._read_timeout_s))
                    if self.timeout_first_fsg and self.fsg_calls == 1:
                        self.close()
                        raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121, timeout=True)
                    self._rx.extend(hdr_ir)
                    self._rx.extend(blk_ir)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                if size == len(blk_ir) or size >= 1024:
                    self.step_timeouts.append(("BLOCK_READ", self._read_timeout_s))
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # Case 1: Normal IR pass uses short handshake timeout and restores 120s for block reads
        tr1 = _TimeoutSpyTransport()
        sc1 = EpsonScanner(tr1)
        sc1.open()
        sc1._settle_delay = lambda _s, cancel_event=None: None  # type: ignore[method-assign]
        raw1 = sc1._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="ir", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-hs-timeout",
        )
        np.testing.assert_array_equal(unpack_epson_16bit_ir(raw1, w_px, h_px), expected_ir)
        tmap = dict(tr1.step_timeouts)
        self.assertEqual(tmap["ESC_HASH"], EpsonScanner.HANDSHAKE_READ_TIMEOUT_S)
        self.assertEqual(tmap["FS_W"], EpsonScanner.HANDSHAKE_READ_TIMEOUT_S)
        self.assertEqual(tmap["FS_G"], EpsonScanner.HANDSHAKE_READ_TIMEOUT_S)
        self.assertEqual(tmap["BLOCK_READ"], EpsonScanner.BLOCK_READ_TIMEOUT_S)
        self.assertEqual((tr1._read_timeout_s, tr1._write_timeout_s), (120, 15))

        # Case 2: Timeout during IR FS G handshake triggers recover_stuck_session() and succeeds on retry
        tr2 = _TimeoutSpyTransport(timeout_first_fsg=True)
        sc2 = EpsonScanner(tr2)
        sc2.open()
        sc2._settle_delay = lambda _s, cancel_event=None: None  # type: ignore[method-assign]
        recovered_calls: list[int] = []

        def _fake_recover(cancel_event=None) -> bool:
            recovered_calls.append(1)
            tr2.open()
            return True

        sc2.recover_stuck_session = _fake_recover  # type: ignore[method-assign]
        raw2 = sc2._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="ir", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-hs-timeout-retry",
        )
        np.testing.assert_array_equal(unpack_epson_16bit_ir(raw2, w_px, h_px), expected_ir)
        self.assertEqual(len(recovered_calls), 1)
        self.assertEqual(tr2.fsg_calls, 2)
        self.assertEqual((tr2._read_timeout_s, tr2._write_timeout_s), (120, 15))

    def test_wait_until_warm_assembles_split_fsf_and_escalates_io_errors_for_retry(self) -> None:
        fsf_warm = bytes.fromhex("0300c000000000000080000000000000")
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        # 1. Split 16-byte FS F packet (first byte arrives alone, then remaining 15 bytes)
        class _SplitFsFTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self._reads: list[bytes] = []
                self.reset_pipe_calls = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def reset_pipe(self) -> bool:
                self.reset_pipe_calls += 1
                return True

            def write(self, data: bytes) -> int:
                if data == CMD_FS_STATUS:
                    self._reads = [fsf_ready[:1], fsf_ready[1:]]
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self._reads:
                    return b""
                chunk = self._reads.pop(0)
                if len(chunk) > size:
                    self._reads.insert(0, chunk[size:])
                    chunk = chunk[:size]
                return chunk

        tr_split = _SplitFsFTransport()
        sc_split = EpsonScanner(tr_split)
        sc_split.open()
        st = sc_split.wait_until_warm(poll_interval_s=0.001)
        self.assertFalse(st.warming_up)
        self.assertEqual(tr_split.reset_pipe_calls, 0)
        self.assertEqual((tr_split._read_timeout_s, tr_split._write_timeout_s), (120, 15))

        # 2. 3 consecutive I/O errors (121, 995, 995) escalate immediately to needs_reopen retry
        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        hdr_146 = bytes.fromhex("0292000000000000000000000000")
        hdr_ok = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        blk_ok = np.zeros((h_px, w_px, 3), dtype="<u2").tobytes() + b"\x00"

        class _WarmIoErrTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.fsf_calls = 0
                self.fsg_calls = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self.fsg_calls += 1
                    if self.fsg_calls == 1:
                        self._rx.extend(hdr_146)
                    else:
                        self._rx.extend(hdr_ok)
                        self._rx.extend(blk_ok)
                elif payload == CMD_FS_STATUS:
                    self.fsf_calls += 1
                    if self.fsf_calls == 1:
                        self._rx.extend(fsf_warm)
                    elif self.fsf_calls == 2:
                        raise EpsonTransportError("timeout", winerror=121, timeout=True)
                    elif self.fsf_calls in (3, 4):
                        raise EpsonTransportError("aborted", winerror=995, aborted=True)
                    else:
                        self._rx.extend(fsf_ready)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr_err = _WarmIoErrTransport()
        sc_err = EpsonScanner(tr_err)
        sc_err.open()
        orig_wait = sc_err.wait_until_warm
        sc_err.wait_until_warm = lambda **kw: orig_wait(poll_interval_s=0.001, **kw)  # type: ignore[method-assign]
        rec_calls: list[int] = []

        def _fake_recover(cancel_event=None) -> bool:
            rec_calls.append(1)
            tr_err.open()
            return True

        sc_err.recover_stuck_session = _fake_recover  # type: ignore[method-assign]
        raw = sc_err._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-warm-io-err",
        )
        self.assertEqual(len(raw), w_px * h_px * 3 * 2)
        self.assertEqual(len(rec_calls), 1)
        self.assertEqual(tr_err.fsf_calls, 4)  # 1 ready check + 3 consecutive I/O errors -> recover immediately
        self.assertEqual(tr_err.fsg_calls, 2)

    def test_plan_two_phase_ir_chunks_memory_budgets(self) -> None:
        from epson_studio.frame_geometry import DEFAULT_RGB_BATCH_BUDGET_BYTES, plan_two_phase_ir_chunks

        # 24x 135 (24x36mm) @ 2400 DPI -> 2 chunks of 12 (max_chunk_frames=12)
        f135 = [(0.0, 0.0, 24.0, 36.0)] * 24
        c24_2400 = plan_two_phase_ir_chunks(f135, 2400)
        self.assertEqual([len(c) for c in c24_2400], [12, 12])

        # 24x 135 (24x36mm) @ 4800 DPI -> ~183 MiB each -> 8 chunks of 3 (<= 700 MiB)
        c24_4800 = plan_two_phase_ir_chunks(f135, 4800, budget_bytes=DEFAULT_RGB_BATCH_BUDGET_BYTES)
        self.assertEqual([len(c) for c in c24_4800], [3] * 8)

        # 4x 120 6x4.5 (59x45mm) @ 2400 DPI -> 1 chunk of 4 (~570 MiB total)
        f120 = [(0.0, 0.0, 59.0, 45.0)] * 4
        c4_120 = plan_two_phase_ir_chunks(f120, 2400)
        self.assertEqual([len(c) for c in c4_120], [4])

        # 2x 4x5 (100x125mm) @ 2400 DPI -> ~670 MiB each -> 2 single-frame chunks
        f45 = [(0.0, 0.0, 100.0, 125.0)] * 2
        c2_45 = plan_two_phase_ir_chunks(f45, 2400)
        self.assertEqual([len(c) for c in c2_45], [1, 1])

    def test_two_phase_ir_batch_scan_order_chunking_and_rotation(self) -> None:
        from epson_studio.gui.workers import ExportWorker, FlatbedScanWorker

        ops: list[tuple[str, int]] = []

        class _PhaseSpySim(SimulatedEpsonScanner):
            def scan_window(self, x_mm, y_mm, w_mm, h_mm, dpi=300, include_ir=True, **kw):
                tag = "rgb_ir" if include_ir else "rgb"
                ops.append((tag, int(round(y_mm))))
                return super().scan_window(x_mm, y_mm, w_mm, h_mm, dpi=dpi, include_ir=include_ir, **kw)

            def scan_window_ir_only(self, x_mm, y_mm, w_mm, h_mm, dpi=300, target_shape=None, **kw):
                ops.append(("ir", int(round(y_mm))))
                return super().scan_window_ir_only(
                    x_mm, y_mm, w_mm, h_mm, dpi=dpi, target_shape=target_shape, **kw
                )

        class _QuickExport(ExportWorker):
            def run(self) -> None:
                while True:
                    job = self._queue.get()
                    if job is None:
                        with self._state_lock:
                            self._pending_jobs = 0
                            self._idle_event.set()
                        return
                    try:
                        ops.append(("export", int(job["frame_index"])))
                    finally:
                        with self._state_lock:
                            self._pending_jobs = max(0, self._pending_jobs - 1)
                            if self._pending_jobs == 0:
                                self._idle_event.set()

        frames = [
            FrameBox(1, 20.0, 10.0, 24.0, 36.0, True, 0.0),
            FrameBox(2, 20.0, 50.0, 24.0, 36.0, True, 12.0),
            FrameBox(3, 20.0, 95.0, 24.0, 36.0, True, 0.0),
            FrameBox(4, 20.0, 140.0, 24.0, 36.0, True, 0.0),
        ]

        # 1. Single chunk: all 4 RGB first, then all 4 IR with serialized export and upright rotated crop
        ops.clear()
        emitted: list[tuple[int, ScanResult]] = []
        exp = _QuickExport()
        exp.start()
        sync_ev = threading.Event()
        worker = FlatbedScanWorker(
            _PhaseSpySim(),
            "scan_frames",
            frames=frames,
            scan_cfg={"dpi": 300, "include_ir": True},
            export_worker=exp,
            export_sync_event=sync_ev,
            inter_frame_delay_s=0.0,
            strip_oneshot=False,
        )

        def _on_frame(fidx: int, res) -> None:
            emitted.append((fidx, res))
            exp.enqueue({"frame_index": fidx})
            sync_ev.set()

        worker.frameScanned.connect(_on_frame)
        try:
            worker.start()
            while worker.isRunning():
                QCoreApplication.processEvents()
                time.sleep(0.01)
            QCoreApplication.processEvents()
            exp.wait_until_idle(timeout_s=5.0)
        finally:
            exp.stop()
            exp.wait(2000)

        self.assertEqual([t for t, _ in ops[:4]], ["rgb", "rgb", "rgb", "rgb"])
        self.assertEqual([t for t, _ in ops[4:]], ["ir", "export", "ir", "export", "ir", "export", "ir", "export"])
        self.assertEqual([f for f, _ in emitted], [1, 2, 3, 4])
        # Frame 2 (rotated 12 deg) returned upright cropped RGB + aligned IR
        rot_res = emitted[1][1]
        self.assertEqual(rot_res.rgb.shape[:2], (mm_to_epson_px(36.0, 300), mm_to_epson_px(24.0, 300)))
        self.assertIsNotNone(rot_res.ir)
        assert rot_res.ir is not None
        self.assertEqual(rot_res.ir.shape[:2], rot_res.rgb.shape[:2])
        self.assertAlmostEqual(float(rot_res.stitch_info["pre_rotated_deg"]), 12.0, places=2)

        # 2. Tight RAM budget forces 2 chunks of 2 (rgb, rgb, ir, ir, rgb, rgb, ir, ir)
        ops.clear()
        unrot_frames = [
            FrameBox(1, 20.0, 10.0, 24.0, 36.0, True, 0.0),
            FrameBox(2, 20.0, 50.0, 24.0, 36.0, True, 0.0),
            FrameBox(3, 20.0, 95.0, 24.0, 36.0, True, 0.0),
            FrameBox(4, 20.0, 140.0, 24.0, 36.0, True, 0.0),
        ]
        one_frame_bytes = mm_to_epson_px(24.0, 300) * mm_to_epson_px(36.0, 300) * 3 * 2
        worker2 = FlatbedScanWorker(
            _PhaseSpySim(),
            "scan_frames",
            frames=unrot_frames,
            scan_cfg={"dpi": 300, "include_ir": True},
            inter_frame_delay_s=0.0,
            rgb_budget_bytes=int(one_frame_bytes * 2.5),
            strip_oneshot=False,
        )
        worker2.start()
        worker2.wait(5000)
        QCoreApplication.processEvents()
        self.assertEqual([t for t, _ in ops], ["rgb", "rgb", "ir", "ir", "rgb", "rgb", "ir", "ir"])

    def test_recovery_and_status146_backoff_delays(self) -> None:
        from epson_studio.esci2 import CMD_ESC_RESET
        from epson_studio.gui.workers import FlatbedScanWorker

        self.assertGreaterEqual(EpsonScanner.RECOVERY_STEP_SETTLE_S, 0.3)
        self.assertGreaterEqual(EpsonScanner.POST_RECOVERY_RETRY_SETTLE_S, 0.5)
        self.assertGreaterEqual(EpsonScanner.RECONNECT_SETTLE_S, 0.5)
        self.assertGreaterEqual(EpsonScanner.STATUS_146_PRE_PROBE_SETTLE_S, 0.3)
        self.assertGreaterEqual(FlatbedScanWorker.RGB_PHASE_INTER_FRAME_SETTLE_S, 0.3)

        # 1. recover_stuck_session settles after CAN, ESC @, and reset_pipe before FS F probes
        events: list[tuple[str, float]] = []

        class _BackoffRecoveryTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._stage_step = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def reset_pipe(self) -> bool:
                events.append(("RESET_PIPE", 0.0))
                return True

            def reopen(self, delay_s: float = 1.5, cancel_event=None) -> EpsonDeviceSummary:
                events.append(("REOPEN", float(delay_s)))
                self._open = True
                return self.open()

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == bytes([CAN]):
                    events.append(("CAN", 0.0))
                elif payload == CMD_ESC_RESET:
                    events.append(("ESC_RESET", 0.0))
                elif payload == CMD_FS_STATUS:
                    self._stage_step += 1
                    events.append(("FS_F", float(self._stage_step)))
                    if self._stage_step <= 4:
                        self._rx.append(NAK)  # triggers ESC @, Stage 2 reopen + CAN, then Stage 3 reset_pipe
                    else:
                        self._rx.extend(bytes.fromhex("0100c000000000000080000000000000"))
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        sc_rec = EpsonScanner(_BackoffRecoveryTransport())
        sc_rec.open()
        sc_rec._settle_delay = lambda secs, cancel_event=None: events.append(("DELAY", float(secs)))  # type: ignore[method-assign]
        self.assertTrue(sc_rec.recover_stuck_session())

        idx_can1 = next(i for i, e in enumerate(events) if e[0] == "CAN")
        idx_fsf1 = next(i for i, e in enumerate(events) if e == ("FS_F", 1.0))
        idx_esc = next(i for i, e in enumerate(events) if e[0] == "ESC_RESET")
        idx_fsf2 = next(i for i, e in enumerate(events) if e == ("FS_F", 2.0))
        idx_reopen = next(i for i, e in enumerate(events) if e[0] == "REOPEN")
        idx_can_reopen = next(i for i in range(idx_reopen + 1, len(events)) if events[i][0] == "CAN")
        idx_fsf4 = next(i for i, e in enumerate(events) if e == ("FS_F", 4.0))
        idx_rst = next(i for i, e in enumerate(events) if e[0] == "RESET_PIPE")
        idx_can_rst = next(i for i in range(idx_rst + 1, len(events)) if events[i][0] == "CAN")
        idx_fsf5 = next(i for i, e in enumerate(events) if e == ("FS_F", 5.0))

        self.assertLess(idx_reopen, idx_rst)
        self.assertIn(("DELAY", EpsonScanner.RECOVERY_STEP_SETTLE_S), events[idx_can1:idx_fsf1])
        self.assertIn(("DELAY", EpsonScanner.RECOVERY_STEP_SETTLE_S), events[idx_esc:idx_fsf2])
        self.assertIn(("DELAY", EpsonScanner.RECOVERY_STEP_SETTLE_S), events[idx_can_reopen:idx_fsf4])
        self.assertIn(("DELAY", EpsonScanner.RECOVERY_STEP_SETTLE_S), events[idx_rst:idx_can_rst])
        self.assertIn(("DELAY", EpsonScanner.RECOVERY_STEP_SETTLE_S), events[idx_can_rst:idx_fsf5])

        # 2. _run_esci2_pass waits POST_RECOVERY_RETRY_SETTLE_S after successful recovery before retry
        pass_events: list[tuple[str, float]] = []
        sc_p = EpsonScanner(EpsonTransport())
        sc_p._settle_delay = lambda secs, cancel_event=None: pass_events.append(("DELAY", float(secs)))  # type: ignore[method-assign]
        attempts = 0

        def _fake_once(**_kw):
            nonlocal attempts
            attempts += 1
            pass_events.append(("ONCE", float(attempts)))
            if attempts == 1:
                raise EpsonTransportError("timeout", winerror=121, timeout=True)
            return b"\x00" * 12

        sc_p._run_esci2_pass_once = _fake_once  # type: ignore[method-assign]
        sc_p.recover_stuck_session = lambda cancel_event=None: (pass_events.append(("RECOVER", 0.0)) or True)  # type: ignore[method-assign]
        sc_p._run_esci2_pass(
            x_px=0, y_px=0, w_px=2, h_px=1, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-post-rec",
        )
        self.assertEqual(
            pass_events,
            [("ONCE", 1.0), ("RECOVER", 0.0), ("DELAY", EpsonScanner.POST_RECOVERY_RETRY_SETTLE_S), ("ONCE", 2.0)],
        )

        # 3. 02 92 waits STATUS_146_PRE_PROBE_SETTLE_S before first FS F, and FS W NAK delay is cancellable
        s146_events: list[tuple[str, float]] = []
        w_px = mm_to_epson_px(2.0, 300)
        h_px = mm_to_epson_px(2.0, 300)
        hdr_146 = bytes.fromhex("0292000000000000000000000000")
        hdr_ok = struct.pack("<BBIII", STX, 0x12, w_px * h_px * 3 * 2, 1, 0)
        blk_ok = np.zeros((h_px, w_px, 3), dtype="<u2").tobytes() + b"\x00"
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _PreProbeTransport(EpsonTransport):
            def __init__(self, *, nak_fsw: bool = False) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._fsg = 0
                self._nak_fsw = nak_fsw

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS:
                    self._rx.append(NAK if self._nak_fsw else ACK)
                elif len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self._fsg += 1
                    if self._fsg == 1:
                        s146_events.append(("FS_G_146", 0.0))
                        self._rx.extend(hdr_146)
                    else:
                        s146_events.append(("FS_G_OK", 0.0))
                        self._rx.extend(hdr_ok)
                        self._rx.extend(blk_ok)
                elif payload == CMD_FS_STATUS:
                    s146_events.append(("FS_F", 0.0))
                    self._rx.extend(fsf_ready)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        sc_146 = EpsonScanner(_PreProbeTransport())
        sc_146.open()
        sc_146._settle_delay = lambda secs, cancel_event=None: s146_events.append(("DELAY", float(secs)))  # type: ignore[method-assign]
        sc_146._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-pre-probe",
        )
        i_146 = s146_events.index(("FS_G_146", 0.0))
        i_fsf = s146_events.index(("FS_F", 0.0))
        self.assertIn(("DELAY", EpsonScanner.STATUS_146_PRE_PROBE_SETTLE_S), s146_events[i_146:i_fsf])

        cancel_ev = threading.Event()
        sc_nak = EpsonScanner(_PreProbeTransport(nak_fsw=True))
        sc_nak.open()
        orig_settle = sc_nak._settle_delay

        def _cancel_on_delay(secs: float, ce=None) -> None:
            if ce is not None:
                ce.set()
            orig_settle(secs, ce)

        sc_nak._settle_delay = _cancel_on_delay  # type: ignore[method-assign]
        with self.assertRaises(InterruptedError):
            sc_nak._run_esci2_pass_once(
                x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
                color_mode="rgb", film_type="color_negative",
                cancel_event=cancel_ev, progress_cb=None, label="mock-nak-cancel",
            )

    def test_zero_copy_preallocated_bytearray_unpack(self) -> None:
        rgb_src = np.arange(2 * 3 * 3, dtype="<u2").reshape((2, 3, 3))
        rgb_buf = bytearray(rgb_src.tobytes())
        rgb_out = unpack_epson_16bit_rgb(rgb_buf, 3, 2)
        self.assertTrue(np.shares_memory(rgb_out, rgb_buf))
        self.assertTrue(rgb_out.flags.writeable)
        np.testing.assert_array_equal(rgb_out, rgb_src)

        ir_src = np.arange(2 * 3, dtype="<u2").reshape((2, 3))
        ir_buf = bytearray(ir_src.tobytes())
        ir_out = unpack_epson_16bit_ir(ir_buf, 3, 2)
        self.assertTrue(np.shares_memory(ir_out, ir_buf))
        self.assertTrue(ir_out.flags.writeable)
        np.testing.assert_array_equal(ir_out, ir_src)

        # Verify EpsonScanner._run_esci2_pass() returns pre-allocated bytearray across multiple blocks
        w_px, h_px = 4, 2
        expected = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        raw_exp = expected.tobytes()
        blk_sz = 24
        hdr = struct.pack("<BBIII", STX, 0x12, blk_sz, 2, 0)

        class _MultiBlockTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._open = False
                self._rx = bytearray()
                self._acks = 0

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                self.summary = EpsonDeviceSummary(device_path="mock://v700", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._open = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self._rx.extend(hdr)
                    self._rx.extend(raw_exp[:blk_sz] + b"\x00")
                elif payload == bytes([ACK]):
                    self._acks += 1
                    self._rx.extend(raw_exp[blk_sz:] + b"\x00")
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        sc = EpsonScanner(_MultiBlockTransport())
        sc.open()
        raw = sc._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=300,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-prealloc",
        )
        self.assertIsInstance(raw, bytearray)
        got = unpack_epson_16bit_rgb(raw, w_px, h_px)
        self.assertTrue(np.shares_memory(got, raw))
        np.testing.assert_array_equal(got, expected)

    def test_plan_vertical_strip_groups_layouts_and_guards(self) -> None:
        from epson_studio.frame_geometry import plan_vertical_strip_groups

        # 1. 120 6x4.5 4 cuts (1 column) @ 2400 DPI -> 2 strips of 2 (each <= 350 MiB)
        f120 = [(57.0, 49.0 + i * 47.0, 59.0, 45.0) for i in range(4)]
        g120 = plan_vertical_strip_groups(f120, 2400, 149.0, 246.0)
        self.assertEqual([g.frame_positions for g in g120], [[0, 1], [2, 3]])

        # 1b. 120 6x7 2 cuts @ 2400 DPI (~456 MiB combined) -> 2 individual passes (<= 350 MiB each)
        f67 = [(58.9, 50.6, 58.2, 72.8), (58.6, 126.5, 58.2, 72.8)]
        g67 = plan_vertical_strip_groups(f67, 2400, 149.0, 246.0)
        self.assertEqual([g.frame_positions for g in g67], [[0], [1]])

        # 2. 135 24 cuts (4 columns x 6 cuts, passed in row-major order!) @ 2400 DPI -> 4 strips of 6
        f135_rowmajor = [
            (10.0 + col * 30.0, 10.0 + row * 38.0, 24.0, 36.0)
            for row in range(6)
            for col in range(4)
        ]
        g135_2400 = plan_vertical_strip_groups(f135_rowmajor, 2400, 149.0, 246.0)
        self.assertEqual(len(g135_2400), 4)
        self.assertTrue(all(len(g.frame_positions) == 6 for g in g135_2400))

        # 3. 135 24 cuts @ 4800 DPI -> split within 350 MiB budget per strip, covering all 24 frames
        from epson_studio.frame_geometry import DEFAULT_STRIP_ONESHOT_BUDGET_BYTES, estimate_rgb_frame_bytes

        g135_4800 = plan_vertical_strip_groups(f135_rowmajor, 4800, 149.0, 246.0)
        covered = sorted(i for g in g135_4800 for i in g.frame_positions)
        self.assertEqual(covered, list(range(24)))
        self.assertGreater(len(g135_4800), 4)
        self.assertTrue(
            all(
                estimate_rgb_frame_bytes(g.union_window_mm[2], g.union_window_mm[3], 4800)
                <= DEFAULT_STRIP_ONESHOT_BUDGET_BYTES
                for g in g135_4800
            )
        )

        # 4. Sparse frames (Cut 1 at y=10 + Cut 6 at y=202) -> fill ratio < 0.60 -> NOT merged
        sparse = [(20.0, 10.0, 24.0, 36.0), (20.0, 202.0, 24.0, 36.0)]
        g_sparse = plan_vertical_strip_groups(sparse, 2400, 149.0, 246.0)
        self.assertEqual([g.frame_positions for g in g_sparse], [[0], [1]])

    def test_vertical_strip_oneshot_worker_crop_rotation_and_multistrip_ir(self) -> None:
        from epson_studio.gui.workers import FlatbedScanWorker

        calls: list[tuple[str, float, float, float, float]] = []
        last_strip_rgb: list[np.ndarray] = []

        class _StripSpySim(SimulatedEpsonScanner):
            def scan_window(self, x_mm, y_mm, w_mm, h_mm, dpi=300, include_ir=True, **kw):
                tag = "rgb_ir" if include_ir else "rgb"
                calls.append((tag, float(x_mm), float(y_mm), float(w_mm), float(h_mm)))
                res = super().scan_window(x_mm, y_mm, w_mm, h_mm, dpi=dpi, include_ir=include_ir, **kw)
                last_strip_rgb.append(res.rgb)
                return res

            def scan_window_ir_only(self, x_mm, y_mm, w_mm, h_mm, dpi=300, target_shape=None, **kw):
                calls.append(("ir", float(x_mm), float(y_mm), float(w_mm), float(h_mm)))
                return super().scan_window_ir_only(
                    x_mm, y_mm, w_mm, h_mm, dpi=dpi, target_shape=target_shape, **kw
                )

        # Case 1: 4 cuts in 1 column (with 1 rotated frame at 12 deg) -> 1 single RGB+IR strip pass!
        frames_1col = [
            FrameBox(1, 50.0, 20.0, 30.0, 24.0, True, 0.0),
            FrameBox(2, 50.0, 46.0, 30.0, 24.0, True, 12.0),
            FrameBox(3, 50.0, 74.0, 30.0, 24.0, True, 0.0),
            FrameBox(4, 50.0, 100.0, 30.0, 24.0, True, 0.0),
        ]
        emitted: list[tuple[int, ScanResult]] = []
        w1 = FlatbedScanWorker(
            _StripSpySim(),
            "scan_frames",
            frames=frames_1col,
            scan_cfg={"dpi": 300, "include_ir": True},
            inter_frame_delay_s=0.0,
        )
        w1.frameScanned.connect(lambda fidx, res: emitted.append((fidx, res)))
        w1.start()
        w1.wait(5000)
        QCoreApplication.processEvents()

        self.assertEqual([c[0] for c in calls], ["rgb_ir"])
        self.assertEqual([f for f, _ in emitted], [1, 2, 3, 4])
        parent_rgb = last_strip_rgb[0]
        for fidx, res in emitted:
            self.assertFalse(np.shares_memory(res.rgb, parent_rgb))
            self.assertIsNotNone(res.ir)
            assert res.ir is not None
            self.assertEqual(res.ir.shape[:2], res.rgb.shape[:2])
        # Frame 2 (rotated 12 deg) straightened to exact upright size
        rot_res = emitted[1][1]
        self.assertEqual(rot_res.rgb.shape[:2], (mm_to_epson_px(24.0, 300), mm_to_epson_px(30.0, 300)))
        self.assertAlmostEqual(float(rot_res.stitch_info["pre_rotated_deg"]), 12.0, places=2)

        # Case 2: 2 columns x 2 cuts = 4 frames -> 2 strips executed in 2-phase IR order (4 passes instead of 8!)
        calls.clear()
        emitted.clear()
        frames_2col = [
            FrameBox(1, 20.0, 20.0, 24.0, 36.0, True, 0.0),
            FrameBox(2, 20.0, 58.0, 24.0, 36.0, True, 0.0),
            FrameBox(3, 80.0, 20.0, 24.0, 36.0, True, 0.0),
            FrameBox(4, 80.0, 58.0, 24.0, 36.0, True, 0.0),
        ]
        w2 = FlatbedScanWorker(
            _StripSpySim(),
            "scan_frames",
            frames=frames_2col,
            scan_cfg={"dpi": 300, "include_ir": True},
            inter_frame_delay_s=0.0,
        )
        w2.frameScanned.connect(lambda fidx, res: emitted.append((fidx, res)))
        w2.start()
        w2.wait(5000)
        QCoreApplication.processEvents()

        self.assertEqual([c[0] for c in calls], ["rgb", "rgb", "ir", "ir"])
        self.assertEqual([f for f, _ in emitted], [1, 2, 3, 4])

    def test_safe_inner_crop_excludes_bright_glass_dark_holder_and_rotated_corners(self) -> None:
        from epson_studio.frame_geometry import compute_rotated_aabb_mm, extract_rotated_scan_result
        from epson_studio.models import ScanResult

        # Clean 16-bit C-41 film interior
        ih, iw = 240, 300
        gy = np.linspace(0.28, 0.92, ih, dtype=np.float32)[:, None]
        gx = np.linspace(0.86, 0.42, iw, dtype=np.float32)[None, :]
        tone = np.clip(gy * 0.72 + gx * 0.28, 0.22, 0.96)
        base_c41 = np.array([0.66, 0.40, 0.29], dtype=np.float32)
        clean_rgb = np.clip(tone[..., None] * base_c41[None, None, :] * 65535.0, 0, 65535).astype(np.uint16)

        diag_clean: dict = {}
        dev_clean = develop_film_frame(
            clean_rgb,
            RenderParams(film_type="color_negative", ir_dust_removal=False),
            output_16bit=False,
            ir_diag=diag_clean,
        )
        med_clean = float(np.median(dev_clean[48:192, 60:240]))

        # Variant (a): 8% bright saturated white glass leak + dark holder plastic border (lum ~ 0.018)
        pad_y, pad_x = 24, 30  # ~8% of padded dims
        bh, bw = ih + 2 * pad_y, iw + 2 * pad_x
        bordered = np.full((bh, bw, 3), 1200, dtype=np.uint16)
        bordered[: pad_y // 2, :] = 65200
        bordered[-(pad_y // 2) :, :] = 65200
        bordered[:, : pad_x // 2] = 65200
        bordered[:, -(pad_x // 2) :] = 65200
        bordered[pad_y : pad_y + ih, pad_x : pad_x + iw] = clean_rgb

        diag_b: dict = {}
        dev_b = develop_film_frame(
            bordered,
            RenderParams(film_type="color_negative", ir_dust_removal=False),
            output_16bit=False,
            ir_diag=diag_b,
        )
        med_b = float(np.median(dev_b[pad_y + 24 : pad_y + ih - 24, pad_x + 30 : pad_x + iw - 30]))
        self.assertLess(abs(med_b - med_clean), 15.0)
        self.assertLess(diag_b["applied_base_rgb_norm"][0], 0.75)
        self.assertLess(diag_b["applied_base_rgb_norm"][2], 0.40)
        self.assertGreaterEqual(diag_b["border_margin"], 0.08)
        self.assertEqual(diag_b["exposure_cal_mode"], "per_frame_recalculated")
        self.assertIsNotNone(diag_b["stats_valid_film_ratio"])
        self.assertGreater(diag_b["stats_valid_film_ratio"], 0.5)

        # Variant (b): Same bordered frame WITH near-saturated IR channel (glass=65535, holder=200)
        ir_b = np.full((bh, bw), 65200, dtype=np.uint16)
        ir_b[:pad_y, :] = 200
        ir_b[-pad_y:, :] = 200
        ir_b[:, :pad_x] = 200
        ir_b[:, -pad_x:] = 200
        ir_b[: pad_y // 2, :] = 65535  # bare glass saturates V700 IR!
        diag_ir: dict = {}
        dev_ir = develop_film_frame(
            bordered,
            RenderParams(film_type="color_negative", ir_dust_removal=True),
            raw_ir=ir_b,
            dpi=600,
            output_16bit=False,
            ir_diag=diag_ir,
        )
        med_ir = float(np.median(dev_ir[pad_y + 24 : pad_y + ih - 24, pad_x + 30 : pad_x + iw - 30]))
        self.assertLess(abs(med_ir - med_clean), 15.0)
        self.assertLess(diag_ir["applied_base_rgb_norm"][2], 0.40)
        self.assertGreaterEqual(diag_ir["border_margin"], 0.08)

        # Variant (c): Rotated frame extracted via extract_rotated_scan_result with black corners & bright glass
        dpi = 300
        px_per_mm = dpi / 25.4
        bed_w_mm, bed_h_mm = 120.0, 120.0
        bed_w_px, bed_h_px = mm_to_epson_px(bed_w_mm, dpi), mm_to_epson_px(bed_h_mm, dpi)
        bed = np.full((bed_h_px, bed_w_px, 3), 65000, dtype=np.uint16)
        box = FrameBox(1, 35.0, 35.0, 30.0, 24.0, True, rotation_deg=12.0)
        cx_p = (box.x_mm + box.w_mm * 0.5) * px_per_mm
        cy_p = (box.y_mm + box.h_mm * 0.5) * px_per_mm
        fw_p = mm_to_epson_px(box.w_mm * 0.88, dpi)
        fh_p = mm_to_epson_px(box.h_mm * 0.88, dpi)
        film_rot = cv2.resize(clean_rgb, (fw_p, fh_p), interpolation=cv2.INTER_LINEAR)
        rad = np.deg2rad(box.rotation_deg)
        mat = cv2.getRotationMatrix2D((fw_p * 0.5, fh_p * 0.5), -box.rotation_deg, 1.0)
        mat[0, 2] += cx_p - fw_p * 0.5
        mat[1, 2] += cy_p - fh_p * 0.5
        warped_film = cv2.warpAffine(film_rot.astype(np.float32), mat, (bed_w_px, bed_h_px), borderValue=0)
        warped_mask = cv2.warpAffine(np.ones((fh_p, fw_p), dtype=np.uint8), mat, (bed_w_px, bed_h_px), borderValue=0)
        bed[warped_mask > 0] = np.clip(np.rint(warped_film[warped_mask > 0]), 0, 65535).astype(np.uint16)
        ax, ay, aw, ah = compute_rotated_aabb_mm(box, bed_w_mm, bed_h_mm, dpi)
        x0_p, y0_p = mm_to_epson_px(ax, dpi), mm_to_epson_px(ay, dpi)
        w_p = min(bed_w_px - x0_p, mm_to_epson_px(aw, dpi))
        h_p = min(bed_h_px - y0_p, mm_to_epson_px(ah, dpi))
        raw_res = ScanResult(
            rgb=bed[y0_p : y0_p + h_p, x0_p : x0_p + w_p].copy(),
            ir=None,
            dpi=dpi,
            bit_depth=16,
            width_px=w_p,
            height_px=h_p,
            x_mm=ax,
            y_mm=ay,
            w_mm=w_p / px_per_mm,
            h_mm=h_p / px_per_mm,
        )
        upright = extract_rotated_scan_result(raw_res, box)
        diag_rot: dict = {}
        dev_rot = develop_film_frame(
            upright.rgb,
            RenderParams(film_type="color_negative", ir_dust_removal=False),
            output_16bit=False,
            ir_diag=diag_rot,
        )
        rh, rw = dev_rot.shape[:2]
        med_rot = float(np.median(dev_rot[rh // 4 : (3 * rh) // 4, rw // 4 : (3 * rw) // 4]))
        self.assertLess(abs(med_rot - med_clean), 18.0)
        self.assertLess(diag_rot["applied_base_rgb_norm"][2], 0.40)

    def test_color_lock_ir_consistency_and_tab1_export_parity(self) -> None:
        from epson_studio.models import ScanResult
        from epson_studio.processing import extract_strip_calibration

        # Build two synthetic C-41 frames where frame B has lower blue base (like F38 B=0.273 vs lock B=0.341)
        h, w = 220, 280
        gy = np.linspace(0.25, 0.90, h, dtype=np.float32)[:, None]
        gx = np.linspace(0.85, 0.45, w, dtype=np.float32)[None, :]
        tone = np.clip(gy * 0.70 + gx * 0.30, 0.20, 0.95)
        frame_a = np.clip(tone[..., None] * np.array([0.69, 0.44, 0.34], dtype=np.float32) * 65535.0, 0, 65535).astype(np.uint16)
        frame_b = np.clip(tone[..., None] * np.array([0.68, 0.42, 0.27], dtype=np.float32) * 65535.0, 0, 65535).astype(np.uint16)
        ir_b = np.full((h, w), 65200, dtype=np.uint16)

        cal = extract_strip_calibration([frame_a, frame_b], film_type="color_negative")
        self.assertIn("border_margin", cal)
        self.assertIn("valid_film_ratio", cal)
        frame_b_base_b = float(np.percentile(frame_b[22:-22, 28:-28, 2].astype(np.float32) / 65535.0, 99.6))
        self.assertGreater(cal["base_rgb_norm"][2], frame_b_base_b + 0.03)

        p_lock_ir = RenderParams(film_type="color_negative", ir_dust_removal=True, locked_calibration=cal)
        p_lock_no_ir = RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal)
        diag_ir: dict = {}
        diag_no_ir: dict = {}
        out_ir = develop_film_frame(frame_b, p_lock_ir, raw_ir=ir_b, dpi=600, output_16bit=False, ir_diag=diag_ir)
        out_no_ir = develop_film_frame(frame_b, p_lock_no_ir, raw_ir=None, output_16bit=False, ir_diag=diag_no_ir)

        # Clean pixels MUST match identically with zero blue shadow-floor lift!
        diff = np.abs(out_ir.astype(np.int16) - out_no_ir.astype(np.int16))
        self.assertLessEqual(float(np.median(diff)), 1.0)
        self.assertEqual(diag_ir["exposure_cal_mode"], "locked_reused")
        self.assertEqual(diag_no_ir["exposure_cal_mode"], "locked_reused")
        self.assertEqual(diag_ir["applied_base_rgb_norm"], diag_no_ir["applied_base_rgb_norm"])
        self.assertEqual(diag_ir["applied_d_low"], diag_no_ir["applied_d_low"])
        self.assertEqual(diag_ir["applied_d_high"], diag_no_ir["applied_d_high"])

        # Tab 1 render_graded_overview MUST match develop_film_frame when raw_overview_rgb is passed
        ov_raw = np.full((300, 620, 3), 1200, dtype=np.uint16)
        ov_raw[40 : 40 + h, 20 : 20 + w] = frame_a
        ov_raw[40 : 40 + h, 320 : 320 + w] = frame_b
        box_a = FrameBox(1, 20.0, 40.0, float(w), float(h), True, 0.0)
        box_b = FrameBox(2, 320.0, 40.0, float(w), float(h), True, 0.0)
        base_u8 = np.zeros((300, 620, 3), dtype=np.uint8)
        graded, _ = render_graded_overview(
            base_u8,
            ov_raw,
            [box_a, box_b],
            {1: RenderParams(film_type="color_negative"), 2: RenderParams(film_type="color_negative")},
            bed_w_mm=620.0,
            bed_h_mm=300.0,
            film_type="color_negative",
            locked_cal=cal,
        )
        tab1_b = graded[40 : 40 + h, 320 : 320 + w]
        self.assertLessEqual(float(np.median(np.abs(tab1_b.astype(np.int16) - out_no_ir.astype(np.int16)))), 1.0)

        # Rotated box in Tab 1 overview must also render cleanly with raw_overview_rgb
        box_rot = FrameBox(3, 320.0, 40.0, float(w), float(h), True, 8.0)
        graded_rot, anns_rot = render_graded_overview(
            base_u8,
            ov_raw,
            [box_rot],
            {3: RenderParams(film_type="color_negative")},
            bed_w_mm=620.0,
            bed_h_mm=300.0,
            film_type="color_negative",
            locked_cal=cal,
        )
        self.assertIn("∠+8.0°", anns_rot[3])
        self.assertGreater(float(graded_rot[100:200, 400:500].mean()), 20.0)

        # MainWindow lifecycle: new overview refreshes lock; source switch clears stale lock
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_lock.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                ov1 = win.sim_scanner.scan_overview(dpi=150, option_unit="tpu")
                win._on_overview_ready(ov1)
                win._on_color_lock_toggled(True)
                self.assertIsNotNone(win._locked_calibration)
                old_cal = dict(win._locked_calibration)

                # Simulate new overview with different exposure scale -> lock refreshes automatically
                ov2 = ScanResult(
                    np.clip(ov1.rgb.astype(np.float32) * 0.72, 0, 65535).astype(np.uint16),
                    None,
                    ov1.dpi,
                    16,
                    ov1.width_px,
                    ov1.height_px,
                    0.0,
                    0.0,
                    ov1.w_mm,
                    ov1.h_mm,
                    option_unit="tpu",
                )
                win._on_overview_ready(ov2)
                self.assertIsNotNone(win._locked_calibration)
                self.assertNotEqual(win._locked_calibration["base_rgb_norm"], old_cal["base_rgb_norm"])

                # Switching source from tpu to tpu2 clears stale lock
                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu2"))
                self.assertIsNone(win._locked_calibration)
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_develop_overview_preview_suppresses_holder_notch_and_glass_penumbra(self) -> None:
        h, w = 240, 320
        raw = np.full((h, w, 3), 63500, dtype=np.uint16)  # bare glass (lum ~ 0.97)
        raw[:160, :] = (600, 600, 600)  # black plastic holder
        cv2.circle(raw, (220, 160), 22, (63500, 63500, 63500), -1)  # circular finger notch exposing glass
        raw = cv2.GaussianBlur(raw, (11, 11), 2.5)  # optical flare / penumbra transition band
        # Paint C-41 film frame inside holder with lighter base and denser subject
        raw[20:130, 30:140] = (40000, 24000, 16000)
        raw[40:110, 50:120] = (18000, 12000, 8000)

        prev = develop_overview_preview(raw, film_type="color_negative")
        self.assertEqual(prev.dtype, np.uint8)
        # Entire blurred holder-glass boundary & circular notch band must stay dark neutral (no orange/white glare)
        self.assertLess(int(prev[140:195, :].max()), 80)
        # C-41 film interior retains positive contrast
        self.assertGreater(int(prev[45:105, 55:115].mean()), int(prev[25:35, 35:135].mean()) + 20)

    def test_multi_frame_color_lock_preserves_average_brightness_with_outlier_frame(self) -> None:
        from epson_studio.processing import extract_strip_calibration

        h, w = 160, 200
        gy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        gx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
        grad = 0.7 * gy + 0.3 * gx
        base_c41 = np.array([0.68, 0.43, 0.34], dtype=np.float32)

        def _make_frame(d_lo: float, d_hi: float, base: np.ndarray = base_c41) -> np.ndarray:
            d = d_lo + (d_hi - d_lo) * grad
            rgb = np.clip(base[None, None, :] * (10.0 ** (-d[..., None])), 0.0, 1.0)
            return np.clip(rgb * 65535.0, 0, 65535).astype(np.uint16)

        # 3 normal frames + 1 high-contrast outlier (~2x wider density span)
        frames = [
            _make_frame(0.02, 0.36, np.array([0.66, 0.40, 0.29], dtype=np.float32)),
            _make_frame(0.01, 0.72, np.array([0.68, 0.42, 0.27], dtype=np.float32)),  # outlier
            _make_frame(0.01, 0.28, np.array([0.70, 0.45, 0.37], dtype=np.float32)),
            _make_frame(0.01, 0.42, np.array([0.69, 0.44, 0.31], dtype=np.float32)),
        ]
        cal = extract_strip_calibration(frames, film_type="color_negative", border_margin_frac=0.0)

        unlock_lums = []
        lock_lums = []
        for fr in frames:
            u = develop_film_frame(fr, RenderParams(film_type="color_negative", ir_dust_removal=False), output_16bit=False)
            l = develop_film_frame(
                fr,
                RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal),
                output_16bit=False,
            )
            unlock_lums.append(float(np.median(u[24:-24, 30:-30].reshape(-1, 3), axis=0).mean()))
            lock_lums.append(float(np.median(l[24:-24, 30:-30].reshape(-1, 3), axis=0).mean()))

        avg_unlock = float(np.mean(unlock_lums))
        avg_lock = float(np.mean(lock_lums))
        # Mixed per-frame bases: Max-Base keeps the cleanest film base without dark collapse,
        # while Candidate C exposure assist protects both the thin frame and the 2x outlier.
        self.assertGreater(avg_lock, avg_unlock - 18.0)
        self.assertLess(avg_lock, avg_unlock + 40.0)
        self.assertGreater(lock_lums[2], 85.0)
        self.assertLess(lock_lums[1], 215.0)

        # Same film base across the strip: locked and unlocked averages stay tightly aligned.
        same_base_frames = [
            _make_frame(0.02, 0.36),
            _make_frame(0.01, 0.72),
            _make_frame(0.01, 0.28),
            _make_frame(0.01, 0.42),
        ]
        cal_same = extract_strip_calibration(same_base_frames, film_type="color_negative", border_margin_frac=0.0)
        unlock_same = []
        lock_same = []
        for fr in same_base_frames:
            u = develop_film_frame(fr, RenderParams(film_type="color_negative", ir_dust_removal=False), output_16bit=False)
            l = develop_film_frame(
                fr,
                RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal_same),
                output_16bit=False,
            )
            unlock_same.append(float(np.median(u[24:-24, 30:-30].reshape(-1, 3), axis=0).mean()))
            lock_same.append(float(np.median(l[24:-24, 30:-30].reshape(-1, 3), axis=0).mean()))
        normal_lock_same = float(np.mean([lock_same[0], lock_same[2], lock_same[3]]))
        normal_unlock_same = float(np.mean([unlock_same[0], unlock_same[2], unlock_same[3]]))
        self.assertLess(abs(normal_lock_same - normal_unlock_same), 18.0)
        self.assertLess(lock_same[1], 210.0)
        self.assertLess(abs(float(np.mean(lock_same)) - float(np.mean(unlock_same))), 35.0)

    def test_libusb_aligned_buffered_read_prevents_overflow_and_flushes_status146_trailing_ack(self) -> None:
        from epson_studio.transport import EpsonLibUsbTransport

        w_px, h_px = 4, 2
        expected_rgb = np.arange(h_px * w_px * 3, dtype="<u2").reshape((h_px, w_px, 3))
        row_bytes = w_px * 3 * 2  # 24 bytes/row -> total 48B + 1B err = 49B (not multiple of 512)
        hdr_146_plus_ack = bytes.fromhex("029200000000000000000000000006")  # 15B real macOS GT-X900 reply
        hdr_ok = struct.pack("<BBIII", STX, 0x12, row_bytes * h_px, 1, 0)
        block_ok = expected_rgb.tobytes() + b"\x00"
        fsf_warm = bytes.fromhex("0300c000000000000080000000000000")
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _OverflowErr(OSError):
            errno = 84

        class _StrictEpIn:
            wMaxPacketSize = 512
            bEndpointAddress = 0x81

            def __init__(self) -> None:
                self.packets: list[bytes] = []
                self.read_sizes: list[int] = []

            def read(self, size: int, timeout: int = 1000) -> bytes:
                self.read_sizes.append(int(size))
                if size % 512 != 0:
                    raise _OverflowErr("[Errno 84] Overflow (unaligned request)")
                if not self.packets:
                    return b""
                pkt = self.packets.pop(0)
                if size < len(pkt):
                    raise _OverflowErr("[Errno 84] Overflow (buffer smaller than packet)")
                return pkt

        class _MockEpOut:
            bEndpointAddress = 0x02

            def __init__(self, ep_in: _StrictEpIn) -> None:
                self.ep_in = ep_in
                self.fsg_calls = 0
                self.fsf_calls = 0

            def write(self, data: bytes, timeout: int = 1000) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self.ep_in.packets.append(bytes([ACK]))
                elif payload == CMD_FS_SCAN:
                    self.fsg_calls += 1
                    if self.fsg_calls == 1:
                        self.ep_in.packets.append(hdr_146_plus_ack)
                    else:
                        self.ep_in.packets.append(hdr_ok)
                        self.ep_in.packets.append(block_ok)
                elif payload == CMD_FS_STATUS:
                    self.fsf_calls += 1
                    self.ep_in.packets.append(fsf_warm if self.fsf_calls == 1 else fsf_ready)
                return len(payload)

        class _MockDev:
            def clear_halt(self, addr: int) -> None:
                return

            def reset(self) -> None:
                return

        tr = EpsonLibUsbTransport(device_path="libusb:0:9")
        tr._dev = _MockDev()
        tr._ep_in = _StrictEpIn()
        tr._ep_out = _MockEpOut(tr._ep_in)
        tr._max_packet_size = 512
        tr.summary = EpsonDeviceSummary(
            device_path="libusb:0:9",
            model_name="GT-X900",
            product_code="V700",
            max_packet_size=512,
        )

        sc = EpsonScanner(tr)
        delays: list[float] = []
        sc._settle_delay = lambda secs, cancel_event=None: delays.append(float(secs))  # type: ignore[method-assign]
        orig_wait = sc.wait_until_warm
        wait_init_flags: list[bool] = []

        def _spy_wait(**kw):
            wait_init_flags.append(bool(kw.get("initial_delay", False)))
            return orig_wait(poll_interval_s=0.001, **kw)

        sc.wait_until_warm = _spy_wait  # type: ignore[method-assign]

        raw = sc._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=150,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="mock-libusb-150",
        )
        np.testing.assert_array_equal(unpack_epson_16bit_rgb(raw, w_px, h_px), expected_rgb)
        self.assertTrue(tr._ep_in.read_sizes)
        self.assertTrue(all(sz % 512 == 0 for sz in tr._ep_in.read_sizes))
        self.assertEqual(tr._ep_out.fsg_calls, 2)
        self.assertEqual(tr._ep_out.fsf_calls, 2)
        self.assertEqual(wait_init_flags, [True])

    def test_libusb_timeout_overflow_recovery_clear_halt_and_device_reset(self) -> None:
        from epson_studio.transport import EpsonLibUsbTransport

        real_v700_fs_i = bytes.fromhex(
            "42380000c01200001900000000320000609f0000609f000060db000000000000"
            "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
            "303610100096000080bb000000000000"
        )
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _TimeoutErr(OSError):
            errno = 60

        class _OverflowErr(OSError):
            errno = 84

        class _PipeErr(OSError):
            errno = 32

        # 1. Errno 60 keeps handle open, is_timeout=True, is_disconnected=False -> _drain_short_reply breaks & FS F succeeds
        class _TimeoutEpIn:
            wMaxPacketSize = 512
            bEndpointAddress = 0x81

            def __init__(self) -> None:
                self.packets: list[bytes] = []

            def read(self, size: int, timeout: int = 1000) -> bytes:
                if not self.packets:
                    raise _TimeoutErr("[Errno 60] Operation timed out")
                return self.packets.pop(0)

        class _SimpleEpOut:
            bEndpointAddress = 0x02

            def __init__(self, ep_in: _TimeoutEpIn) -> None:
                self.ep_in = ep_in

            def write(self, data: bytes, timeout: int = 1000) -> int:
                if bytes(data) == CMD_FS_STATUS:
                    self.ep_in.packets.append(fsf_ready)
                return len(data)

        class _SpyDev:
            def __init__(self) -> None:
                self.clear_halt_addrs: list[int] = []
                self.reset_calls = 0

            def clear_halt(self, addr: int) -> None:
                self.clear_halt_addrs.append(int(addr))

            def reset(self) -> None:
                self.reset_calls += 1

        tr1 = EpsonLibUsbTransport(device_path="libusb:0:9")
        tr1._dev = _SpyDev()
        tr1._ep_in = _TimeoutEpIn()
        tr1._ep_out = _SimpleEpOut(tr1._ep_in)
        tr1.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")
        with self.assertRaises(EpsonTransportError) as ctx_tmo:
            tr1.read(14, exact=False)
        self.assertTrue(ctx_tmo.exception.is_timeout)
        self.assertFalse(ctx_tmo.exception.is_disconnected)
        self.assertEqual(ctx_tmo.exception.errno, 60)
        self.assertTrue(tr1.is_open)

        sc1 = EpsonScanner(tr1)
        sc1._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        self.assertTrue(sc1.recover_stuck_session())
        self.assertTrue(tr1.is_open)

        # 2. Errno 84 Overflow & Errno 32 Pipe classify as is_aborted=True; overflow must NOT auto-call clear_halt
        with self.assertRaises(EpsonTransportError) as ctx_ovf:
            tr1._raise_libusb_error("읽기", _OverflowErr("[Errno 84] Overflow"))
        self.assertTrue(ctx_ovf.exception.is_aborted)
        self.assertEqual(ctx_ovf.exception.errno, 84)
        self.assertEqual(tr1._dev.clear_halt_addrs, [])

        with self.assertRaises(EpsonTransportError) as ctx_pipe:
            tr1._raise_libusb_error("읽기", _PipeErr("[Errno 32] Pipe error"))
        self.assertTrue(ctx_pipe.exception.is_aborted)
        self.assertEqual(ctx_pipe.exception.errno, 32)
        self.assertEqual(tr1._dev.clear_halt_addrs, [])

        # Explicit reset_pipe() (Stage 3) clears halt on both Bulk IN and Bulk OUT
        self.assertTrue(tr1.reset_pipe())
        self.assertIn(0x81, tr1._dev.clear_halt_addrs)
        self.assertIn(0x02, tr1._dev.clear_halt_addrs)

        # 3. Full recovery: clear_halt + soft reopen fail -> Stage 3b dev.reset() recovers FS I cleanly
        class _ResetNeededLibUsb(EpsonLibUsbTransport):
            def __init__(self) -> None:
                super().__init__(device_path="libusb:0:9")
                self.did_reset = False
                self.clear_halt_calls = 0
                self.reset_device_calls = 0
                self._rx = bytearray()
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")
                self._opened = True

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                self._opened = True
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._opened = False
                self._rx.clear()

            def reset_pipe(self) -> bool:
                self.clear_halt_calls += 1
                return True

            def reset_device(self) -> bool:
                self.reset_device_calls += 1
                self.did_reset = True
                self.close()
                return True

            def write(self, data: bytes) -> int:
                if not self.did_reset:
                    raise EpsonTransportError("Epson libusb 쓰기 실패: [Errno 60] Operation timed out", errno=60, timeout=True)
                if bytes(data) == CMD_FS_IDENTITY:
                    self._rx.extend(real_v700_fs_i)
                elif bytes(data) == CMD_FS_STATUS:
                    self._rx.extend(fsf_ready)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self.did_reset:
                    raise EpsonTransportError("Epson libusb 읽기 실패: [Errno 60] Operation timed out", errno=60, timeout=True)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr2 = _ResetNeededLibUsb()
        sc2 = EpsonScanner(tr2)
        sc2.REOPEN_RECOVERY_DELAY_S = 0.001
        sc2._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        ident = sc2.query_identity()
        self.assertEqual(ident.model_name, "GT-X900")
        self.assertGreaterEqual(tr2.clear_halt_calls, 1)
        self.assertEqual(tr2.reset_device_calls, 1)

    def test_libusb_open_skips_set_configuration_when_active_filters_bulk_and_wraps_busy(self) -> None:
        import sys
        import types
        from unittest.mock import patch
        from epson_studio.transport import EpsonLibUsbTransport

        class _FakeEp:
            def __init__(self, addr: int, attrs: int, max_pkt: int = 512) -> None:
                self.bEndpointAddress = addr
                self.bmAttributes = attrs
                self.wMaxPacketSize = max_pkt

        class _FakeIntf:
            bInterfaceNumber = 0

            def __init__(self, eps: list[_FakeEp]) -> None:
                self._eps = eps

            def __iter__(self):
                return iter(self._eps)

        class _FakeCfg:
            def __init__(self, intf: _FakeIntf) -> None:
                self._intf = intf

            def __getitem__(self, key):
                return self._intf

        class _FakeDev:
            idProduct = 0x012C
            bcdDevice = 0x0106
            bus = 0
            address = 9

            def __init__(self, active_cfg, intf: _FakeIntf) -> None:
                self._active_cfg = active_cfg
                self._intf = intf
                self.set_configuration_calls = 0

            def get_active_configuration(self):
                if self._active_cfg is None:
                    raise RuntimeError("Configuration not set")
                return self._active_cfg

            def set_configuration(self) -> None:
                self.set_configuration_calls += 1
                self._active_cfg = _FakeCfg(self._intf)

        def _make_usb_mods(dev: _FakeDev, claim_exc: Optional[Exception] = None):
            usb_mod = types.ModuleType("usb")
            usb_core = types.ModuleType("usb.core")
            usb_util = types.ModuleType("usb.util")
            usb_core.find = lambda find_all=True, idVendor=None, backend=None: [dev]
            usb_util.ENDPOINT_IN = 0x80
            usb_util.ENDPOINT_OUT = 0x00
            usb_util.ENDPOINT_TYPE_BULK = 2
            usb_util.endpoint_direction = lambda addr: addr & 0x80
            usb_util.endpoint_type = lambda attrs: attrs & 0x03

            def _find_descriptor(intf, custom_match=None):
                for ep in intf:
                    if custom_match is None or custom_match(ep):
                        return ep
                return None

            def _claim_interface(_dev, _intf_num) -> None:
                if claim_exc is not None:
                    raise claim_exc

            usb_util.find_descriptor = _find_descriptor
            usb_util.claim_interface = _claim_interface
            usb_util.release_interface = lambda _dev, _intf_num: None
            usb_util.dispose_resources = lambda _dev: None
            usb_mod.core = usb_core
            usb_mod.util = usb_util
            return {"usb": usb_mod, "usb.core": usb_core, "usb.util": usb_util}

        # Interrupt IN (0x83, attr=3) placed BEFORE Bulk IN (0x81, attr=2)
        eps = [_FakeEp(0x83, 0x03, 8), _FakeEp(0x81, 0x02, 512), _FakeEp(0x02, 0x02, 512)]
        intf = _FakeIntf(eps)

        # 1. Active configuration exists -> set_configuration() NOT called, Bulk IN (0x81) chosen
        dev_active = _FakeDev(_FakeCfg(intf), intf)
        with patch.dict(sys.modules, _make_usb_mods(dev_active)):
            tr = EpsonLibUsbTransport(device_path="libusb:0:9")
            tr.open()
            self.assertEqual(dev_active.set_configuration_calls, 0)
            self.assertEqual(tr._ep_in.bEndpointAddress, 0x81)
            self.assertEqual(tr._ep_out.bEndpointAddress, 0x02)
            tr.close()

        # 2. No active configuration -> set_configuration() IS called once
        dev_unconf = _FakeDev(None, intf)
        with patch.dict(sys.modules, _make_usb_mods(dev_unconf)):
            tr = EpsonLibUsbTransport(device_path="libusb:0:9")
            tr.open()
            self.assertEqual(dev_unconf.set_configuration_calls, 1)
            self.assertEqual(tr._ep_in.bEndpointAddress, 0x81)
            tr.close()

        # 3. claim_interface EBUSY -> wrapped EpsonTransportError with errno=16 and macOS app guidance
        class _BusyErr(OSError):
            errno = 16

        dev_busy = _FakeDev(_FakeCfg(intf), intf)
        with patch.dict(sys.modules, _make_usb_mods(dev_busy, claim_exc=_BusyErr(16, "Resource busy"))):
            tr = EpsonLibUsbTransport(device_path="libusb:0:9")
            with self.assertRaises(EpsonTransportError) as ctx:
                tr.open()
            self.assertTrue(ctx.exception.is_disconnected)
            self.assertEqual(ctx.exception.errno, 16)
            self.assertIn("Image Capture", str(ctx.exception))

    def test_nondestructive_fsf_strips_stray_leading_ack_without_false_warmup(self) -> None:
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _AckQueueTransport(EpsonTransport):
            def __init__(self, replies: list[bytes]) -> None:
                super().__init__()
                self._replies = list(replies)
                self._opened = True
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                self._opened = True
                return self.summary

            def close(self) -> None:
                self._opened = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def write(self, data: bytes) -> int:
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self._replies:
                    return b""
                return self._replies.pop(0)

        # Case (a): standalone stray 0x06 followed by 16-byte ready FS F
        sc_a = EpsonScanner(_AckQueueTransport([bytes([ACK]), fsf_ready]))
        st_a, reason_a, _ = sc_a._query_status_nondestructive()
        self.assertIsNotNone(st_a)
        assert st_a is not None
        self.assertEqual(reason_a, "")
        self.assertFalse(st_a.warming_up)
        self.assertEqual(st_a.raw, fsf_ready)

        # Case (b): 17-byte combined b"\x06" + 16-byte ready FS F
        sc_b = EpsonScanner(_AckQueueTransport([bytes([ACK]) + fsf_ready]))
        st_b, reason_b, _ = sc_b._query_status_nondestructive()
        self.assertIsNotNone(st_b)
        assert st_b is not None
        self.assertEqual(reason_b, "")
        self.assertFalse(st_b.warming_up)
        self.assertEqual(st_b.raw, fsf_ready)

    def test_collect_diagnostics_timeout_and_device_reset_reenumeration_polling(self) -> None:
        import sys
        from unittest.mock import patch
        from epson_studio import __version__

        real_v700_fs_i = bytes.fromhex(
            "42380000c01200001900000000320000609f0000609f000060db000000000000"
            "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
            "303610100096000080bb000000000000"
        )
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _DiagSpyTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._opened = True
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.timeout_calls: list[tuple[int, int, int]] = []
                self._rx = bytearray()
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                self._opened = True
                return self.summary

            def close(self) -> None:
                self._opened = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)
                self.timeout_calls.append((int(read_s), int(write_s), int(event_s)))

            def write(self, data: bytes) -> int:
                if bytes(data) == CMD_FS_IDENTITY:
                    self._rx.extend(real_v700_fs_i)
                elif bytes(data) == CMD_FS_STATUS:
                    self._rx.extend(fsf_ready)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _DiagSpyTransport()
        sc = EpsonScanner(tr)
        logged: list[tuple[str, dict]] = []
        with patch("epson_studio.scanner.append_scan_debug_log", side_effect=lambda fn, data: logged.append((fn, dict(data)))):
            diag = sc.collect_diagnostics()
        self.assertEqual(diag.model_name, "GT-X900")
        self.assertEqual(tr.timeout_calls[0], (15, 10, 5))
        diag_logs = [d for fn, d in logged if fn == "epson_collect_diagnostics"]
        self.assertEqual(len(diag_logs), 1)
        self.assertEqual(diag_logs[0]["app_version"], __version__)
        self.assertEqual(diag_logs[0]["platform"], sys.platform)
        self.assertEqual(diag_logs[0]["transport"], "_DiagSpyTransport")

        # Stage 3b reset_device() retries open() across 2 transient disconnects then succeeds on 3rd attempt
        class _SlowEnumTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._opened = True
                self.did_reset = False
                self.open_attempts_after_reset = 0
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                if self.did_reset:
                    self.open_attempts_after_reset += 1
                    if self.open_attempts_after_reset < 3:
                        raise EpsonTransportError("device still re-enumerating", disconnected=True)
                self._opened = True
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._opened = False
                self._rx.clear()

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def reset_device(self) -> bool:
                self.did_reset = True
                self.close()
                return True

            def write(self, data: bytes) -> int:
                if not self.did_reset:
                    raise EpsonTransportError("timeout", errno=60, timeout=True)
                if bytes(data) == CMD_FS_STATUS:
                    self._rx.extend(fsf_ready)
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self.did_reset:
                    raise EpsonTransportError("timeout", errno=60, timeout=True)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr_enum = _SlowEnumTransport()
        sc_enum = EpsonScanner(tr_enum)
        sc_enum._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        self.assertTrue(sc_enum.recover_stuck_session())
        self.assertEqual(tr_enum.open_attempts_after_reset, 3)
        self.assertTrue(tr_enum.is_open)

    def test_fsg_timeout_preserves_handle_for_nondestructive_recovery_and_closes_on_final_failure(self) -> None:
        w_px, h_px = 4, 2
        row_bytes = w_px * 3 * 2
        hdr_ok = struct.pack("<BBIII", STX, 0x12, row_bytes * h_px, 1, 0)
        block_ok = (b"\x01\x00" * (w_px * h_px * 3)) + b"\x00"
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _TimeoutKeepOpenTransport(EpsonTransport):
            def __init__(self, always_fail: bool = False) -> None:
                super().__init__()
                self._opened = True
                self.always_fail = always_fail
                self.fsg_calls = 0
                self.close_calls = 0
                self.reopen_calls = 0
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.summary = EpsonDeviceSummary(device_path="libusb:0:9", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                self._opened = True
                return self.summary

            def close(self) -> None:
                self._opened = False
                self.close_calls += 1
                self._rx.clear()

            def reopen(self, delay_s: float = 1.5, cancel_event=None) -> EpsonDeviceSummary:
                self.reopen_calls += 1
                self.close()
                return self.open()

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self.fsg_calls += 1
                    if self.always_fail or self.fsg_calls == 1:
                        raise EpsonTransportError("Epson libusb 읽기 실패: [Errno 60] Operation timed out", errno=60, timeout=True)
                    self._rx.extend(hdr_ok + block_ok)
                elif payload == CMD_FS_STATUS:
                    if not self.always_fail:
                        self._rx.extend(fsf_ready)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                if not self._rx:
                    raise EpsonTransportError("Epson libusb 읽기 실패: [Errno 60] Operation timed out", errno=60, timeout=True)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # Case 1: timeout on attempt 0 keeps handle open for Stage 0/1 recovery -> no reopen, succeeds on retry
        tr_ok = _TimeoutKeepOpenTransport(always_fail=False)
        sc_ok = EpsonScanner(tr_ok)
        sc_ok._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        raw = sc_ok._run_esci2_pass(
            x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=150,
            color_mode="rgb", film_type="color_negative",
            cancel_event=None, progress_cb=None, label="timeout-keep-open",
        )
        self.assertEqual(len(raw), row_bytes * h_px)
        self.assertEqual(tr_ok.close_calls, 0)
        self.assertEqual(tr_ok.reopen_calls, 0)
        self.assertEqual(tr_ok.fsg_calls, 2)

        # Case 2: persistent timeout closes stale handle on final failure
        tr_fail = _TimeoutKeepOpenTransport(always_fail=True)
        sc_fail = EpsonScanner(tr_fail)
        sc_fail._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        with self.assertRaises(EpsonTransportError):
            sc_fail._run_esci2_pass(
                x_px=0, y_px=0, w_px=w_px, h_px=h_px, dpi=150,
                color_mode="rgb", film_type="color_negative",
                cancel_event=None, progress_cb=None, label="timeout-final-close",
            )
        self.assertFalse(tr_fail.is_open)

    def test_fs_scan_params_caps_block_buffer_at_256kib(self) -> None:
        from epson_studio.esci2 import MAX_FS_BLOCK_BUFFER_BYTES

        self.assertEqual(MAX_FS_BLOCK_BUFFER_BYTES, 256 * 1024)

        blk_3200 = build_fs_scan_params(0, 0, 7054, 7055, 3200, color_mode="rgb", option_unit="tpu", block_lines=32)
        self.assertEqual(int(blk_3200[28]), 6)
        self.assertLessEqual(int(blk_3200[28]) * 7054 * 6, 256 * 1024)

        blk_2400 = build_fs_scan_params(0, 0, 5600, 5600, 2400, color_mode="rgb", option_unit="tpu", block_lines=32)
        self.assertEqual(int(blk_2400[28]), 7)
        self.assertLessEqual(int(blk_2400[28]) * 5600 * 6, 256 * 1024)

        blk_ov = build_fs_scan_params(0, 0, 880, 1453, 150, color_mode="rgb", option_unit="tpu", block_lines=32)
        self.assertEqual(int(blk_ov[28]), 32)

    def test_fsg_read_error_logs_subblock_progress_and_unrecovered_guidance(self) -> None:
        from unittest.mock import patch

        block_size = 250000
        hdr_ok = struct.pack("<BBIII", STX, 0x12, block_size, 1, 0)

        class _MidBlockTimeoutTransport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._opened = True
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self._step = 0
                self._recovering = False
                self._rx = bytearray()
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                self._opened = True
                return self.summary

            def close(self) -> None:
                self._opened = False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def reset_pipe(self) -> bool:
                return True

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if self._recovering:
                    self.close()
                    raise EpsonTransportError("Epson USB 쓰기 실패 (WinError=995)", winerror=995)
                if payload == CMD_FS_SET_PARAMS or len(payload) == 64:
                    self._rx.append(ACK)
                elif payload == CMD_FS_SCAN:
                    self._rx.extend(hdr_ok)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                if self._recovering:
                    self.close()
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121)
                if self._rx:
                    out = bytes(self._rx[:size])
                    del self._rx[:size]
                    return out
                if self._step == 0:
                    self._step = 1
                    return b"\x01" * min(size, 65536)
                self._recovering = True
                self.close()
                raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121)

        tr = _MidBlockTimeoutTransport()
        sc = EpsonScanner(tr)
        sc._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        logged: list[tuple[str, dict]] = []
        with patch("epson_studio.scanner.append_scan_debug_log", side_effect=lambda fn, data: logged.append((fn, dict(data)))):
            with self.assertRaises(EpsonTransportError) as ctx:
                sc._run_esci2_pass(
                    x_px=0, y_px=0, w_px=200, h_px=200, dpi=2400,
                    color_mode="rgb", film_type="color_negative",
                    cancel_event=None, progress_cb=None, label="midblock-timeout",
                )

        self.assertEqual(ctx.exception.winerror, 121)
        self.assertIn("전원을 껐다 켠", str(ctx.exception))
        self.assertIn("USB 선택적 절전 모드", str(ctx.exception))

        read_errs = [d for fn, d in logged if fn == "epson_fsg_read_error"]
        self.assertEqual(len(read_errs), 1)
        self.assertEqual(read_errs[0]["block_size"], block_size)
        self.assertEqual(read_errs[0]["block_bytes_read"], 65536)
        self.assertEqual(read_errs[0]["block_remaining"], (block_size + 1) - 65536)
        self.assertGreaterEqual(read_errs[0]["block_elapsed_s"], 0.0)

        rec_logs = [d for fn, d in logged if fn == "epson_can_session_recovery"]
        self.assertEqual(len(rec_logs), 1)
        self.assertTrue(rec_logs[0]["stage_errors"])

    def test_recover_stage3_sends_can_immediately_after_reset_pipe_without_closing_on_empty_drain(self) -> None:
        fsf_ready = bytes.fromhex("0100c000000000000080000000000000")

        class _StrictStage3Transport(EpsonTransport):
            def __init__(self) -> None:
                super().__init__()
                self._opened = True
                self.after_reset_pipe = False
                self.read_before_can_after_reset = False
                self.can_sent_after_reset = False
                self.reopen_between_reset_and_can = False
                self._rx = bytearray()
                self._read_timeout_s = 120
                self._write_timeout_s = 15
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._opened

            def open(self) -> EpsonDeviceSummary:
                if self.after_reset_pipe and not self.can_sent_after_reset:
                    self.reopen_between_reset_and_can = True
                self._opened = True
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")
                return self.summary

            def close(self) -> None:
                self._opened = False
                self._rx.clear()

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                self._read_timeout_s = int(read_s)
                self._write_timeout_s = int(write_s)

            def reset_pipe(self) -> bool:
                self.after_reset_pipe = True
                return True

            def write(self, data: bytes) -> int:
                payload = bytes(data)
                if not self.after_reset_pipe:
                    self.close()
                    raise EpsonTransportError("Epson USB 쓰기 실패 (WinError=995)", winerror=995)
                if payload == bytes([CAN]):
                    self.can_sent_after_reset = True
                    self._rx.append(ACK)
                elif payload == CMD_FS_STATUS and self.can_sent_after_reset:
                    self._rx.extend(fsf_ready)
                return len(payload)

            def read(self, size: int, exact: bool = False) -> bytes:
                if self.after_reset_pipe and not self.can_sent_after_reset:
                    self.read_before_can_after_reset = True
                    self.close()
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121)
                if not self._rx:
                    self.close()
                    raise EpsonTransportError("Epson USB 읽기 실패 (WinError=121)", winerror=121)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        tr = _StrictStage3Transport()
        sc = EpsonScanner(tr)
        sc._settle_delay = lambda secs, cancel_event=None: None  # type: ignore[method-assign]
        self.assertTrue(sc.recover_stuck_session())
        self.assertFalse(tr.read_before_can_after_reset)
        self.assertFalse(tr.reopen_between_reset_and_can)
        self.assertTrue(tr.can_sent_after_reset)
        self.assertTrue(tr.is_open)

    def test_keep_windows_system_awake_sets_and_restores_execution_state(self) -> None:
        import sys
        import types
        from unittest.mock import patch
        from epson_studio.gui.workers import _keep_windows_system_awake

        calls: list[int] = []
        fake_k32 = types.SimpleNamespace(SetThreadExecutionState=lambda flag: calls.append(int(flag)) or 1)
        fake_windll = types.SimpleNamespace(kernel32=fake_k32)

        with patch.object(sys, "platform", "win32"), patch("epson_studio.gui.workers.ctypes.windll", fake_windll, create=True):
            with _keep_windows_system_awake():
                pass
            with self.assertRaises(RuntimeError):
                with _keep_windows_system_awake():
                    raise RuntimeError("boom")

        self.assertEqual(calls, [0x80000001, 0x80000000, 0x80000001, 0x80000000])


class TestPresetsAndFrameAutoFit(unittest.TestCase):
    def setUp(self) -> None:
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    @staticmethod
    def _make_overview_150dpi(bed_w_mm: float = 149.0, bed_h_mm: float = 246.0) -> tuple[np.ndarray, float, float]:
        dpi = 150.0
        w_px = int(round(bed_w_mm * dpi / 25.4))
        h_px = int(round(bed_h_mm * dpi / 25.4))
        img = np.zeros((h_px, w_px, 3), dtype=np.uint16)
        return img, bed_w_mm, bed_h_mm

    def test_120_holder_presets_added_and_existing_presets_unchanged(self) -> None:
        from epson_studio.gui.scan_controls_panel import FlatbedActionBarWidget

        # Existing 5 presets must remain unchanged.
        p35 = build_epson_holder_preset("v700_35mm_12")
        self.assertEqual(len(p35), 12)
        self.assertEqual((p35[0].x_mm, p35[0].y_mm, p35[0].w_mm, p35[0].h_mm), (24.0, 10.0, 24.0, 36.0))
        self.assertEqual((p35[1].x_mm, p35[1].y_mm), (24.0, 48.5))
        self.assertEqual((p35[6].x_mm, p35[6].y_mm), (84.0, 10.0))

        p66 = build_epson_holder_preset("v700_120_6x6")
        self.assertEqual(len(p66), 3)
        self.assertEqual((p66[0].x_mm, p66[0].y_mm, p66[0].w_mm, p66[0].h_mm), (46.0, 42.0, 56.0, 56.0))
        self.assertEqual((p66[2].x_mm, p66[2].y_mm), (46.0, 166.0))

        p67 = build_epson_holder_preset("v700_120_6x7")
        self.assertEqual(len(p67), 3)
        self.assertEqual((p67[0].x_mm, p67[0].y_mm, p67[0].w_mm, p67[0].h_mm), (46.0, 12.0, 56.0, 70.0))
        self.assertEqual((p67[2].x_mm, p67[2].y_mm), (46.0, 168.0))

        p45 = build_epson_holder_preset("v700_4x5_2")
        self.assertEqual(len(p45), 2)
        self.assertEqual((p45[0].x_mm, p45[0].y_mm, p45[0].w_mm, p45[0].h_mm), (24.0, 5.0, 100.0, 118.0))
        self.assertEqual((p45[1].x_mm, p45[1].y_mm), (24.0, 125.0))

        psl = build_epson_holder_preset("v700_slide_12")
        self.assertEqual(len(psl), 12)
        self.assertEqual((psl[0].x_mm, psl[0].y_mm, psl[0].w_mm, psl[0].h_mm), (14.0, 20.0, 36.0, 24.0))

        # New 120 presets.
        p645 = build_epson_holder_preset("v700_120_6x45")
        p645_alias = build_epson_holder_preset("v700_120_645")
        self.assertEqual(p645, p645_alias)
        self.assertEqual(len(p645), 4)
        for i, b in enumerate(p645):
            self.assertEqual((b.x_mm, b.w_mm, b.h_mm), (46.0, 56.0, 41.5))
            self.assertGreaterEqual(b.y_mm, 0.0)
            self.assertLessEqual(b.y_mm + b.h_mm, 246.0)
            if i > 0:
                self.assertAlmostEqual(b.y_mm - (p645[i - 1].y_mm + p645[i - 1].h_mm), 3.5, places=2)

        p69 = build_epson_holder_preset("v700_120_6x9")
        self.assertEqual(len(p69), 2)
        for i, b in enumerate(p69):
            self.assertEqual((b.x_mm, b.w_mm, b.h_mm), (46.0, 56.0, 83.0))
            self.assertLessEqual(b.y_mm + b.h_mm, 246.0)
        self.assertAlmostEqual(p69[1].y_mm - (p69[0].y_mm + p69[0].h_mm), 4.0, places=2)

        p610 = build_epson_holder_preset("v700_120_6x10")
        self.assertEqual(len(p610), 2)
        for i, b in enumerate(p610):
            self.assertEqual((b.x_mm, b.w_mm, b.h_mm), (46.0, 56.0, 98.0))
            self.assertLessEqual(b.y_mm + b.h_mm, 246.0)
        self.assertAlmostEqual(p610[1].y_mm - (p610[0].y_mm + p610[0].h_mm), 4.0, places=2)

        preset_keys = [k for _, k in FlatbedActionBarWidget.PRESETS]
        self.assertEqual(len(preset_keys), 8)
        for k in ("v700_120_6x45", "v700_120_6x9", "v700_120_6x10"):
            self.assertIn(k, preset_keys)

    def test_autofit_c41_120_strip_snaps_holder_and_rebate_without_neighbor_jump(self) -> None:
        from epson_studio.frame_autofit import auto_fit_frames

        img, bw, bh = self._make_overview_150dpi()
        h_px, w_px = img.shape[:2]
        # Bare glass light leak outside plastic holder (X < 38 or X > 110).
        img[:, : int(round(38.0 / bw * w_px))] = (62000, 62000, 62000)
        img[:, int(round(110.0 / bw * w_px)) :] = (62000, 62000, 62000)
        # Black plastic holder spans X in [38, 110].
        true_boxes = build_epson_holder_preset("v700_120_6x45", bw, bh)
        # Orange unexposed C-41 strip spans Y in [28, 220], X in [46, 102].
        sx0 = int(round(46.0 / bw * w_px))
        sx1 = int(round(102.0 / bw * w_px))
        sy0 = int(round(28.0 / bh * h_px))
        sy1 = int(round(220.0 / bh * h_px))
        img[sy0:sy1, sx0:sx1] = (46000, 26000, 15000)

        rng = np.random.default_rng(42)
        for b in true_boxes:
            r0 = int(round(b.y_mm / bh * h_px))
            r1 = int(round((b.y_mm + b.h_mm) / bh * h_px))
            fh, fw = r1 - r0, sx1 - sx0
            yy = np.linspace(0.0, 1.0, fh, dtype=np.float32)[:, None]
            xx = np.linspace(0.0, 1.0, fw, dtype=np.float32)[None, :]
            tex = 0.08 * np.sin(2.0 * np.pi * xx * 5.0) * np.cos(2.0 * np.pi * yy * 4.0)
            noise = rng.normal(0.0, 0.02, size=(fh, fw)).astype(np.float32)
            tone_r = np.clip(0.32 + 0.14 * yy + tex + noise, 0.08, 0.56)
            tone_g = np.clip(0.18 + 0.09 * (1.0 - yy) + tex + noise, 0.06, 0.36)
            tone_b = np.clip(0.11 + 0.06 * xx + tex + noise, 0.04, 0.24)
            img[r0:r1, sx0:sx1, 0] = np.clip(np.rint(tone_r * 65535.0), 0, 65535).astype(np.uint16)
            img[r0:r1, sx0:sx1, 1] = np.clip(np.rint(tone_g * 65535.0), 0, 65535).astype(np.uint16)
            img[r0:r1, sx0:sx1, 2] = np.clip(np.rint(tone_b * 65535.0), 0, 65535).astype(np.uint16)

        shifted = [
            FrameBox(b.index, b.x_mm + 3.5, b.y_mm - 2.5, b.w_mm + 4.0, b.h_mm + 4.0, True, 0.0)
            for b in true_boxes
        ]
        inset = 0.4
        fitted, results = auto_fit_frames(img, shifted, bw, bh, film_type="color_negative", inset_mm=inset, option_unit="tpu")
        for tb, fb, res in zip(true_boxes, fitted, results):
            self.assertTrue(res.changed, f"F{tb.index} should change, got {res.reason}")
            self.assertAlmostEqual(fb.x_mm, tb.x_mm + inset, delta=0.8)
            self.assertAlmostEqual(fb.y_mm, tb.y_mm + inset, delta=0.8)
            self.assertAlmostEqual(fb.w_mm, tb.w_mm - 2.0 * inset, delta=1.1)
            self.assertAlmostEqual(fb.h_mm, tb.h_mm - 2.0 * inset, delta=1.1)

    def test_autofit_positive_slide_and_rotated_frame_with_bounds_validation(self) -> None:
        from epson_studio.frame_autofit import auto_fit_frame_box
        from epson_studio.frame_geometry import frame_corners_mm, validate_rotated_frame_scan_window

        img, bw, bh = self._make_overview_150dpi()
        h_px, w_px = img.shape[:2]
        # 1. Positive slide on dark mount.
        tx, ty, tw, th = 30.0, 40.0, 36.0, 24.0
        c0, c1 = int(round(tx / bw * w_px)), int(round((tx + tw) / bw * w_px))
        r0, r1 = int(round(ty / bh * h_px)), int(round((ty + th) / bh * h_px))
        yy = np.linspace(0.25, 0.72, r1 - r0, dtype=np.float32)[:, None]
        xx = np.linspace(0.20, 0.68, c1 - c0, dtype=np.float32)[None, :]
        img[r0:r1, c0:c1, 0] = (np.clip(yy, 0.2, 0.8) * 65535.0).astype(np.uint16)
        img[r0:r1, c0:c1, 1] = (np.clip(0.5 * (xx + yy), 0.2, 0.8) * 65535.0).astype(np.uint16)
        img[r0:r1, c0:c1, 2] = (np.clip(xx, 0.2, 0.8) * 65535.0).astype(np.uint16)

        init_slide = FrameBox(1, tx - 2.0, ty - 1.5, tw + 4.0, th + 3.0, True, 0.0)
        res_slide = auto_fit_frame_box(img, init_slide, bw, bh, film_type="positive", inset_mm=0.4, option_unit="tpu")
        self.assertTrue(res_slide.changed)
        self.assertAlmostEqual(res_slide.box.x_mm, tx + 0.4, delta=0.8)
        self.assertAlmostEqual(res_slide.box.y_mm, ty + 0.4, delta=0.8)
        self.assertAlmostEqual(res_slide.box.w_mm, tw - 0.8, delta=1.1)
        self.assertAlmostEqual(res_slide.box.h_mm, th - 0.8, delta=1.1)

        # 2. Tilted frame (rotation_deg = 8.0°) on tilted synthetic strip.
        img2, bw, bh = self._make_overview_150dpi()
        rot_deg = 8.0
        rcx, rcy, rw, rh = 75.0, 130.0, 56.0, 41.5
        true_rot_box = FrameBox(2, rcx - rw * 0.5, rcy - rh * 0.5, rw, rh, True, rot_deg)
        pts_mm = frame_corners_mm(true_rot_box)
        pts_px = np.array([[px / bw * w_px, py / bh * h_px] for px, py in pts_mm], dtype=np.int32)
        cv2.fillConvexPoly(img2, pts_px, (32000, 30000, 28000))

        init_rot = FrameBox(2, rcx - (rw + 5.0) * 0.5 + 1.5, rcy - (rh + 4.0) * 0.5 - 1.2, rw + 5.0, rh + 4.0, True, rot_deg)
        res_rot = auto_fit_frame_box(img2, init_rot, bw, bh, film_type="positive", inset_mm=0.4, option_unit="tpu")
        self.assertTrue(res_rot.changed)
        self.assertAlmostEqual(res_rot.box.rotation_deg, rot_deg, places=4)
        self.assertAlmostEqual(res_rot.box.w_mm, rw - 0.8, delta=1.2)
        self.assertAlmostEqual(res_rot.box.h_mm, rh - 0.8, delta=1.2)
        # Must remain valid for hardware scan window validation.
        win = validate_rotated_frame_scan_window(res_rot.box, bw, bh, 2400, option_unit="tpu")
        self.assertGreater(win[2], 0.0)
        self.assertGreater(win[3], 0.0)

    def test_autofit_defensive_clamping_guards(self) -> None:
        from epson_studio.frame_autofit import auto_fit_frame_box

        img, bw, bh = self._make_overview_150dpi()
        h_px, w_px = img.shape[:2]
        orig = FrameBox(1, 46.0, 60.0, 56.0, 41.5, True, 0.0)

        # 1. Uniform blank overview -> unchanged.
        blank = np.full((h_px, w_px, 3), 24000, dtype=np.uint16)
        res_blank = auto_fit_frame_box(blank, orig, bw, bh, film_type="positive", inset_mm=0.4)
        self.assertFalse(res_blank.changed)
        self.assertEqual(res_blank.box, orig)

        # 2. Tiny bright patch (~40% of original frame size) -> rejected by 50% min-scale guard.
        tiny = img.copy()
        cx_px, cy_px = int(round(74.0 / bw * w_px)), int(round(80.75 / bh * h_px))
        hw_px = int(round((orig.w_mm * 0.20) / bw * w_px))
        hh_px = int(round((orig.h_mm * 0.20) / bh * h_px))
        tiny[cy_px - hh_px : cy_px + hh_px, cx_px - hw_px : cx_px + hw_px] = (36000, 34000, 32000)
        res_tiny = auto_fit_frame_box(tiny, orig, bw, bh, film_type="positive", inset_mm=0.4)
        self.assertFalse(res_tiny.changed)
        self.assertEqual(res_tiny.reason, "clamped_rejected")
        self.assertEqual(res_tiny.box, orig)

        # 3. Huge film sheet (~138% of original frame size, visible inside search pad) -> rejected by 130% max-scale guard.
        huge = img.copy()
        hw_huge = orig.w_mm * 0.69
        hh_huge = orig.h_mm * 0.69
        cx_mm, cy_mm = orig.x_mm + orig.w_mm * 0.5, orig.y_mm + orig.h_mm * 0.5
        r0, r1 = int(round((cy_mm - hh_huge) / bh * h_px)), int(round((cy_mm + hh_huge) / bh * h_px))
        c0, c1 = int(round((cx_mm - hw_huge) / bw * w_px)), int(round((cx_mm + hw_huge) / bw * w_px))
        huge[r0:r1, c0:c1] = (36000, 34000, 32000)
        res_huge = auto_fit_frame_box(huge, orig, bw, bh, film_type="positive", inset_mm=0.4)
        self.assertFalse(res_huge.changed)
        self.assertEqual(res_huge.reason, "clamped_rejected")
        self.assertEqual(res_huge.box, orig)

    def test_main_window_auto_fit_button_and_new_presets(self) -> None:
        from epson_studio.models import ScanResult

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=False, auto_connect=False, settings=s)
            try:
                win._chk_sim.setChecked(True)
                # Clicking new preset buttons loads 4 / 2 / 2 frames.
                win._action_bar.preset_buttons["v700_120_6x45"].click()
                self.assertEqual(len(win._canvas.frames), 4)
                win._action_bar.preset_buttons["v700_120_6x9"].click()
                self.assertEqual(len(win._canvas.frames), 2)
                win._action_bar.preset_buttons["v700_120_6x10"].click()
                self.assertEqual(len(win._canvas.frames), 2)

                # Clicking Auto Fit before overview logs guidance without error.
                win._action_bar.btn_auto_fit.click()
                self.assertIn("먼저 평판 전체 프리뷰", win._lbl_prog.fullText())

                # Load synthetic overview and run Auto Fit (all frames + multi-select subset).
                img, bw, bh = self._make_overview_150dpi()
                h_px, w_px = img.shape[:2]
                win._combo_film.setCurrentIndex(win._combo_film.findData("positive"))
                win._action_bar.preset_buttons["v700_120_6x9"].click()
                for b in win._canvas.frames:
                    c0, c1 = int(round((b.x_mm + 1.5) / bw * w_px)), int(round((b.x_mm + b.w_mm - 1.5) / bw * w_px))
                    r0, r1 = int(round((b.y_mm + 1.5) / bh * h_px)), int(round((b.y_mm + b.h_mm - 1.5) / bh * h_px))
                    img[r0:r1, c0:c1] = (34000, 32000, 30000)
                ov = ScanResult(
                    rgb=img, ir=None, dpi=150, bit_depth=16,
                    width_px=w_px, height_px=h_px, x_mm=0.0, y_mm=0.0, w_mm=bw, h_mm=bh,
                    tpu_mode=True, option_unit="tpu",
                )
                win._on_overview_ready(ov)
                win._action_bar.spin_auto_fit_inset.setValue(0.4)
                win._action_bar.btn_auto_fit.click()
                self.assertIn("2개 대상 중 2개 프레임 경계 보정", win._lbl_prog.fullText())
                for b in win._canvas.frames:
                    self.assertAlmostEqual(b.w_mm, 52.2, delta=1.1)

                # Multi-select subset mode leaves unselected frame untouched.
                win._canvas.set_frames([
                    FrameBox(1, 46.0, 38.0, 56.0, 83.0, True, 0.0),
                    FrameBox(2, 46.0, 125.0, 56.0, 83.0, True, 0.0),
                ], select_idx=0)
                res_sub = win._auto_fit_frames(selected_only=True)
                self.assertEqual(len(res_sub), 2)
                self.assertTrue(res_sub[0].changed)
                self.assertFalse(res_sub[1].changed)
                self.assertEqual(win._canvas.frames[1].w_mm, 56.0)
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_positive_slide_pos_lo_hi_excludes_holder_glass_and_preserves_edge_sky(self) -> None:
        from epson_studio.processing import RenderParams, develop_film_frame, extract_strip_calibration

        def _make_slide(lo: float, hi: float, sky_top_frac: float = 0.0, border_dark: float = 0.0, border_glass: float = 0.0) -> np.ndarray:
            h, w = 200, 200
            yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
            xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
            base = lo + (hi - lo) * (0.2 + 0.6 * yy + 0.2 * xx)
            img = np.stack([base, base * 0.95, base * 0.90], axis=-1)
            if sky_top_frac > 0.0:
                img[: int(h * sky_top_frac), :] = 0.78
            if border_dark > 0.0:
                b = int(h * border_dark)
                img[:b, :] = 0.008
                img[-b:, :] = 0.008
                img[:, :b] = 0.008
                img[:, -b:] = 0.008
            if border_glass > 0.0:
                b = int(h * border_glass)
                img[:b, :] = 0.95
            return np.clip(np.rint(img * 65535.0), 0, 65535).astype(np.uint16)

        # 1. Bright sky in top 8% must not be trimmed away by an overly wide fixed border margin.
        s_sky = _make_slide(0.02, 0.35, sky_top_frac=0.08)
        d_sky: dict = {}
        develop_film_frame(s_sky, RenderParams(film_type="positive"), ir_diag=d_sky)
        self.assertGreaterEqual(float(d_sky["applied_pos_hi"]), 0.72)

        # 2. Loosely framed slide with 14% dark holder + 14% bare glass leak must exclude both borders.
        s_dirty = _make_slide(0.04, 0.50)
        s_dirty[:28, :] = int(0.95 * 65535)
        s_dirty[-28:, :] = int(0.008 * 65535)
        d_dirty: dict = {}
        develop_film_frame(s_dirty, RenderParams(film_type="positive"), ir_diag=d_dirty)
        self.assertGreater(float(d_dirty["applied_pos_lo"]), 0.025)
        self.assertLess(float(d_dirty["applied_pos_hi"]), 0.85)

        # 3. Single-frame extract_strip_calibration must match per-frame _develop_to_pos_f32.
        cal_single = extract_strip_calibration(s_dirty, film_type="positive")
        self.assertAlmostEqual(float(cal_single["pos_lo"]), float(d_dirty["applied_pos_lo"]), delta=0.005)
        self.assertAlmostEqual(float(cal_single["pos_hi"]), float(d_dirty["applied_pos_hi"]), delta=0.005)

    def test_positive_slide_color_lock_excludes_empty_dark_and_glass_slots(self) -> None:
        from unittest.mock import patch

        from epson_studio.gui.scan_controls_panel import extract_holder_calibration
        from epson_studio.gui.workers import ExportWorker
        from epson_studio.models import ScanResult
        from epson_studio.processing import RenderParams, extract_strip_calibration

        def _make_slide(lo: float, hi: float) -> np.ndarray:
            h, w = 128, 128
            yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
            xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
            base = lo + (hi - lo) * (0.2 + 0.6 * yy + 0.2 * xx)
            img = np.stack([base, base * 0.95, base * 0.90], axis=-1)
            return np.clip(np.rint(img * 65535.0), 0, 65535).astype(np.uint16)

        slides = [_make_slide(0.02, 0.72), _make_slide(0.02, 0.55), _make_slide(0.02, 0.42)]
        empty_dark = [np.full((128, 128, 3), int(0.008 * 65535), dtype=np.uint16) for _ in range(9)]
        empty_glass = [np.full((128, 128, 3), int(0.99 * 65535), dtype=np.uint16) for _ in range(9)]

        c_clean = extract_strip_calibration(slides, film_type="positive", border_margin_frac=0.0)
        c_dark = extract_strip_calibration(slides + empty_dark, film_type="positive", border_margin_frac=0.0)
        c_glass = extract_strip_calibration(slides + empty_glass, film_type="positive", border_margin_frac=0.0)

        self.assertAlmostEqual(c_dark["pos_lo"], c_clean["pos_lo"], delta=0.005)
        self.assertAlmostEqual(c_dark["pos_hi"], c_clean["pos_hi"], delta=0.005)
        self.assertAlmostEqual(c_glass["pos_lo"], c_clean["pos_lo"], delta=0.005)
        self.assertAlmostEqual(c_glass["pos_hi"], c_clean["pos_hi"], delta=0.005)
        self.assertLess(c_dark["valid_film_ratio"], 0.6)
        self.assertLess(c_glass["valid_film_ratio"], 0.6)

        # Also verify extract_holder_calibration filters empty slots in a 12-frame slide holder.
        scanned = {
            i + 1: ScanResult(
                rgb=arr, ir=None, dpi=300, bit_depth=16,
                width_px=128, height_px=128, x_mm=0.0, y_mm=0.0, w_mm=36.0, h_mm=24.0,
            )
            for i, arr in enumerate(slides + empty_dark)
        }
        cal_holder, n_used = extract_holder_calibration(None, scanned, [], film_type="positive")
        self.assertIsNotNone(cal_holder)
        self.assertEqual(n_used, 3)
        assert cal_holder is not None
        self.assertAlmostEqual(float(cal_holder["border_margin"]), 0.06, places=4)

        # Verify ExportWorker logs pos_lo and pos_hi inside lock_cal for positive slides.
        logged: list[tuple[str, dict]] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = ExportWorker()
            worker.enqueue({
                "frame_index": 1,
                "save_num": 1,
                "result": scanned[1],
                "params": RenderParams(film_type="positive", locked_calibration=cal_holder),
                "out_dir": tmpdir,
                "prefix": "slide_test",
                "fmt": "tif",
            })
            worker.stop()
            with patch("epson_studio.gui.workers.append_scan_debug_log", side_effect=lambda ev, pl: logged.append((ev, pl))):
                worker.run()
        diag_events = [pl for ev, pl in logged if ev == "export_ir_diag"]
        self.assertEqual(len(diag_events), 1)
        self.assertIn("lock_cal", diag_events[0])
        self.assertIn("pos_lo", diag_events[0]["lock_cal"])
        self.assertIn("pos_hi", diag_events[0]["lock_cal"])

    def test_positive_slide_no_double_gamma_washout(self) -> None:
        from epson_studio.gui.scan_controls_panel import render_base_overview_u8
        from epson_studio.models import ScanResult
        from epson_studio.processing import RenderParams, develop_film_frame, develop_overview_preview

        # Synthetic GT-X900 gamma-encoded E-6 slide matching measured screenshot distribution:
        # shadow ~0.13, midtone ~0.43, highlight ~0.86
        h, w = 120, 120
        yy = np.linspace(0.13, 0.86, h, dtype=np.float32)[:, None]
        img_f = np.repeat(yy[..., None], w, axis=1)
        img_f = np.repeat(img_f, 3, axis=2)
        raw = np.clip(np.rint(img_f * 65535.0), 0, 65535).astype(np.uint16)

        ov = develop_overview_preview(raw, film_type="positive")
        self.assertLess(float(ov[:10].mean()), 15.0)
        self.assertAlmostEqual(float(ov[h // 2 - 2 : h // 2 + 2].mean()), 116.0, delta=6.0)

        out_no_al = develop_film_frame(raw, RenderParams(film_type="positive", slide_auto_levels=False), output_16bit=False)
        self.assertLess(float(out_no_al[:10].mean()), 45.0)
        self.assertAlmostEqual(float(out_no_al[h // 2 - 2 : h // 2 + 2].mean()), 126.0, delta=6.0)

        out_al = develop_film_frame(raw, RenderParams(film_type="positive", slide_auto_levels=True), output_16bit=False)
        self.assertLess(float(out_al[:10].mean()), 15.0)
        self.assertAlmostEqual(float(out_al[h // 2 - 2 : h // 2 + 2].mean()), 116.0, delta=8.0)

        res = ScanResult(
            rgb=raw, ir=None, dpi=150, bit_depth=16,
            width_px=w, height_px=h, x_mm=0.0, y_mm=0.0, w_mm=56.0, h_mm=70.0,
        )
        base_u8 = render_base_overview_u8(res, film_type="positive", develop_negative=False)
        self.assertIsNotNone(base_u8)
        assert base_u8 is not None
        self.assertLess(float(base_u8[:10].mean()), 45.0)
        self.assertAlmostEqual(float(base_u8[h // 2 - 2 : h // 2 + 2].mean()), 126.0, delta=6.0)

    def test_positive_slide_candidate_d_black_floor_and_tone_curve(self) -> None:
        from unittest.mock import patch

        from epson_studio.gui.workers import ExportWorker
        from epson_studio.models import ScanResult
        from epson_studio.processing import (
            POSITIVE_BLACK_FLOOR_MAX_DELTA,
            RenderParams,
            develop_film_frame,
            extract_strip_calibration,
        )

        # 1. Synthetic E-6 slide with realistic Epson red shadow leak (R~0.17, G~0.11, B~0.13) and neutral highlight (~0.88).
        h, w = 160, 160
        t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        t = np.repeat(t, w, axis=1)
        r = 0.17 + (0.88 - 0.17) * t
        g = 0.11 + (0.88 - 0.11) * t
        b = 0.13 + (0.88 - 0.13) * t
        slide = np.clip(np.rint(np.stack([r, g, b], axis=-1) * 65535.0), 0, 65535).astype(np.uint16)

        diag: dict = {}
        out_f = develop_film_frame(
            slide, RenderParams(film_type="positive"), output_16bit=True, ir_diag=diag
        ).astype(np.float32) / 65535.0
        lo_rgb = diag["applied_pos_lo_rgb"]
        self.assertEqual(len(lo_rgb), 3)
        self.assertGreater(lo_rgb[0] - lo_rgb[1], 0.045)
        self.assertLess(lo_rgb[0] - lo_rgb[1], 0.068)
        shadow = out_f[:16, :]
        self.assertLess(float(np.mean(np.abs(shadow[..., 0] - shadow[..., 1]))), 0.015)
        self.assertLess(float(np.percentile(out_f, 1.0)), 0.015)
        hi = out_f[-16:, :]
        self.assertLess(float(np.mean(np.abs(hi[..., 0] - hi[..., 1]))), 0.025)
        self.assertLess(float(np.mean(np.abs(hi[..., 2] - hi[..., 1]))), 0.025)

        # 2. Monochrome / all-red frame safety: delta_c clamped to POSITIVE_BLACK_FLOOR_MAX_DELTA (0.085).
        red_frame = np.zeros((100, 100, 3), dtype=np.uint16)
        red_frame[..., 0] = int(0.65 * 65535)
        red_frame[..., 1] = int(0.12 * 65535)
        red_frame[..., 2] = int(0.12 * 65535)
        d_red: dict = {}
        out_red = develop_film_frame(
            red_frame, RenderParams(film_type="positive"), output_16bit=False, ir_diag=d_red
        )
        lo_red = d_red["applied_pos_lo_rgb"]
        self.assertLessEqual(lo_red[0] - lo_red[1], POSITIVE_BLACK_FLOOR_MAX_DELTA + 1e-3)
        self.assertGreater(float(out_red[..., 0].mean()) - float(out_red[..., 1].mean()), 100.0)

        # 3. Holder color-lock consistency and legacy scalar-only lock backwards compatibility.
        cal = extract_strip_calibration(slide, film_type="positive")
        self.assertIn("pos_lo_rgb", cal)
        self.assertEqual(len(cal["pos_lo_rgb"]), 3)
        out_locked = develop_film_frame(
            slide, RenderParams(film_type="positive", locked_calibration=cal), output_16bit=True
        ).astype(np.float32) / 65535.0
        self.assertLess(float(np.mean(np.abs(out_locked - out_f))), 0.002)

        legacy_lock = {"film_type": "positive", "pos_lo": 0.11, "pos_hi": 0.86}
        out_legacy = develop_film_frame(
            slide, RenderParams(film_type="positive", locked_calibration=legacy_lock), output_16bit=False
        )
        self.assertEqual(out_legacy.shape, slide.shape)

        # 4. ExportWorker logs pos_lo_rgb inside lock_cal.
        res = ScanResult(
            rgb=slide, ir=None, dpi=300, bit_depth=16,
            width_px=w, height_px=h, x_mm=0.0, y_mm=0.0, w_mm=36.0, h_mm=24.0,
        )
        logged: list[tuple[str, dict]] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = ExportWorker()
            worker.enqueue({
                "frame_index": 1,
                "save_num": 1,
                "result": res,
                "params": RenderParams(film_type="positive", locked_calibration=cal),
                "out_dir": tmpdir,
                "prefix": "slide_d_test",
                "fmt": "tif",
            })
            worker.stop()
            with patch("epson_studio.gui.workers.append_scan_debug_log", side_effect=lambda ev, pl: logged.append((ev, pl))):
                worker.run()
        diag_events = [pl for ev, pl in logged if ev == "export_ir_diag"]
        self.assertEqual(len(diag_events), 1)
        self.assertIn("pos_lo_rgb", diag_events[0]["lock_cal"])
        self.assertEqual(len(diag_events[0]["lock_cal"]["pos_lo_rgb"]), 3)

        # 5. linear_raw_mode=True bypasses black-floor alignment and tone curve completely.
        out_lin = develop_film_frame(
            slide, RenderParams(film_type="positive", linear_raw_mode=True), output_16bit=True
        )
        self.assertLess(float(np.mean(np.abs(out_lin.astype(np.float32) - slide.astype(np.float32)))), 2.0)

    def test_c41_color_lock_candidate_c_max_base_median_and_exposure_assist(self) -> None:
        from epson_studio.processing import (
            C41_LOCK_EXP_SCALE_MAX,
            C41_LOCK_EXP_SCALE_MIN,
            RenderParams,
            develop_film_frame,
            extract_strip_calibration,
        )

        h, w = 160, 200
        gy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        gx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
        grad = 0.7 * gy + 0.3 * gx

        def _make_c41(d_lo: tuple[float, float, float], d_hi: tuple[float, float, float], base: tuple[float, float, float]) -> np.ndarray:
            lo_a = np.array(d_lo, dtype=np.float32)[None, None, :]
            hi_a = np.array(d_hi, dtype=np.float32)[None, None, :]
            base_a = np.array(base, dtype=np.float32)[None, None, :]
            d = lo_a + (hi_a - lo_a) * grad[..., None]
            rgb = np.clip(base_a * (10.0 ** (-d)), 0.0, 1.0)
            return np.clip(rgb * 65535.0, 0, 65535).astype(np.uint16)

        fr_clean = _make_c41((0.01, 0.01, 0.01), (0.16, 0.34, 0.45), (0.72, 0.49, 0.40))
        fr_mid = _make_c41((0.01, 0.01, 0.01), (0.18, 0.36, 0.49), (0.68, 0.44, 0.35))
        fr_thin = _make_c41((0.01, 0.01, 0.01), (0.09, 0.19, 0.27), (0.69, 0.45, 0.37))
        fr_dense_outlier = _make_c41((0.01, 0.01, 0.01), (0.34, 0.68, 1.05), (0.66, 0.41, 0.29))

        cal = extract_strip_calibration(
            [fr_clean, fr_mid, fr_thin, fr_dense_outlier],
            film_type="color_negative",
            border_margin_frac=0.0,
        )
        self.assertTrue(cal.get("exposure_assist"))

        # 1. Max-base keeps the cleanest frame's orange-mask base instead of being diluted downward.
        clean_p996 = np.percentile(fr_clean.reshape(-1, 3).astype(np.float32) / 65535.0, 99.6, axis=0)
        self.assertGreaterEqual(cal["base_rgb_norm"][0], float(clean_p996[0]) - 0.005)
        self.assertGreaterEqual(cal["base_rgb_norm"][2], float(clean_p996[2]) - 0.005)
        self.assertGreater(cal["base_rgb_norm"][2], 0.37)

        # 2. Median d_high resists the single dense outlier (B=1.05 must NOT pull strip d_high[B] above 0.60).
        self.assertLess(cal["d_high"][2], 0.60)
        # Median gamma_blend stays tightly bounded without outlier hijack.
        for g_val in cal["gamma_blend"]:
            self.assertGreaterEqual(g_val, 0.90)
            self.assertLessEqual(g_val, 1.12)

        # 3. Exposure assist preserves exact locked channel span ratio while gently adapting exposure scale.
        strip_span = np.array(cal["d_high"], dtype=np.float32) - np.array(cal["d_low"], dtype=np.float32)
        strip_ratio = strip_span / np.mean(strip_span)

        diag_thin: dict = {}
        diag_dense: dict = {}
        develop_film_frame(fr_thin, RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal), ir_diag=diag_thin)
        develop_film_frame(fr_dense_outlier, RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal), ir_diag=diag_dense)

        span_thin = np.array(diag_thin["applied_d_high"], dtype=np.float32) - np.array(diag_thin["applied_d_low"], dtype=np.float32)
        span_dense = np.array(diag_dense["applied_d_high"], dtype=np.float32) - np.array(diag_dense["applied_d_low"], dtype=np.float32)

        self.assertTrue(np.allclose(span_thin / np.mean(span_thin), strip_ratio, atol=1e-3))
        self.assertTrue(np.allclose(span_dense / np.mean(span_dense), strip_ratio, atol=1e-3))
        self.assertLess(float(np.mean(span_thin)), float(np.mean(strip_span)))
        self.assertGreater(float(np.mean(span_dense)), float(np.mean(strip_span)))
        self.assertGreaterEqual(float(np.mean(span_thin)) / float(np.mean(strip_span)), C41_LOCK_EXP_SCALE_MIN - 1e-3)
        self.assertLessEqual(float(np.mean(span_dense)) / float(np.mean(strip_span)), C41_LOCK_EXP_SCALE_MAX + 1e-3)

        # 4. IR ON vs IR OFF consistency under exposure_assist=True.
        ir_clean = np.full((h, w), 65200, dtype=np.uint16)
        diag_ir: dict = {}
        diag_no_ir: dict = {}
        out_ir = develop_film_frame(
            fr_mid,
            RenderParams(film_type="color_negative", ir_dust_removal=True, locked_calibration=cal),
            raw_ir=ir_clean,
            dpi=600,
            output_16bit=False,
            ir_diag=diag_ir,
        )
        out_no_ir = develop_film_frame(
            fr_mid,
            RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=cal),
            raw_ir=None,
            output_16bit=False,
            ir_diag=diag_no_ir,
        )
        self.assertLessEqual(float(np.median(np.abs(out_ir.astype(np.int16) - out_no_ir.astype(np.int16)))), 1.0)
        self.assertEqual(diag_ir["applied_d_high"], diag_no_ir["applied_d_high"])

        # 5. Legacy lock dict without exposure_assist keeps strict fixed d_high.
        legacy_cal = dict(cal)
        legacy_cal.pop("exposure_assist", None)
        diag_legacy: dict = {}
        develop_film_frame(
            fr_dense_outlier,
            RenderParams(film_type="color_negative", ir_dust_removal=False, locked_calibration=legacy_cal),
            ir_diag=diag_legacy,
        )
        self.assertTrue(np.allclose(diag_legacy["applied_d_high"], legacy_cal["d_high"], atol=1e-3))


    def test_about_dialog_contains_kofi_and_github_links(self) -> None:
        from unittest.mock import patch
        from PyQt5.QtWidgets import QMessageBox
        from epson_studio.gui.scan_controls_panel import build_about_html, show_about_dialog

        html = build_about_html("Scan Studio for Epson", "0.5.2")
        self.assertIn("https://ko-fi.com/presstheshutter", html)
        self.assertIn("https://github.com/presstheshutter/scan-studio-for-epson", html)
        self.assertIn("https://github.com/presstheshutter/scan-studio-for-epson/issues", html)
        self.assertIn("GPL-3.0-or-later", html)

        captured: dict = {}

        def _fake_exec(box_self):
            captured["fmt"] = box_self.textFormat()
            captured["flags"] = box_self.textInteractionFlags()
            captured["text"] = box_self.text()
            return QMessageBox.Ok

        with patch.object(QMessageBox, "exec_", _fake_exec):
            show_about_dialog(None, "Scan Studio for Epson", "0.5.2")

        self.assertEqual(captured["fmt"], Qt.RichText)
        self.assertTrue(bool(captured["flags"] & Qt.TextBrowserInteraction))
        self.assertIn("https://ko-fi.com/presstheshutter", captured["text"])

    def test_neutral_grey_pro_ui_tab1_3col_tab2_proposal_c_and_darkroom_tools(self) -> None:
        from PyQt5.QtCore import QPointF
        from PyQt5.QtGui import QImage, QKeyEvent, QPixmap
        from epson_studio.gui.theme import (
            BG_CONTROL,
            BG_PANEL,
            BG_WINDOW,
            BORDER_HAIRLINE,
            DARK_STYLESHEET,
        )
        from epson_studio.gui.workers import DevelopPreviewWorker
        from epson_studio.models import ScanResult

        # 1. Neutral Grey tokens & zero blue slider fill
        self.assertEqual(BG_WINDOW, "#1e1e1e")
        self.assertEqual(BG_PANEL, "#242424")
        self.assertEqual(BG_CONTROL, "#2d2d2d")
        self.assertEqual(BORDER_HAIRLINE, "#333333")
        self.assertIn(BG_WINDOW, DARK_STYLESHEET)
        self.assertIn("background: transparent", DARK_STYLESHEET)

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson_pro_ui.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win.resize(1360, 860)
                win.show()
                QCoreApplication.processEvents()

                # 2. Tab 1 full-height 3-column layout
                self.assertEqual(win._splitter.count(), 3)
                self.assertIs(win._splitter.widget(0), win._controls)
                self.assertIs(win._splitter.widget(2), win._tab1_right_rail)
                self.assertTrue(win._tabs.tabBar().isHidden())

                # Unified top bar segmented switcher <-> _tabs sync
                win._toolbar.tab_switcher.set_value("1", emit=True)
                self.assertEqual(win._tabs.currentIndex(), 1)
                win._tabs.setCurrentIndex(0)
                self.assertEqual(win._toolbar.tab_switcher.current_value(), "0")

                # 3. Noritsu Gray + 2px underline styling on both Tab 1 and Tab 2
                for pad in (win._grade_bar, win._develop_panel._noritsu_pad):
                    css = pad.key_buttons["c+"].styleSheet()
                    self.assertIn("#2d2d2d", css)
                    self.assertIn("border-bottom: 2px solid #06b6d4", css)
                    css_rst = pad.key_buttons["reset"].styleSheet()
                    self.assertIn("#2d2d2d", css_rst)
                    self.assertIn("border-bottom: 2px solid", css_rst)

                # 4. Tab 2 Proposal C 3-column layout & 4-mode view selector
                dp = win._develop_panel
                self.assertEqual(dp._dev_splitter.count(), 3)
                self.assertIs(dp._dev_splitter.widget(0), dp._left_rail)
                self.assertIs(dp._dev_splitter.widget(1), dp._center_stage)
                self.assertIs(dp._dev_splitter.widget(2), dp._right_rail)
                self.assertEqual(
                    list(dp._view_seg.buttons.keys()),
                    ["result", "before", "negative", "ir_mask"],
                )

                # Scan two mock frames & check filmstrip sync + log mirror
                fr1 = win.sim_scanner.scan_window(10.0, 10.0, 24.0, 36.0, dpi=300, include_ir=True, option_unit="tpu")
                fr2 = win.sim_scanner.scan_window(45.0, 10.0, 24.0, 36.0, dpi=300, include_ir=True, option_unit="tpu")
                win._on_frame_scanned(1, fr1)
                win._on_frame_scanned(2, fr2)
                win._log("mirror-check-line")
                self.assertIn("mirror-check-line", dp._log_mirror.log_box.toPlainText())
                dp._filmstrip.frameSelected.emit(1)
                self.assertEqual(dp.current_frame_idx(), 1)

                # 4-mode seg <-> hidden combo sync
                dp._view_seg.set_value("before", emit=True)
                self.assertEqual(dp._combo_view.currentData(), "before")
                dp._view_seg.set_value("ir_mask", emit=True)
                self.assertEqual(dp._combo_view.currentData(), "ir_mask")
                dp._btn_split.setChecked(True)
                self.assertEqual(dp._combo_view.currentData(), "result")
                self.assertTrue(dp._preview.is_split_mode())

                # 5. DevelopPreviewCanvas darkroom tools: Hold-BEFORE, Clipping, RGB HUD
                win._tabs.setCurrentIndex(1)
                QCoreApplication.processEvents()
                pv = dp._preview
                img = QImage(100, 80, QImage.Format_RGB888)
                img.fill(Qt.black)
                img.setPixelColor(50, 40, Qt.white)
                pix = QPixmap.fromImage(img)
                pv.set_pixmap(pix)
                pv.set_display_image(img)
                pv.set_before_pixmap(pix)

                # Clipping shortcut (J)
                pv.setFocus()
                QCoreApplication.processEvents()
                win.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_J, Qt.NoModifier))
                self.assertTrue(pv.is_clipping_overlay())
                win.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_J, Qt.NoModifier))
                self.assertFalse(pv.is_clipping_overlay())

                # Hold-BEFORE shortcut (Space press/release)
                win.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
                self.assertTrue(pv.is_hold_before())
                win.keyReleaseEvent(QKeyEvent(QEvent.KeyRelease, Qt.Key_Space, Qt.NoModifier))
                self.assertFalse(pv.is_hold_before())

                # Live RGB/Luma pixel readout at canvas center
                rect = pv._image_rect()
                px_info = pv.pixel_at_pos(QPointF(rect.center().x(), rect.center().y()))
                self.assertIsNotNone(px_info)
                assert px_info is not None
                self.assertEqual(px_info[2:6], (255, 255, 255, 255))

                # Zen mode shortcut (Tab) hides/restores side rails
                win._toolbar.btn_zen.setChecked(True)
                self.assertTrue(dp._left_rail.isHidden())
                self.assertTrue(dp._right_rail.isHidden())
                self.assertTrue(dp._filmstrip.isHidden())
                win._toolbar.btn_zen.setChecked(False)
                self.assertFalse(dp._left_rail.isHidden())
                self.assertFalse(dp._right_rail.isHidden())
                self.assertFalse(dp._filmstrip.isHidden())
            finally:
                win.close()
                QCoreApplication.processEvents()

        # 6. DevelopPreviewWorker 'before' mode & cached 'before_disp' in 'result' mode
        worker = DevelopPreviewWorker()
        outs: list[tuple[int, int, object, object, object]] = []
        worker.previewReady.connect(lambda g, f, d, e, i: outs.append((g, f, d, e, i)))
        worker.start()
        try:
            rgb = np.full((64, 64, 3), 28000, dtype=np.uint16)
            worker.enqueue(1, 1, rgb, None, 300, RenderParams(exposure_ev=1.5), "result")
            deadline = time.monotonic() + 5.0
            while len(outs) < 1 and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(outs), 1)
            self.assertIsNone(outs[0][3])
            self.assertIn("before_disp", outs[0][4])

            worker.enqueue(2, 1, rgb, None, 300, RenderParams(exposure_ev=1.5), "before")
            deadline = time.monotonic() + 5.0
            while len(outs) < 2 and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(outs), 2)
            self.assertIsNone(outs[1][3])
            np.testing.assert_array_equal(outs[1][2], outs[0][4]["before_disp"])
        finally:
            worker.stop()
            worker.wait(2000)


class TestBwNegativeMonoScan(unittest.TestCase):
    def setUp(self) -> None:
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)
    def test_bw_gray_esci2_params_and_unpack(self) -> None:
        from epson_studio.esci2 import unpack_epson_16bit_gray

        for opt, expected_opt in (("tpu", 0x01), ("tpu2", 0x05), ("flatbed", 0x00)):
            blk = build_fs_scan_params(
                0, 0, 1000, 1000, 4800,
                bit_depth=16,
                color_mode="gray",
                option_unit=opt,
                film_type="bw_negative",
                linear_gamma=True,
                block_lines=32,
            )
            self.assertEqual(blk[24], 0x00)
            self.assertEqual(blk[25], 16)
            self.assertEqual(blk[26], expected_opt)
            self.assertEqual(blk[32], 0x00)
            self.assertEqual(blk[33], 0x80)
            self.assertEqual(blk[37], 0x00)

        blk_rgb_wide = build_fs_scan_params(
            0, 0, 10582, 1000, 4800, bit_depth=16, color_mode="rgb", option_unit="tpu2", block_lines=32
        )
        blk_gray_wide = build_fs_scan_params(
            0, 0, 10582, 1000, 4800, bit_depth=16, color_mode="gray", option_unit="tpu2", block_lines=32
        )
        self.assertGreater(blk_gray_wide[28], blk_rgb_wide[28])
        self.assertEqual(blk_gray_wide[28], 12)  # 262144 // (10582 * 2)

        raw = bytearray(np.array([[100, 2000], [30000, 65000]], dtype="<u2").tobytes())
        unpacked = unpack_epson_16bit_gray(raw, 2, 2)
        self.assertEqual(unpacked.shape, (2, 2))
        self.assertEqual(unpacked.dtype, np.uint16)
        self.assertEqual(int(unpacked[0, 1]), 2000)
        self.assertEqual(int(unpacked[1, 1]), 65000)

    def test_epson_scanner_uses_gray_only_for_bw_negative_window(self) -> None:
        from unittest.mock import MagicMock

        sc = EpsonScanner(None)
        sc.transport = MagicMock()
        sc.transport.is_open = True
        sc.transport.probe.return_value = True
        sc.transport.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")
        sc._identity = parse_fs_identity(
            bytes.fromhex(
                "42380000c01200001900000000320000609f0000609f000060db000000000000"
                "00000000a06e0000e0b50000870047542d58393030202020202020202020312e"
                "303610100096000080bb000000000000"
            )
        )
        calls: list[tuple[str, str]] = []

        def _fake_pass(*, w_px, h_px, color_mode, label, **_kw):
            calls.append((color_mode, label))
            ch = 3 if color_mode == "rgb" else 1
            return bytearray(w_px * h_px * ch * 2)

        sc._run_esci2_pass = _fake_pass  # type: ignore[method-assign]

        res_bw = sc.scan_window(10.0, 10.0, 4.0, 4.0, dpi=300, include_ir=False, film_type="bw_negative")
        self.assertEqual(res_bw.rgb.ndim, 2)
        self.assertEqual(res_bw.rgb.dtype, np.uint16)
        self.assertEqual(calls[-1][0], "gray")
        self.assertIn("흑백(1ch)", calls[-1][1])

        res_c41 = sc.scan_window(10.0, 10.0, 4.0, 4.0, dpi=300, include_ir=False, film_type="color_negative")
        self.assertEqual(res_c41.rgb.ndim, 3)
        self.assertEqual(res_c41.rgb.shape[2], 3)
        self.assertEqual(calls[-1][0], "rgb")

        res_ov = sc.scan_overview(dpi=150, film_type="bw_negative")
        self.assertEqual(res_ov.rgb.ndim, 3)
        self.assertEqual(res_ov.rgb.shape[2], 3)
        self.assertEqual(calls[-1][0], "rgb")

    def test_bw_mono_end_to_end_develop_export_preview_and_budget(self) -> None:
        import json
        from PIL import Image
        from epson_studio.focus import compute_laplacian_variance
        from epson_studio.frame_geometry import (
            extract_rotated_scan_result,
            plan_vertical_strip_groups,
            slice_scan_result_from_strip,
        )
        from epson_studio.gui.develop_panel import DevelopPanel
        from epson_studio.gui.workers import DevelopPreviewWorker
        from epson_studio.processing import save_image, save_raw_ir_dump

        sim = SimulatedEpsonScanner()
        res_bw = sim.scan_window(20.0, 20.0, 20.0, 20.0, dpi=300, include_ir=False, film_type="bw_negative")
        self.assertEqual(res_bw.rgb.ndim, 2)
        self.assertEqual(res_bw.rgb.dtype, np.uint16)
        self.assertGreater(compute_laplacian_variance(res_bw.rgb), 0.0)

        # Strip slicing & rotation preserve 2D shape
        sub = slice_scan_result_from_strip(res_bw, (22.0, 22.0, 10.0, 10.0))
        self.assertEqual(sub.rgb.ndim, 2)
        rot_box = FrameBox(index=1, x_mm=22.0, y_mm=22.0, w_mm=8.0, h_mm=8.0, rotation_deg=7.5)
        rot = extract_rotated_scan_result(sub, rot_box)
        self.assertEqual(rot.rgb.ndim, 2)

        # Strip budget with channels=1 allows 3x larger union strip than channels=3
        wins = [(10.0, 10.0, 56.0, 56.0), (10.0, 68.0, 56.0, 56.0)]
        g_rgb = plan_vertical_strip_groups(wins, 2400, 149.0, 246.0, budget_bytes=200 * 1024 * 1024, channels=3)
        g_gray = plan_vertical_strip_groups(wins, 2400, 149.0, 246.0, budget_bytes=200 * 1024 * 1024, channels=1)
        self.assertEqual(len(g_rgb), 2)
        self.assertEqual(len(g_gray), 1)

        # Numerical equivalence of 1-channel fast path vs 3-channel [g, g, g]
        gray_u16 = res_bw.rgb
        rgb_equiv = np.repeat(gray_u16[..., None], 3, axis=2)
        for p in (
            RenderParams(film_type="bw_negative"),
            RenderParams(film_type="bw_negative", exposure_ev=0.5, contrast=1.2, temperature=15.0, tint=-10.0, cmy_c=4, cmy_m=-3),
            RenderParams(
                film_type="bw_negative",
                locked_calibration={
                    "film_type": "bw_negative",
                    "base_rgb_norm": [0.72, 0.72, 0.72],
                    "d_low": [0.02, 0.02, 0.02],
                    "d_high": [0.85, 0.85, 0.85],
                    "gamma_blend": [1.0, 1.0, 1.0],
                    "exposure_assist": True,
                },
            ),
        ):
            diag_1: dict = {}
            out_1 = develop_film_frame(gray_u16, p, output_16bit=False, ir_diag=diag_1)
            out_3 = develop_film_frame(rgb_equiv, p, output_16bit=False)
            self.assertEqual(out_1.shape, out_3.shape)
            self.assertLessEqual(int(np.max(np.abs(out_1.astype(np.int16) - out_3.astype(np.int16)))), 1)
            self.assertEqual(len(diag_1["applied_base_rgb_norm"]), 3)

        # prepare_linear_raw_frame, save_image (16-bit gray TIFF + 8-bit gray JPEG), save_raw_ir_dump
        with tempfile.TemporaryDirectory() as tmpdir:
            tif_p = os.path.join(tmpdir, "bw_gray.tif")
            jpg_p = os.path.join(tmpdir, "bw_gray.jpg")
            save_image(gray_u16, tif_p, dpi=300)
            save_image(gray_u16, jpg_p, dpi=300, jpeg_quality=95)
            loaded_tif = cv2.imread(tif_p, cv2.IMREAD_UNCHANGED)
            self.assertIsNotNone(loaded_tif)
            self.assertEqual(loaded_tif.ndim, 2)
            self.assertEqual(loaded_tif.dtype, np.uint16)
            np.testing.assert_array_equal(loaded_tif, gray_u16)
            with Image.open(jpg_p) as im_jpg:
                self.assertEqual(im_jpg.mode, "L")
            dumped = save_raw_ir_dump(
                gray_u16, None, RenderParams(film_type="bw_negative"), tmpdir, "bw_dump", scan_meta={"dpi": 300}
            )
            self.assertIn("bw_dump_raw_rgb.tif", dumped)
            with open(os.path.join(tmpdir, "bw_dump_ir_meta.json"), encoding="utf-8") as mf:
                meta = json.load(mf)
            self.assertEqual(meta["scan_meta"]["raw_channels"], 1)

        from PyQt5.QtWidgets import QApplication

        _app = QApplication.instance() or QApplication([])
        # DevelopPanel._array_to_qimage & DevelopPreviewWorker handle 2D B&W cleanly
        qimg_2d = DevelopPanel._array_to_qimage((gray_u16 >> 8).astype(np.uint8))
        self.assertFalse(qimg_2d.isNull())
        self.assertEqual((qimg_2d.width(), qimg_2d.height()), (gray_u16.shape[1], gray_u16.shape[0]))

        worker = DevelopPreviewWorker()
        outs: list[tuple[int, int, object, object, object]] = []
        worker.previewReady.connect(lambda g, f, d, e, i: outs.append((g, f, d, e, i)))
        worker.start()
        try:
            for gen, mode in ((1, "result"), (2, "before"), (3, "negative"), (4, "ir_mask")):
                worker.enqueue(gen, 1, gray_u16, None, 300, RenderParams(film_type="bw_negative"), mode)
                deadline = time.monotonic() + 5.0
                while len(outs) < gen and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.02)
            self.assertEqual(len(outs), 4)
            for _g, _f, disp, err, _info in outs:
                self.assertIsNone(err)
                self.assertIsNotNone(disp)
                self.assertEqual(disp.ndim, 3)
                self.assertEqual(disp.shape[2], 3)
        finally:
            worker.stop()
            worker.wait(2000)

    def test_recover_stuck_session_stage1_handles_stale_00_fsf_reply(self) -> None:
        from epson_studio.esci2 import CMD_ESC_RESET

        real_v700_fs_f = bytes.fromhex("0100c000000000000080000000000000")

        class _StaleFsFTransport(EpsonTransport):
            def __init__(self, mode: str) -> None:
                super().__init__()
                self._mode = mode
                self._open = True
                self._rx = bytearray()
                self._fsf_count = 0
                self.reopen_calls = 0
                self.reset_calls = 0
                self.esc_reset_calls = 0
                self.summary = EpsonDeviceSummary(device_path=r"\\.\usbscan0", model_name="GT-X900", product_code="V700")

            @property
            def is_open(self) -> bool:
                return self._open

            def open(self) -> EpsonDeviceSummary:
                self._open = True
                return self.summary

            def close(self) -> None:
                self._open = False

            def reopen(self, delay_s: float = 1.5, cancel_event=None) -> EpsonDeviceSummary:
                self.reopen_calls += 1
                return self.summary

            def reset_pipe(self) -> bool:
                self.reset_calls += 1
                return False

            def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
                return

            def write(self, data: bytes) -> int:
                if data == CMD_ESC_RESET:
                    self.esc_reset_calls += 1
                    self._rx.clear()
                    self._rx.append(ACK)
                elif data == CMD_FS_STATUS:
                    self._fsf_count += 1
                    if self._mode == "split":
                        self._rx.extend(b"\x00" + real_v700_fs_f)
                    elif self._mode == "persistent_00_then_esc_reset":
                        if self.esc_reset_calls > 0:
                            self._rx.extend(real_v700_fs_f)
                        else:
                            self._rx.extend(b"\x00")
                return len(data)

            def read(self, size: int, exact: bool = False) -> bytes:
                if self._mode == "split" and len(self._rx) == 17:
                    # Simulate split packet: first return only stale 0x00, next return 16B FS F
                    out = bytes(self._rx[:1])
                    del self._rx[:1]
                    return out
                if not self._rx:
                    raise EpsonTransportError("timeout", winerror=121, timeout=True)
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out

        # Subcase A: stale 0x00 followed by 16B FS F in continuation read -> recovers in Stage 1
        tr_split = _StaleFsFTransport("split")
        sc_split = EpsonScanner(tr_split)
        sc_split.RECOVERY_STEP_SETTLE_S = 0.001
        self.assertTrue(sc_split.recover_stuck_session())
        self.assertEqual(tr_split.reopen_calls, 0)
        self.assertEqual(tr_split.reset_calls, 0)
        self.assertEqual(tr_split.esc_reset_calls, 0)

        # Subcase B: persistent 1B 0x00 triggers Stage 1 ESC @ and recovers without Stage 2/3
        tr_esc = _StaleFsFTransport("persistent_00_then_esc_reset")
        sc_esc = EpsonScanner(tr_esc)
        sc_esc.RECOVERY_STEP_SETTLE_S = 0.001
        self.assertTrue(sc_esc.recover_stuck_session())
        self.assertGreaterEqual(tr_esc.esc_reset_calls, 1)
        self.assertEqual(tr_esc.reopen_calls, 0)
        self.assertEqual(tr_esc.reset_calls, 0)

    def test_non_ir_strip_height_cap_keeps_120_bw_per_frame_and_groups_35mm(self) -> None:
        from epson_studio.frame_geometry import (
            DEFAULT_NON_IR_STRIP_BUDGET_BYTES,
            DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM,
            plan_vertical_strip_groups,
        )
        from epson_studio.gui.workers import FlatbedScanWorker

        f120_6x7 = [
            (116.0, 12.0, 56.0, 72.0),
            (116.0, 89.0, 56.0, 72.0),
            (116.0, 165.0, 56.0, 72.0),
        ]
        groups_120 = plan_vertical_strip_groups(
            f120_6x7,
            2400,
            203.2,
            254.0,
            option_unit="tpu2",
            budget_bytes=DEFAULT_NON_IR_STRIP_BUDGET_BYTES,
            channels=1,
            max_height_mm=DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM,
        )
        self.assertEqual([g.frame_positions for g in groups_120], [[0], [1], [2]])

        f35_3 = [
            (20.0, 10.0, 24.0, 36.0),
            (20.0, 48.0, 24.0, 36.0),
            (20.0, 86.0, 24.0, 36.0),
        ]
        groups_35 = plan_vertical_strip_groups(
            f35_3,
            2400,
            149.0,
            246.0,
            option_unit="tpu",
            budget_bytes=DEFAULT_NON_IR_STRIP_BUDGET_BYTES,
            channels=1,
            max_height_mm=DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM,
        )
        self.assertEqual([g.frame_positions for g in groups_35], [[0, 1, 2]])

        calls: list[tuple[float, float, float, float]] = []

        class _BwSpySim(SimulatedEpsonScanner):
            def scan_window(self, x_mm, y_mm, w_mm, h_mm, dpi=300, include_ir=False, **kw):
                calls.append((float(x_mm), float(y_mm), float(w_mm), float(h_mm)))
                return super().scan_window(x_mm, y_mm, w_mm, h_mm, dpi=300, include_ir=False, **kw)

        boxes = [
            FrameBox(1, 116.0, 12.0, 56.0, 72.0, True, 0.0),
            FrameBox(2, 116.0, 89.0, 56.0, 72.0, True, 0.0),
            FrameBox(3, 116.0, 165.0, 56.0, 72.0, True, 0.0),
        ]
        from PyQt5.QtWidgets import QApplication

        _app = QApplication.instance() or QApplication([])
        emitted: list[int] = []
        w = FlatbedScanWorker(
            _BwSpySim(),
            "scan_frames",
            frames=boxes,
            scan_cfg={"dpi": 2400, "include_ir": False, "film_type": "bw_negative", "option_unit": "tpu2"},
            inter_frame_delay_s=0.0,
        )
        w.frameScanned.connect(lambda fidx, _res: emitted.append(fidx))
        w.start()
        w.wait(5000)
        QCoreApplication.processEvents()
        self.assertEqual(len(calls), 3)
        self.assertEqual(emitted, [1, 2, 3])


class TestTpu2AnrWorkflowUx(unittest.TestCase):
    def setUp(self) -> None:
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)
    """Verify TPU2 + 8x10 ANR glass (emulsion-side UP) mirror, presets, auto-fit, resume, and QSettings UX."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def test_canvas_mirror_roundtrip_drag_resize_and_rotate(self) -> None:
        import math
        from PyQt5.QtCore import QPointF
        from PyQt5.QtGui import QMouseEvent

        canvas = FlatbedCanvasWidget()
        canvas.resize(900, 600)
        canvas.set_bed_area("TPU2 8×10 Glass", 203.2, 254.0)

        for land in (True, False):
            for flip_h in (False, True):
                canvas.set_landscape(land)
                canvas.set_flip_horizontal(flip_h)
                bed = canvas._bed_rect()
                b = FrameBox(1, 40.0, 20.0, 56.0, 70.0, True, 12.0)
                rect = canvas._box_to_rect(b, bed)
                center_mm = canvas._px_to_mm(rect.center(), bed)
                self.assertAlmostEqual(center_mm.x(), b.x_mm + b.w_mm * 0.5, places=1)
                self.assertAlmostEqual(center_mm.y(), b.y_mm + b.h_mm * 0.5, places=1)
                canvas.set_frames([b], select_idx=0)
                self.assertFalse(canvas.grab().isNull())

        # Verify drag-move, left/right resize, and rotate knob on flipped landscape canvas
        canvas.set_landscape(True)
        canvas.set_flip_horizontal(True)
        bed = canvas._bed_rect()
        dw, dh = canvas._disp_dims_mm()

        def _send_mouse(etype, pt: QPointF) -> None:
            ev = QMouseEvent(etype, pt, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            if etype == QEvent.MouseButtonPress:
                canvas.mousePressEvent(ev)
            elif etype == QEvent.MouseMove:
                canvas.mouseMoveEvent(ev)
            elif etype == QEvent.MouseButtonRelease:
                canvas.mouseReleaseEvent(ev)

        # Move right on screen (+20 mm visually) -> -20 mm in bed Y under landscape+flip_h
        orig = FrameBox(1, 40.0, 80.0, 56.0, 70.0, True, 0.0)
        canvas.set_frames([orig], select_idx=0)
        c0 = canvas._box_to_rect(orig, bed).center()
        dx_px = 20.0 * bed.width() / dw
        _send_mouse(QEvent.MouseButtonPress, c0)
        _send_mouse(QEvent.MouseMove, QPointF(c0.x() + dx_px, c0.y()))
        _send_mouse(QEvent.MouseButtonRelease, QPointF(c0.x() + dx_px, c0.y()))
        self.assertAlmostEqual(canvas.frames[0].y_mm, 60.0, delta=0.8)
        self.assertAlmostEqual(canvas.frames[0].x_mm, 40.0, delta=0.8)

        # Drag screen-right edge outward by +10 mm -> bed frame grows by 10 mm toward smaller y_mm
        orig2 = FrameBox(1, 40.0, 80.0, 56.0, 70.0, True, 0.0)
        canvas.set_frames([orig2], select_idx=0)
        r2 = canvas._box_to_rect(orig2, bed)
        edge_r = QPointF(r2.right(), r2.center().y())
        dx10 = 10.0 * bed.width() / dw
        _send_mouse(QEvent.MouseButtonPress, edge_r)
        _send_mouse(QEvent.MouseMove, QPointF(edge_r.x() + dx10, edge_r.y()))
        _send_mouse(QEvent.MouseButtonRelease, QPointF(edge_r.x() + dx10, edge_r.y()))
        self.assertAlmostEqual(canvas.frames[0].h_mm, 80.0, delta=0.8)
        self.assertAlmostEqual(canvas.frames[0].y_mm, 70.0, delta=0.8)

        # Drag rotate knob clockwise (+30 deg visually) -> stored physical rotation_deg becomes -30 deg
        orig3 = FrameBox(1, 40.0, 80.0, 56.0, 70.0, True, 0.0)
        canvas.set_frames([orig3], select_idx=0)
        knob = canvas._rot_knob_px(orig3, bed)
        c3 = canvas._box_to_rect(orig3, bed).center()
        rad = math.radians(30.0)
        dist = math.hypot(knob.x() - c3.x(), knob.y() - c3.y())
        target = QPointF(c3.x() + dist * math.sin(rad), c3.y() - dist * math.cos(rad))
        _send_mouse(QEvent.MouseButtonPress, knob)
        _send_mouse(QEvent.MouseMove, target)
        _send_mouse(QEvent.MouseButtonRelease, target)
        self.assertAlmostEqual(canvas.frames[0].rotation_deg, -30.0, delta=1.5)

    def test_orientation_d4_symmetry_with_base_flip_and_export(self) -> None:
        from epson_studio.frame_geometry import (
            compute_effective_flip_horizontal,
            compute_effective_rotation_deg,
            preview_base_rotation_deg,
        )

        raw_u8 = np.zeros((40, 60, 3), dtype=np.uint8)
        raw_u8[:20, :30] = (255, 0, 0)     # TL: Red
        raw_u8[:20, 30:] = (0, 255, 0)     # TR: Green
        raw_u8[20:, :30] = (0, 0, 255)     # BL: Blue
        raw_u8[20:, 30:] = (255, 255, 0)   # BR: Yellow

        def _sig(arr: np.ndarray):
            hh, ww = arr.shape[:2]
            pts = [(2, 2), (2, ww - 3), (hh - 3, 2), (hh - 3, ww - 3)]
            return tuple(tuple(int(c > 120) for c in arr[r, col]) for r, col in pts)

        for land in (True, False):
            for base_flip in (False, True):
                tab1 = apply_frame_orientation(
                    raw_u8,
                    rotation_deg=preview_base_rotation_deg(land),
                    flip_horizontal=base_flip,
                )
                for user_rot in (0, 90, 180, 270):
                    for user_flip in (False, True):
                        expected = apply_frame_orientation(
                            tab1,
                            rotation_deg=user_rot,
                            flip_horizontal=user_flip,
                        )
                        eff_rot = compute_effective_rotation_deg(user_rot, land, preview_flip_horizontal=base_flip)
                        eff_flip = compute_effective_flip_horizontal(user_flip, preview_flip_horizontal=base_flip)
                        actual = apply_frame_orientation(raw_u8, rotation_deg=eff_rot, flip_horizontal=eff_flip)
                        self.assertEqual(actual.shape, expected.shape)
                        self.assertEqual(_sig(actual), _sig(expected))

    def test_tpu2_wide_presets_and_labels(self) -> None:
        from epson_studio.esci2 import resolve_option_unit_optics
        from epson_studio.gui.holder_presets import boxes_fit_in_bed
        from epson_studio.gui.scan_controls_panel import FlatbedActionBarWidget

        expected_tpu1 = {
            "v700_35mm_12": 12,
            "v700_120_6x45": 4,
            "v700_120_6x6": 3,
            "v700_120_6x7": 3,
            "v700_120_6x9": 2,
            "v700_120_6x10": 2,
        }
        expected_tpu2 = {
            "v700_35mm_12": 24,
            "v700_120_6x45": 8,
            "v700_120_6x6": 6,
            "v700_120_6x7": 6,
            "v700_120_6x9": 4,
            "v700_120_6x10": 4,
        }
        for key, cnt in expected_tpu1.items():
            boxes = build_epson_holder_preset(key, 149.0, 246.0)
            self.assertEqual(len(boxes), cnt, f"TPU1 {key}")
            self.assertTrue(boxes_fit_in_bed(boxes, 149.0, 246.0))
        for key, cnt in expected_tpu2.items():
            boxes = build_epson_holder_preset(key, 203.2, 254.0)
            self.assertEqual(len(boxes), cnt, f"TPU2 {key}")
            self.assertTrue(boxes_fit_in_bed(boxes, 203.2, 254.0))

        bar = FlatbedActionBarWidget(on_preset=lambda _k: None)
        bar.apply_source_optics(resolve_option_unit_optics("tpu2"))
        self.assertEqual(bar.preset_buttons["v700_120_6x7"].text(), "6×7 ×6")
        self.assertEqual(bar.preset_buttons["v700_35mm_12"].text(), "35mm 24컷")
        bar.apply_source_optics(resolve_option_unit_optics("tpu"))
        self.assertEqual(bar.preset_buttons["v700_120_6x7"].text(), "120 6×7")
        self.assertEqual(bar.preset_buttons["v700_35mm_12"].text(), "35mm 12컷")

    def test_main_window_auto_fit_unscanned_and_qsettings_persistence(self) -> None:
        from epson_studio.models import ScanResult

        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "tpu2_ux.ini")
            s1 = QSettings(ini, QSettings.IniFormat)
            s1.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s1)
            try:
                # 1. Switch to TPU2, load 6x7 (6 cuts), enable flip_h and auto_fit_after_overview
                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu2"))
                self.assertFalse(win._btn_flip_h.isChecked())
                win._action_bar.preset_buttons["v700_120_6x7"].click()
                self.assertEqual(len(win._canvas.frames), 6)
                win._btn_flip_h.setChecked(True)
                self.assertTrue(win._canvas.is_flip_horizontal())
                self.assertTrue(win._develop_panel._preview_flip_horizontal)
                win._chk_auto_fit_after_overview.setChecked(True)

                # 2. Check unscanned-only button
                dummy_res = ScanResult(
                    rgb=np.zeros((16, 16), dtype=np.uint16), ir=None, dpi=300, bit_depth=16,
                    width_px=16, height_px=16, x_mm=0.0, y_mm=0.0, w_mm=56.0, h_mm=70.0,
                    tpu_mode=True, option_unit="tpu2",
                )
                win._scanned_frames[1] = dummy_res
                win._scanned_frames[2] = dummy_res
                win._frame_panel.btn_check_unscanned.click()
                self.assertEqual(
                    [f.enabled for f in win._canvas.frames],
                    [False, False, True, True, True, True],
                )
                self.assertEqual(
                    [win._frame_list.item(i).checkState() == Qt.Checked for i in range(6)],
                    [False, False, True, True, True, True],
                )

                # 3. Auto-fit fires automatically on overviewReady even while _is_busy=True
                bw, bh = 203.2, 254.0
                w_px, h_px = 600, 750
                img = np.full((h_px, w_px, 3), 2000, dtype=np.uint16)
                win._combo_film.setCurrentIndex(win._combo_film.findData("positive"))
                for b in win._canvas.frames:
                    c0 = int(round((b.x_mm + 2.0) / bw * w_px))
                    c1 = int(round((b.x_mm + b.w_mm - 2.0) / bw * w_px))
                    r0 = int(round((b.y_mm + 2.0) / bh * h_px))
                    r1 = int(round((b.y_mm + b.h_mm - 2.0) / bh * h_px))
                    img[r0:r1, c0:c1] = (34000, 32000, 30000)
                ov = ScanResult(
                    rgb=img, ir=None, dpi=150, bit_depth=16,
                    width_px=w_px, height_px=h_px, x_mm=0.0, y_mm=0.0, w_mm=bw, h_mm=bh,
                    tpu_mode=True, option_unit="tpu2",
                )
                win._is_busy = True
                try:
                    win._on_overview_ready(ov)
                finally:
                    win._is_busy = False
                self.assertIn("6개 대상 중 6개 프레임 경계 보정", win._lbl_prog.fullText())

                # 4. Switching source to TPU1 isolates flip_h & frames; switching back restores TPU2
                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu"))
                self.assertFalse(win._btn_flip_h.isChecked())
                self.assertFalse(win._canvas.is_flip_horizontal())
                win._combo_source.setCurrentIndex(win._combo_source.findData("tpu2"))
                self.assertTrue(win._btn_flip_h.isChecked())
                self.assertTrue(win._canvas.is_flip_horizontal())
                self.assertEqual(len(win._canvas.frames), 6)
            finally:
                win.close()
                s1.sync()
                QCoreApplication.processEvents()

            # 5. Reopen window from same QSettings INI -> restores TPU2, 6 cuts, flip_h=True, auto_fit_after=True
            s2 = QSettings(ini, QSettings.IniFormat)
            win2 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s2)
            try:
                self.assertEqual(win2._combo_source.currentData(), "tpu2")
                self.assertTrue(win2._btn_flip_h.isChecked())
                self.assertTrue(win2._canvas.is_flip_horizontal())
                self.assertTrue(win2._develop_panel._preview_flip_horizontal)
                self.assertTrue(win2._chk_auto_fit_after_overview.isChecked())
                self.assertEqual(len(win2._canvas.frames), 6)
                self.assertEqual(
                    [f.enabled for f in win2._canvas.frames],
                    [False, False, True, True, True, True],
                )
            finally:
                win2.close()
                QCoreApplication.processEvents()

    def test_batch_save_numbering_matches_user_frame_order_not_lamp_order(self) -> None:
        from epson_studio.gui.export_controls import ExportSettingsGroup

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "order.ini"), QSettings.IniFormat)
            eg = ExportSettingsGroup(tmpdir, settings=s)
            eg.spin_start.setValue(75)

            # Mirrored TPU2 layout: user frames F1..F6, lamp scans Y-ascending (F3, F2, F1, F6, F5, F4)
            eg.begin_batch(frame_indices=[1, 2, 3, 4, 5, 6])
            lamp_order = [3, 2, 1, 6, 5, 4]
            assigned = {}
            for fidx in lamp_order:
                eg.record_scanned(fidx)
                assigned[fidx] = eg.save_num_for(fidx)
            self.assertEqual(assigned, {1: 75, 2: 76, 3: 77, 4: 78, 5: 79, 6: 80})
            msg = eg.finish_batch()
            self.assertIsNotNone(msg)
            self.assertEqual(eg.spin_start.value(), 81)

            # Interrupted partial out-of-order scan (only F3 and F2 completed) advances past max assigned (77 -> 78)
            eg.spin_start.setValue(75)
            eg.begin_batch(frame_indices=[1, 2, 3, 4, 5, 6])
            eg.record_scanned(3)
            eg.record_scanned(2)
            self.assertEqual(eg.save_num_for(3), 77)
            self.assertEqual(eg.save_num_for(2), 76)
            eg.finish_batch()
            self.assertEqual(eg.spin_start.value(), 78)


class TestIrV4ScratchRestoration(unittest.TestCase):
    """Verify ported Coolscan IR v4 omnidirectional 2-scale ridge, halo, dynamic Telea, and v700_ir_mode."""

    @staticmethod
    def _make_clean_frame(
        w: int, h: int, base_rgb: tuple[int, int, int], base_ir: int
    ) -> tuple[np.ndarray, np.ndarray]:
        rgb = np.empty((h, w, 3), dtype=np.uint16)
        rgb[..., 0] = base_rgb[0]
        rgb[..., 1] = base_rgb[1]
        rgb[..., 2] = base_rgb[2]
        ir = np.full((h, w), base_ir, dtype=np.uint16)
        return rgb, ir

    def test_vertical_90deg_subtle_scratch_detected_and_restored(self) -> None:
        from epson_studio.processing import prepare_ir_analysis, restore_from_ir_analysis

        base_rgb = (44000, 36000, 28000)
        rgb, ir = self._make_clean_frame(160, 160, base_rgb, 56000)
        ir[30:130, 79:81] = 50800
        rgb[30:130, 79:81] = (35000, 28500, 22000)

        analysis = prepare_ir_analysis(rgb, ir, dpi=4000, film_type="color_negative")
        self.assertIsNone(analysis["skip_reason"])
        self.assertEqual(analysis["meta"].get("ir_version"), "v4")

        pt_seed_thr = 0.1185 - 0.070 * 0.65
        self.assertLess(float(np.max(analysis["det_pt"][30:130, 79:81])), pt_seed_thr)

        cleaned, mask, _state = restore_from_ir_analysis(rgb, analysis, sensitivity=0.65, reconstruct_rgb=True)
        self.assertIsNotNone(mask)
        assert mask is not None
        self.assertGreaterEqual(int(np.count_nonzero(mask[30:130, 79:81] > 0)), int(200 * 0.75))

        base_arr = np.array(base_rgb, dtype=np.int64)[None, None, :]
        err_before = int(np.sum(np.abs(rgb[30:130, 79:81].astype(np.int64) - base_arr)))
        err_after = int(np.sum(np.abs(cleaned[30:130, 79:81].astype(np.int64) - base_arr)))
        self.assertLess(err_after, err_before // 3)
        self.assertTrue(np.array_equal(cleaned[mask == 0], rgb[mask == 0]))

    def test_diagonal_45deg_subtle_scratch_detected_and_restored(self) -> None:
        from epson_studio.processing import prepare_ir_analysis, restore_from_ir_analysis

        base_rgb = (44000, 36000, 28000)
        rgb, ir = self._make_clean_frame(180, 180, base_rgb, 56000)
        coords = []
        for t in range(40, 140):
            for dx in (0, 1):
                ir[t, t + dx] = 50800
                rgb[t, t + dx] = (35000, 28500, 22000)
                coords.append((t, t + dx))

        analysis = prepare_ir_analysis(rgb, ir, dpi=4000, film_type="color_negative")
        self.assertIsNone(analysis["skip_reason"])
        cleaned, mask, _state = restore_from_ir_analysis(rgb, analysis, sensitivity=0.65, reconstruct_rgb=True)
        self.assertIsNotNone(mask)
        assert mask is not None
        hits = sum(1 for y, x in coords if mask[y, x] > 0)
        self.assertGreaterEqual(hits, int(len(coords) * 0.70))
        self.assertTrue(np.array_equal(cleaned[mask == 0], rgb[mask == 0]))

    def test_refraction_halo_included_into_core_and_defect_masks(self) -> None:
        from epson_studio.processing import prepare_ir_analysis, restore_from_ir_analysis

        base_rgb = (42000, 35000, 29000)
        rgb, ir = self._make_clean_frame(180, 180, base_rgb, 45000)
        ir[90:92, 45:135] = 39500
        rgb[90:92, 45:135] = (30000, 25000, 20000)
        halo_rows = [87, 88, 89, 92, 93, 94]
        for y in halo_rows:
            ir[y, 45:135] = 48900
            rgb[y, 45:135] = (52000, 45000, 37000)

        analysis = prepare_ir_analysis(rgb, ir, dpi=4000, film_type="positive")
        self.assertIsNone(analysis["skip_reason"])
        cleaned, mask, state = restore_from_ir_analysis(rgb, analysis, sensitivity=0.65, reconstruct_rgb=True)
        core = state.get("core_mask")
        self.assertIsNotNone(mask)
        self.assertIsNotNone(core)
        assert mask is not None and core is not None
        outer_hits = int(np.count_nonzero((core[[87, 94], 45:135] > 0) & (mask[[87, 94], 45:135] > 0)))
        self.assertGreaterEqual(outer_hits, int(2 * 90 * 0.80))

        base_arr = np.array(base_rgb, dtype=np.int64)[None, None, :]
        err_before = int(np.sum(np.abs(rgb[halo_rows, 45:135].astype(np.int64) - base_arr)))
        err_after = int(np.sum(np.abs(cleaned[halo_rows, 45:135].astype(np.int64) - base_arr)))
        self.assertLess(err_after, err_before // 3)
        self.assertTrue(np.array_equal(cleaned[mask == 0], rgb[mask == 0]))

    def test_ds2_nonsquare_omnidirectional_and_wide_ridge(self) -> None:
        from epson_studio.processing import _compute_oriented_ridge_map

        h, w = 1000, 1040
        res_d = np.zeros((h, w), dtype=np.float32)
        valid = np.ones((h, w), dtype=bool)
        damp = np.ones((h, w), dtype=np.float32)

        res_d[200:600, 260:264] = 0.045  # vertical fine
        res_d[180:520, 820:828] = 0.055  # vertical wide (8px)
        for t in range(240):
            res_d[300 + t, 500 + t : 503 + t] = 0.045  # 45 deg diagonal

        ridge, meta = _compute_oriented_ridge_map(res_d, valid, damp, dpi=4000)
        self.assertEqual(meta["ir_version"], "v4")
        self.assertEqual(meta["ds"], 2)
        self.assertGreater(float(ridge[400, 261]), 0.025)
        self.assertGreater(float(ridge[350, 824]), 0.020)
        self.assertGreater(float(ridge[420, 621]), 0.0144)
        self.assertLess(abs(float(ridge[100, 100])), 0.002)

    def test_v700_near_saturated_mode_vertical_and_diagonal_scratch(self) -> None:
        from epson_studio.processing import prepare_ir_analysis, restore_from_ir_analysis

        base_rgb = (38000, 22000, 15000)
        rgb, ir = self._make_clean_frame(240, 240, base_rgb, 65500)
        ir[:12, :] = 100  # soft holder border
        ir[:, :12] = 100
        # Subtle vertical scratch inside near-saturated V700 IR (0.042 log10 drop)
        ir[60:180, 100:102] = 59400
        rgb[60:180, 100:102] = (30000, 17500, 12000)
        # Subtle diagonal scratch
        for t in range(60):
            ir[90 + t, 140 + t : 142 + t] = 59400
            rgb[90 + t, 140 + t : 142 + t] = (30000, 17500, 12000)

        analysis = prepare_ir_analysis(rgb, ir, dpi=1200, film_type="color_negative")
        self.assertIsNone(analysis["skip_reason"])
        self.assertEqual(analysis["meta"].get("ir_version"), "v4")
        self.assertTrue(analysis["meta"].get("v700_ir_mode"))
        cleaned, mask, state = restore_from_ir_analysis(rgb, analysis, sensitivity=0.55, reconstruct_rgb=True)
        self.assertIsNotNone(mask)
        assert mask is not None
        self.assertTrue(state.get("diag", {}).get("v700_ir_mode"))
        self.assertEqual(int(np.count_nonzero(mask[:20, :])), 0)
        self.assertGreaterEqual(int(np.count_nonzero(mask[60:180, 100:102] > 0)), 180)
        diag_hits = sum(1 for t in range(60) if mask[90 + t, 140 + t] > 0 or mask[90 + t, 141 + t] > 0)
        self.assertGreaterEqual(diag_hits, 42)
        self.assertTrue(np.array_equal(cleaned[mask == 0], rgb[mask == 0]))


if __name__ == "__main__":
    unittest.main()
