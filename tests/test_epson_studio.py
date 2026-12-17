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
    build_fs_scan_params,
    mm_to_epson_px,
    parse_fs_identity,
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
from epson_studio.simulator import SimulatedEpsonScanner


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestEpsonStudioCore(unittest.TestCase):
    def test_esci2_encoding_and_unpacking(self) -> None:
        self.assertEqual(mm_to_epson_px(25.4, 2400), 2400)
        blk = build_fs_scan_params(100, 200, 1200, 1800, 2400, bit_depth=16, color_mode="rgb", linear_gamma=True)
        self.assertEqual(len(blk), 64)
        self.assertEqual(struct.unpack_from("<IIIIII", blk, 0), (2400, 2400, 100, 200, 1200, 1800))
        self.assertEqual(blk[24], 0x13)
        self.assertEqual(blk[25], 16)
        self.assertEqual(blk[28], 0x03)

        raw_id = bytearray(80)
        raw_id[0:2] = b"FS"
        raw_id[3] = 0x03
        struct.pack_into("<I", raw_id, 4, 6400)
        raw_id[46:61] = b"Perfection V700"
        ident = parse_fs_identity(bytes(raw_id))
        self.assertEqual(ident.optical_dpi, 6400)
        self.assertTrue(ident.has_tpu and ident.has_ir)

        st = parse_fs_status(bytes([0x00, 0x01, 0x01]))
        self.assertTrue(st.tpu_installed and not st.fatal_error)

        rgb_src = np.arange(12, dtype="<u2").reshape((2, 2, 3))
        np.testing.assert_array_equal(unpack_epson_16bit_rgb(rgb_src.tobytes(), 2, 2), rgb_src)
        ir_src = np.arange(4, dtype="<u2").reshape((2, 2))
        np.testing.assert_array_equal(unpack_epson_16bit_ir(ir_src.tobytes(), 2, 2), ir_src)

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
