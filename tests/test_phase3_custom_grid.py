# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 3 unit & headless GUI tests: custom grid generator, overflow handling, and D4 orientation."""
from __future__ import annotations

import os
import tempfile
import unittest

from PyQt5.QtCore import QCoreApplication, QSettings
from PyQt5.QtWidgets import QApplication

from epson_studio.custom_grid import build_custom_grid_boxes, get_film_grid_preset
from epson_studio.frame_geometry import (
    MIN_FRAME_SIZE_MM,
    validate_rotated_frame_scan_window,
    validate_scan_window_mm,
)
from epson_studio.gui.custom_grid_dialog import CustomGridDialog
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.i18n import get_language, set_language
from epson_studio.view_transform import VALID_VIEW_ROTATIONS, bed_box_to_disp_mm

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _boxes_overlap(boxes) -> bool:
    for i in range(len(boxes)):
        a = boxes[i]
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            ov_x = min(a.x_mm + a.w_mm, b.x_mm + b.w_mm) - max(a.x_mm, b.x_mm)
            ov_y = min(a.y_mm + a.h_mm, b.y_mm + b.h_mm) - max(a.y_mm, b.y_mm)
            if ov_x > 0.05 and ov_y > 0.05:
                return True
    return False


class TestPhase3CustomGrid(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_qapp()
        prev = get_language()
        set_language("ko", notify=False)
        self.addCleanup(set_language, prev, notify=False)

    def test_standard_grid_combinations_valid_and_non_overlapping(self) -> None:
        combos = (
            ("tpu", 149.86, 246.38, "35mm", 6, 2, 270),
            ("tpu2", 203.2, 254.0, "35mm", 6, 4, 270),
            ("tpu2", 203.2, 254.0, "120_6x6", 3, 2, 270),
            ("tpu", 149.86, 246.38, "120_6x6", 2, 3, 0),
            ("tpu", 149.86, 246.38, "4x5", 1, 2, 0),
        )
        for opt, bw, bh, pkey, cols, rows, vrot in combos:
            p = get_film_grid_preset(pkey)
            plan = build_custom_grid_boxes(
                cols=cols,
                rows=rows,
                frame_w_mm=p.frame_w_mm,
                frame_h_mm=p.frame_h_mm,
                gap_x_mm=p.gap_x_mm,
                gap_y_mm=p.gap_y_mm,
                bed_w_mm=bw,
                bed_h_mm=bh,
                view_rotation_deg=vrot,
                option_unit=opt,
            )
            self.assertEqual(len(plan.boxes), cols * rows)
            self.assertFalse(_boxes_overlap(plan.boxes), f"overlap in {opt}/{pkey} {cols}x{rows}")
            for b in plan.boxes:
                validate_scan_window_mm(b.x_mm, b.y_mm, b.w_mm, b.h_mm, bw, bh, option_unit=opt)
                validate_rotated_frame_scan_window(b, bw, bh, 300, option_unit=opt)

    def test_overflow_auto_fit_and_clip_outside(self) -> None:
        bw, bh = 149.86, 246.38
        # 4x6 of 56x56mm is way too large for TPU1
        plan_fit = build_custom_grid_boxes(
            cols=4,
            rows=6,
            frame_w_mm=56.0,
            frame_h_mm=56.0,
            gap_x_mm=6.0,
            gap_y_mm=6.0,
            bed_w_mm=bw,
            bed_h_mm=bh,
            view_rotation_deg=270,
            option_unit="tpu",
            overflow_mode="auto_fit",
        )
        self.assertTrue(plan_fit.overflowed)
        self.assertEqual(len(plan_fit.boxes), 24)
        self.assertFalse(_boxes_overlap(plan_fit.boxes))
        for b in plan_fit.boxes:
            self.assertGreaterEqual(b.w_mm, MIN_FRAME_SIZE_MM)
            self.assertGreaterEqual(b.h_mm, MIN_FRAME_SIZE_MM)
            validate_scan_window_mm(b.x_mm, b.y_mm, b.w_mm, b.h_mm, bw, bh, option_unit="tpu")

        plan_clip = build_custom_grid_boxes(
            cols=4,
            rows=6,
            frame_w_mm=56.0,
            frame_h_mm=56.0,
            gap_x_mm=6.0,
            gap_y_mm=6.0,
            bed_w_mm=bw,
            bed_h_mm=bh,
            view_rotation_deg=270,
            option_unit="tpu",
            overflow_mode="clip_outside",
        )
        self.assertTrue(plan_clip.overflowed)
        self.assertGreater(plan_clip.dropped_count, 0)
        self.assertLess(len(plan_clip.boxes), 24)
        for b in plan_clip.boxes:
            self.assertAlmostEqual(b.w_mm, 56.0, places=1)
            self.assertAlmostEqual(b.h_mm, 56.0, places=1)
            validate_scan_window_mm(b.x_mm, b.y_mm, b.w_mm, b.h_mm, bw, bh, option_unit="tpu")

    def test_d4_8state_orientation_dimensions_and_reading_order(self) -> None:
        bw, bh = 203.2, 254.0
        for rot in VALID_VIEW_ROTATIONS:
            for flip_h in (False, True):
                plan = build_custom_grid_boxes(
                    cols=3,
                    rows=2,
                    frame_w_mm=36.0,
                    frame_h_mm=24.0,
                    gap_x_mm=4.0,
                    gap_y_mm=6.0,
                    bed_w_mm=bw,
                    bed_h_mm=bh,
                    view_rotation_deg=rot,
                    flip_horizontal=flip_h,
                    option_unit="tpu2",
                    order_by_view=True,
                )
                self.assertEqual([b.index for b in plan.boxes], [1, 2, 3, 4, 5, 6])
                disp_centers = []
                for b in plan.boxes:
                    u0, v0, du, dv = bed_box_to_disp_mm(b.x_mm, b.y_mm, b.w_mm, b.h_mm, bw, bh, rot, flip_h)
                    self.assertAlmostEqual(du, 36.0, delta=0.1)
                    self.assertAlmostEqual(dv, 24.0, delta=0.1)
                    disp_centers.append((round(v0 + dv * 0.5, 1), round(u0 + du * 0.5, 1)))
                self.assertEqual(disp_centers, sorted(disp_centers))

    def test_custom_grid_dialog_settings_persistence_and_main_window_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "grid.ini")
            s = QSettings(ini, QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            dlg = CustomGridDialog(
                bed_w_mm=203.2,
                bed_h_mm=254.0,
                view_rotation_deg=270,
                flip_horizontal=False,
                option_unit="tpu2",
                settings=s,
            )
            dlg.combo_preset.setCurrentIndex(dlg.combo_preset.findData("120_6x6"))
            dlg.btn_swap_wh.click()
            dlg.spin_cols.setValue(3)
            dlg.spin_rows.setValue(2)
            self.assertIn("6컷", dlg.lbl_total.text())

            # Trigger overflow warning
            dlg.spin_cols.setValue(6)
            self.assertIn("초과", dlg.lbl_fit_status.text())
            dlg.spin_cols.setValue(3)

            dlg._on_generate_clicked()
            self.assertIsNotNone(dlg.generated_plan)
            assert dlg.generated_plan is not None
            self.assertEqual(len(dlg.generated_plan.boxes), 6)
            s.sync()

            # Reopen dialog and confirm saved values restored
            dlg2 = CustomGridDialog(
                bed_w_mm=203.2,
                bed_h_mm=254.0,
                view_rotation_deg=270,
                flip_horizontal=False,
                option_unit="tpu2",
                settings=s,
            )
            self.assertEqual(dlg2.combo_preset.currentData(), "120_6x6")
            self.assertEqual(dlg2.spin_cols.value(), 3)
            self.assertEqual(dlg2.spin_rows.value(), 2)

            # Verify generated frames persist in MainWindow QSettings cache
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win._canvas.set_frames(dlg.generated_plan.boxes, select_idx=0)
                self.assertEqual(len(win._canvas.frames), 6)
            finally:
                win.close()
                s.sync()
                QCoreApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
