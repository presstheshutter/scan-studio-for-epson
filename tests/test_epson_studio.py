# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit & headless GUI tests for Scan Studio for Epson."""
from __future__ import annotations

import os
import struct
import tempfile
import threading
import unittest

import numpy as np
from PyQt5.QtCore import QCoreApplication, QSettings
from PyQt5.QtWidgets import QApplication

from epson_studio.esci2 import (
    ACK,
    CMD_FS_SCAN,
    CMD_FS_SET_PARAMS,
    CMD_FS_STATUS,
    STX,
    build_fs_scan_params,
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
from epson_studio.processing import RenderParams, develop_film_frame, prepare_linear_raw_frame
from epson_studio.scanner import EpsonScanner
from epson_studio.simulator import SimulatedEpsonScanner
from epson_studio.transport import EpsonDeviceSummary, EpsonTransport


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestEpsonStudioCore(unittest.TestCase):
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
        self.assertEqual(blk[37], 0x01)

        blk_pos = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="tpu", film_type="positive")
        self.assertEqual(blk_pos[26], 0x01)
        self.assertEqual(blk_pos[37], 0x00)

        blk_fb = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="flatbed")
        self.assertEqual(blk_fb[26], 0x00)

        blk_tpu2 = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="rgb", option_unit="tpu2")
        self.assertEqual(blk_tpu2[26], 0x05)

        blk_ir = build_fs_scan_params(0, 0, 100, 100, 300, color_mode="ir", option_unit="tpu")
        self.assertEqual(blk_ir[24], 0x10)
        self.assertEqual(blk_ir[26], 0x03)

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


class TestEpsonStudioGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def test_canvas_presets_and_focus_dialog(self) -> None:
        canvas = FlatbedCanvasWidget()
        boxes = build_epson_holder_preset("v700_35mm_12")
        self.assertEqual(len(boxes), 12)
        canvas.set_frames(boxes, select_idx=0)
        self.assertFalse(canvas.grab().isNull())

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


if __name__ == "__main__":
    unittest.main()
