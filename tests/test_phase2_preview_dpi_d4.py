# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 2 unit & headless GUI tests: preview DPI (150/300/600), D4 8-way rotate/flip, and renumbering."""
from __future__ import annotations

import os
import tempfile
import unittest

import numpy as np
from PyQt5.QtCore import QCoreApplication, QPointF, QSettings, Qt
from PyQt5.QtGui import QImage, QMouseEvent
from PyQt5.QtWidgets import QApplication

from epson_studio.frame_autofit import auto_fit_frame_box
from epson_studio.frame_geometry import compute_rotated_resize_box
from epson_studio.gui.flatbed_canvas import FlatbedCanvasWidget
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.gui.scan_controls_panel import build_overview_display_raw
from epson_studio.models import FrameBox, ScanResult
from epson_studio.processing import apply_frame_orientation
from epson_studio.simulator import SimulatedEpsonScanner
from epson_studio.view_transform import (
    VALID_VIEW_ROTATIONS,
    apply_view_action,
    bed_point_to_disp_mm,
    disp_point_to_bed_mm,
    renumber_frames_by_view,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _make_quadrant_marker_u8() -> np.ndarray:
    img = np.zeros((40, 60, 3), dtype=np.uint8)
    img[:20, :30] = (255, 0, 0)     # TL: Red
    img[:20, 30:] = (0, 255, 0)     # TR: Green
    img[20:, :30] = (0, 0, 255)     # BL: Blue
    img[20:, 30:] = (255, 255, 0)   # BR: Yellow
    return img


def _corner_sig(arr: np.ndarray) -> tuple[tuple[int, int, int], ...]:
    h, w = arr.shape[:2]
    pts = [(2, 2), (2, w - 3), (h - 3, 2), (h - 3, w - 3)]
    return tuple(tuple(int(c > 120) for c in arr[r, col]) for r, col in pts)


class TestPhase2PreviewDpiD4(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_qapp()

    def test_d4_8state_point_canvas_and_action_composition(self) -> None:
        bw, bh = 149.0, 246.0
        canvas = FlatbedCanvasWidget()
        canvas.resize(640, 640)
        box = FrameBox(1, 22.5, 48.0, 24.0, 36.0, True, 0.0)
        marker = _make_quadrant_marker_u8()

        for rot in VALID_VIEW_ROTATIONS:
            for flip_h in (False, True):
                # 1. Pure point roundtrip (< 1e-6)
                for px, py in ((0.0, 0.0), (22.5, 48.0), (149.0, 246.0), (77.3, 189.7)):
                    u, v = bed_point_to_disp_mm(px, py, bw, bh, rot, flip_h)
                    rx, ry = disp_point_to_bed_mm(u, v, bw, bh, rot, flip_h)
                    self.assertAlmostEqual(rx, px, places=6)
                    self.assertAlmostEqual(ry, py, places=6)

                # 2. Canvas _box_to_rect <-> _px_to_mm roundtrip
                canvas.set_view_orientation(rot, flip_h)
                bed = canvas._bed_rect()
                rect = canvas._box_to_rect(box, bed)
                c1 = canvas._px_to_mm(rect.topLeft(), bed)
                c2 = canvas._px_to_mm(rect.bottomRight(), bed)
                self.assertAlmostEqual(min(c1.x(), c2.x()), box.x_mm, places=3)
                self.assertAlmostEqual(max(c1.x(), c2.x()), box.x_mm + box.w_mm, places=3)
                self.assertAlmostEqual(min(c1.y(), c2.y()), box.y_mm, places=3)
                self.assertAlmostEqual(max(c1.y(), c2.y()), box.y_mm + box.h_mm, places=3)

                # 3. 4 view actions match direct screen-space pixel transforms
                cur = apply_frame_orientation(marker, rotation_deg=rot, flip_horizontal=flip_h)
                for act, expected_img in (
                    ("rot_cw", np.rot90(cur, k=3)),
                    ("rot_ccw", np.rot90(cur, k=1)),
                    ("flip_h", np.fliplr(cur)),
                    ("flip_v", np.flipud(cur)),
                ):
                    nr, nf = apply_view_action(rot, flip_h, act)
                    actual_img = apply_frame_orientation(marker, rotation_deg=nr, flip_horizontal=nf)
                    self.assertEqual(actual_img.shape, expected_img.shape)
                    self.assertEqual(_corner_sig(actual_img), _corner_sig(expected_img))

    def test_d4_drag_move_and_resize_consistency(self) -> None:
        bw, bh = 149.0, 246.0
        for rot in (90, 180):
            for flip_h in (False, True):
                canvas = FlatbedCanvasWidget()
                canvas.resize(600, 600)
                canvas.set_view_orientation(rot, flip_h)
                orig = FrameBox(1, 50.0, 90.0, 24.0, 36.0, True, 0.0)
                canvas.set_frames([orig], select_idx=0)
                bed = canvas._bed_rect()
                r0 = canvas._box_to_rect(orig, bed)

                # Drag right + down on screen by (+18, +14) px
                p0 = r0.center()
                p1 = QPointF(p0.x() + 18.0, p0.y() + 14.0)
                canvas.mousePressEvent(QMouseEvent(QMouseEvent.MouseButtonPress, p0, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
                canvas.mouseMoveEvent(QMouseEvent(QMouseEvent.MouseMove, p1, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
                canvas.mouseReleaseEvent(QMouseEvent(QMouseEvent.MouseButtonRelease, p1, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
                r1 = canvas._box_to_rect(canvas.frames[0], bed)
                self.assertGreater(r1.center().x(), r0.center().x())
                self.assertGreater(r1.center().y(), r0.center().y())

            # Pure resize helper check (axis-aligned + tilted 15 deg)
            ax_box = FrameBox(1, 50.0, 90.0, 24.0, 36.0, True, 0.0)
            nx, ny, nw, nh = compute_rotated_resize_box(ax_box, "right", 5.0, 0.0, rot in (90, 270), bw, bh, view_rotation_deg=rot)
            if rot == 90:
                self.assertAlmostEqual(nh, 41.0, places=2)
                self.assertAlmostEqual(nw, 24.0, places=2)
            else:
                self.assertAlmostEqual(nw, 29.0, places=2)
                self.assertAlmostEqual(nh, 36.0, places=2)
            self.assertGreaterEqual(nx, 0.0)
            self.assertGreaterEqual(ny, 0.0)

            tilted = FrameBox(2, 50.0, 90.0, 24.0, 36.0, True, 15.0)
            tx, ty, tw, th = compute_rotated_resize_box(tilted, "right", 4.0, 0.0, rot in (90, 270), bw, bh, view_rotation_deg=rot)
            self.assertGreater(tw * th, tilted.w_mm * tilted.h_mm)
            self.assertGreaterEqual(tx, 0.0)
            self.assertGreaterEqual(ty, 0.0)

    def test_frame_numbers_preserved_explicit_renumber_and_right_click_toggle(self) -> None:
        bw, bh = 149.0, 246.0
        frames = [
            FrameBox(10, 20.0, 20.0, 24.0, 36.0, True),
            FrameBox(20, 80.0, 20.0, 24.0, 36.0, True),
            FrameBox(30, 20.0, 120.0, 24.0, 36.0, True),
            FrameBox(40, 80.0, 120.0, 24.0, 36.0, True),
        ]
        # Renumbering in 180° flips both reading axes -> F40 becomes F1, F10 becomes F4
        renum_180, mapping = renumber_frames_by_view(frames, bw, bh, 180, False)
        self.assertEqual([b.index for b in renum_180], [1, 2, 3, 4])
        self.assertEqual(mapping[40], 1)
        self.assertEqual(mapping[30], 2)
        self.assertEqual(mapping[20], 3)
        self.assertEqual(mapping[10], 4)

        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "renum.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win._canvas.set_frames(list(frames), select_idx=0)
                orig_ids = [f.index for f in win._canvas.frames]
                for btn in (
                    win._action_bar.btn_rot_ccw,
                    win._action_bar.btn_rot_cw,
                    win._action_bar.btn_flip_h,
                    win._action_bar.btn_flip_v,
                ):
                    btn.click()
                    self.assertEqual([f.index for f in win._canvas.frames], orig_ids)

                # Right-click on a frame still toggles enabled (no regression)
                bed = win._canvas._bed_rect()
                target_pt = win._canvas._box_to_rect(win._canvas.frames[0], bed).center()
                win._canvas.mousePressEvent(
                    QMouseEvent(QMouseEvent.MouseButtonPress, target_pt, Qt.RightButton, Qt.RightButton, Qt.NoModifier)
                )
                self.assertFalse(win._canvas.frames[0].enabled)

                # Explicit renumber via FrameListPanelWidget button
                win._frame_panel.btn_renumber.click()
                self.assertEqual([f.index for f in win._canvas.frames], [1, 2, 3, 4])
            finally:
                win.close()
                QCoreApplication.processEvents()

    def test_preview_dpi_persistence_autofit_scale_and_600dpi_proxy(self) -> None:
        # 1. Proxy caps oversized 600 DPI array while preserving 150 DPI untouched
        small_res = ScanResult(
            rgb=np.zeros((1450, 880, 3), dtype=np.uint16), ir=None, dpi=150, bit_depth=16,
            width_px=880, height_px=1450, x_mm=0.0, y_mm=0.0, w_mm=149.0, h_mm=246.0,
        )
        self.assertIs(build_overview_display_raw(small_res, max_dim=2400), small_res.rgb)

        big_res = ScanResult(
            rgb=np.zeros((4200, 3000, 3), dtype=np.uint16), ir=None, dpi=600, bit_depth=16,
            width_px=3000, height_px=4200, x_mm=0.0, y_mm=0.0, w_mm=149.0, h_mm=246.0,
        )
        prox = build_overview_display_raw(big_res, max_dim=2400)
        self.assertIsNotNone(prox)
        assert prox is not None
        self.assertLessEqual(max(prox.shape[:2]), 2400)
        self.assertEqual(big_res.rgb.shape[:2], (4200, 3000))

        # 2. Auto Fit converges to identical physical mm coordinates across 150/300/600 DPI
        sim = SimulatedEpsonScanner()
        bw, bh = sim.area_bounds_mm("tpu")
        probe_box = FrameBox(1, 23.0, 9.0, 26.0, 38.0, True)
        fitted_boxes: list[FrameBox] = []
        for dpi in (150, 300, 600):
            ov = sim.scan_overview(dpi=dpi, film_type="color_negative", option_unit="tpu")
            res = auto_fit_frame_box(ov.rgb, probe_box, bw, bh, film_type="color_negative", inset_mm=0.4)
            fitted_boxes.append(res.box)
        base = fitted_boxes[0]
        for other in fitted_boxes[1:]:
            self.assertAlmostEqual(base.x_mm, other.x_mm, delta=0.8)
            self.assertAlmostEqual(base.y_mm, other.y_mm, delta=0.8)
            self.assertAlmostEqual(base.w_mm, other.w_mm, delta=0.8)
            self.assertAlmostEqual(base.h_mm, other.h_mm, delta=0.8)

        # 3. overview_dpi persists across window reopen
        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "ov_dpi.ini")
            s1 = QSettings(ini, QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s1)
            try:
                idx = win._combo_overview_dpi.findData(300)
                win._combo_overview_dpi.setCurrentIndex(idx)
                win._set_view_orientation(90, True, save=True)
            finally:
                win.close()
                s1.sync()
                QCoreApplication.processEvents()

            s2 = QSettings(ini, QSettings.IniFormat)
            win2 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s2)
            try:
                self.assertEqual(win2._combo_overview_dpi.currentData(), 300)
                self.assertEqual(win2._canvas.view_rotation_deg(), 90)
                self.assertTrue(win2._canvas.is_flip_horizontal())
            finally:
                win2.close()
                QCoreApplication.processEvents()

    def test_tab1_tab2_orientation_parity_all_d4_states(self) -> None:
        raw_u8 = _make_quadrant_marker_u8()
        raw_u16 = (raw_u8.astype(np.uint16) << 8)
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "parity.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                res = ScanResult(raw_u16, None, 300, 16, raw_u8.shape[1], raw_u8.shape[0], 10.0, 10.0, 24.0, 36.0)
                win._develop_panel.set_frame_result(1, res)
                win._canvas.set_bed_image(raw_u8, 149.0, 246.0)

                for rot in VALID_VIEW_ROTATIONS:
                    for flip_h in (False, True):
                        win._set_view_orientation(rot, flip_h, save=False)
                        assert win._canvas._pixmap is not None
                        qimg = win._canvas._pixmap.toImage().convertToFormat(QImage.Format_RGB888)
                        ptr = qimg.bits()
                        ptr.setsize(qimg.byteCount())
                        tab1_disp = np.frombuffer(ptr, dtype=np.uint8).reshape((qimg.height(), qimg.width(), 3)).copy()

                        eff = win._develop_panel.effective_params(1)
                        tab2_disp = apply_frame_orientation(
                            raw_u8,
                            rotation_deg=eff.rotation_deg,
                            flip_horizontal=eff.flip_horizontal,
                        )
                        self.assertEqual(tab1_disp.shape, tab2_disp.shape)
                        self.assertEqual(_corner_sig(tab1_disp), _corner_sig(tab2_disp))
            finally:
                win.close()
                QCoreApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
