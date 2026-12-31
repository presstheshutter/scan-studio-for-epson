# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 1 unit & headless GUI tests: unified anchor zoom, QSettings cache, and 2.0 mm min frame size."""
from __future__ import annotations

import os
import tempfile
import unittest

import numpy as np
from PyQt5.QtCore import QCoreApplication, QPoint, QPointF, QSettings, Qt
from PyQt5.QtGui import QMouseEvent, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QApplication, QScrollArea

from epson_studio.frame_autofit import auto_fit_frame_box
from epson_studio.frame_geometry import (
    MIN_FRAME_SIZE_MM,
    MIN_SCAN_WINDOW_PX,
    ScanCoordinateError,
    validate_rotated_frame_scan_window,
)
from epson_studio.gui.flatbed_canvas import FlatbedCanvasWidget
from epson_studio.gui.holder_presets import deserialize_frame_boxes, serialize_frame_boxes
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.gui.preview_view import DevelopPreviewCanvas
from epson_studio.gui.session_settings import load_flatbed_session_settings
from epson_studio.models import FrameBox

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class TestPhase1ZoomCacheMinSize(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_qapp()

    def test_tab1_anchor_zoom_inside_outside_and_plain_wheel(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.resize(600, 420)
        canvas = FlatbedCanvasWidget()
        scroll.setWidget(canvas)
        scroll.show()
        QCoreApplication.processEvents()

        # Inside-viewport anchor via zoom_at
        anchor_vp = QPointF(260.0, 210.0)
        hbar = scroll.horizontalScrollBar()
        vbar = scroll.verticalScrollBar()
        old_bed = canvas._bed_rect()
        old_cx = anchor_vp.x() + float(hbar.value())
        old_cy = anchor_vp.y() + float(vbar.value())
        u_before = (old_cx - old_bed.left()) / max(1.0, old_bed.width())
        v_before = (old_cy - old_bed.top()) / max(1.0, old_bed.height())

        canvas.zoom_at(2.0, anchor_viewport_pos=anchor_vp)
        QCoreApplication.processEvents()
        new_bed = canvas._bed_rect()
        new_cx = anchor_vp.x() + float(hbar.value())
        new_cy = anchor_vp.y() + float(vbar.value())
        u_after = (new_cx - new_bed.left()) / max(1.0, new_bed.width())
        v_after = (new_cy - new_bed.top()) / max(1.0, new_bed.height())

        self.assertAlmostEqual(canvas.zoom_level(), 2.0, places=3)
        self.assertAlmostEqual(u_before, u_after, delta=0.015)
        self.assertAlmostEqual(v_before, v_after, delta=0.015)

        # Ctrl+wheel zooms around pointer
        ev_ctrl = QWheelEvent(
            QPoint(300, 200),
            QPoint(300, 200),
            QPoint(0, 0),
            QPoint(0, 120),
            120,
            Qt.Vertical,
            Qt.NoButton,
            Qt.ControlModifier,
        )
        canvas.wheelEvent(ev_ctrl)
        self.assertTrue(ev_ctrl.isAccepted())
        self.assertGreater(canvas.zoom_level(), 2.0)

        # Plain wheel (no Ctrl) does NOT change zoom
        z_before_plain = canvas.zoom_level()
        ev_plain = QWheelEvent(
            QPoint(300, 200),
            QPoint(300, 200),
            QPoint(0, 0),
            QPoint(0, 120),
            120,
            Qt.Vertical,
            Qt.NoButton,
            Qt.NoModifier,
        )
        canvas.wheelEvent(ev_plain)
        self.assertAlmostEqual(canvas.zoom_level(), z_before_plain, places=4)

        # Outside-viewport anchor (None or negative coords): top-left (0, 0) stays anchored
        canvas.zoom_at(1.0)
        QCoreApplication.processEvents()
        bed_1x = canvas._bed_rect()
        tl_before_x = bed_1x.left() - float(hbar.value())
        tl_before_y = bed_1x.top() - float(vbar.value())

        canvas.zoom_at(2.5, anchor_viewport_pos=QPointF(-50.0, -50.0))
        QCoreApplication.processEvents()
        bed_25x = canvas._bed_rect()
        tl_after_x = bed_25x.left() - float(hbar.value())
        tl_after_y = bed_25x.top() - float(vbar.value())
        self.assertAlmostEqual(tl_before_x, tl_after_x, delta=2.0)
        self.assertAlmostEqual(tl_before_y, tl_after_y, delta=2.0)
        scroll.close()

    def test_tab2_anchor_zoom_inside_outside_and_wheel_compat(self) -> None:
        pv = DevelopPreviewCanvas()
        pv.resize(500, 400)
        pv.set_pixmap(QPixmap(1000, 800))

        # Inside-canvas anchor keeps normalized image point fixed
        anchor = QPointF(180.0, 140.0)
        old_r = pv._image_rect()
        u_before = (anchor.x() - old_r.left()) / max(1.0, old_r.width())
        v_before = (anchor.y() - old_r.top()) / max(1.0, old_r.height())

        pv.zoom_at(2.0, anchor_viewport_pos=anchor)
        new_r = pv._image_rect()
        u_after = (anchor.x() - new_r.left()) / max(1.0, new_r.width())
        v_after = (anchor.y() - new_r.top()) / max(1.0, new_r.height())
        self.assertAlmostEqual(u_before, u_after, delta=0.01)
        self.assertAlmostEqual(v_before, v_after, delta=0.01)

        # Plain wheel still zooms in Tab 2 (no UX regression)
        z0 = pv.zoom_level()
        ev_plain = QWheelEvent(
            QPoint(250, 200),
            QPoint(250, 200),
            QPoint(0, 0),
            QPoint(0, 120),
            120,
            Qt.Vertical,
            Qt.NoButton,
            Qt.NoModifier,
        )
        pv.wheelEvent(ev_plain)
        self.assertTrue(ev_plain.isAccepted())
        self.assertGreater(pv.zoom_level(), z0)

        # Outside-canvas anchor pins image top-left (0, 0)
        pv.set_zoom_fit()
        r_fit = pv._image_rect()
        pv.zoom_at(2.0, anchor_viewport_pos=None)
        r_tl = pv._image_rect()
        self.assertAlmostEqual(r_fit.left(), r_tl.left(), delta=1.5)
        self.assertAlmostEqual(r_fit.top(), r_tl.top(), delta=1.5)

    def test_qsettings_session_cache_debounce_and_corrupt_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Corrupt/out-of-range QSettings safely fall back to defaults
            corrupt_ini = os.path.join(tmpdir, "corrupt.ini")
            sc = QSettings(corrupt_ini, QSettings.IniFormat)
            sc.setValue("flatbed/option_unit", "INVALID_UNIT")
            sc.setValue("flatbed/film_type", "bogus_film")
            sc.setValue("flatbed/scan_dpi", "not_an_int")
            sc.setValue("flatbed/auto_fit_inset", "nan")
            sc.setValue("flatbed/frames/tpu", "{broken-json")
            sc.sync()

            cfg = load_flatbed_session_settings(sc)
            self.assertEqual(cfg["option_unit"], "tpu")
            self.assertEqual(cfg["film_type"], "color_negative")
            self.assertEqual(cfg["scan_dpi"], 2400)
            self.assertAlmostEqual(cfg["auto_fit_inset"], 0.4, places=3)
            self.assertEqual(deserialize_frame_boxes(sc.value("flatbed/frames/tpu"), 149.0, 246.0), [])

            # 2. Full persistence + small 2.5mm frame survival + 300ms debounce
            ini = os.path.join(tmpdir, "session.ini")
            s1 = QSettings(ini, QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s1)
            try:
                win._combo_film.setCurrentIndex(win._combo_film.findData("positive"))
                win._combo_dpi.setCurrentIndex(win._combo_dpi.findData(3200))
                win._chk_ir.setChecked(False)
                win._action_bar.spin_auto_fit_inset.setValue(1.2)
                win._chk_overview_dev.setChecked(False)
                self.assertTrue(win._settings_save_timer.isActive())

                # Add a tiny 2.5x2.5mm test frame and verify persistence
                win._canvas.set_frames([FrameBox(1, 20.0, 30.0, 2.5, 2.5, True, 0.0)], select_idx=0)
            finally:
                win.close()
                s1.sync()
                QCoreApplication.processEvents()

            s2 = QSettings(ini, QSettings.IniFormat)
            win2 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s2)
            try:
                self.assertEqual(win2._combo_film.currentData(), "positive")
                self.assertEqual(win2._combo_dpi.currentData(), 3200)
                self.assertFalse(win2._chk_ir.isChecked())
                self.assertAlmostEqual(win2._action_bar.spin_auto_fit_inset.value(), 1.2, places=2)
                self.assertFalse(win2._chk_overview_dev.isChecked())
                self.assertEqual(len(win2._canvas.frames), 1)
                self.assertAlmostEqual(win2._canvas.frames[0].w_mm, 2.5, places=2)
                self.assertAlmostEqual(win2._canvas.frames[0].h_mm, 2.5, places=2)
            finally:
                win2.close()
                QCoreApplication.processEvents()

    def test_min_frame_size_2mm_interlock_autofit_and_ir_notice(self) -> None:
        self.assertEqual(MIN_FRAME_SIZE_MM, 2.0)
        self.assertEqual(MIN_SCAN_WINDOW_PX, 16)

        # Serialization accepts 2.0mm and drops < 2.0mm
        raw = serialize_frame_boxes([
            FrameBox(1, 10.0, 10.0, 2.0, 2.5, True),
            FrameBox(2, 20.0, 20.0, 1.5, 2.5, True),
        ])
        parsed = deserialize_frame_boxes(raw, 149.0, 246.0)
        self.assertEqual([b.index for b in parsed], [1])

        # Interlock: 2.0mm @ 300 DPI (24x24 px >= 16px) passes; 1.5mm fails; 2.0mm @ 150 DPI (12px < 16px) fails
        ok_win = validate_rotated_frame_scan_window(
            FrameBox(1, 10.0, 10.0, 2.0, 2.0, True), 149.0, 246.0, 300, option_unit="tpu"
        )
        self.assertEqual(ok_win, (10.0, 10.0, 2.0, 2.0))
        with self.assertRaises(ScanCoordinateError):
            validate_rotated_frame_scan_window(
                FrameBox(1, 10.0, 10.0, 1.5, 2.0, True), 149.0, 246.0, 300, option_unit="tpu"
            )
        with self.assertRaises(ScanCoordinateError):
            validate_rotated_frame_scan_window(
                FrameBox(1, 10.0, 10.0, 2.0, 2.0, True), 149.0, 246.0, 150, option_unit="tpu"
            )

        # Auto-fit does not reject 5.0x5.0mm frame as invalid_image
        blank = np.full((300, 200, 3), 20000, dtype=np.uint16)
        af = auto_fit_frame_box(blank, FrameBox(1, 30.0, 30.0, 5.0, 5.0, True), 149.0, 246.0)
        self.assertNotEqual(af.reason, "invalid_image")

        # Drag-create a ~2.5mm+ frame on FlatbedCanvasWidget
        canvas = FlatbedCanvasWidget()
        canvas.set_landscape(False)
        canvas.resize(500, 800)
        canvas.set_frames([])
        bed = canvas._bed_rect()
        p0 = QPointF(bed.left() + bed.width() * 0.2, bed.top() + bed.height() * 0.2)
        p1 = QPointF(
            p0.x() + (3.0 / canvas.bed_width_mm) * bed.width(),
            p0.y() + (3.0 / canvas.bed_height_mm) * bed.height(),
        )
        canvas.mousePressEvent(QMouseEvent(QMouseEvent.MouseButtonPress, p0, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        canvas.mouseMoveEvent(QMouseEvent(QMouseEvent.MouseMove, p1, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        canvas.mouseReleaseEvent(QMouseEvent(QMouseEvent.MouseButtonRelease, p1, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        self.assertEqual(len(canvas.frames), 1)
        self.assertGreaterEqual(canvas.frames[0].w_mm, 2.0)
        self.assertLess(canvas.frames[0].w_mm, 8.0)

        # MainWindow logs non-blocking [IR 안내] for < 128px frames without enlarging them
        from epson_studio.i18n import get_language, set_language

        prev_lang = get_language()
        set_language("ko", notify=False)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                s = QSettings(os.path.join(tmpdir, "ir_notice.ini"), QSettings.IniFormat)
                s.setValue("ui/language", "ko")
                win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
                try:
                    win._combo_source.setCurrentIndex(win._combo_source.findData("tpu"))
                    win._combo_film.setCurrentIndex(win._combo_film.findData("color_negative"))
                    win._combo_dpi.setCurrentIndex(win._combo_dpi.findData(300))
                    win._chk_ir.setChecked(True)
                    tiny_box = FrameBox(7, 20.0, 20.0, 2.5, 2.5, True)
                    win._start_worker("scan_frames", frames=[tiny_box])
                    if win._worker is not None:
                        win._worker.cancel()
                        win._worker.wait(3000)
                    QCoreApplication.processEvents()
                    log_text = win._log_box.toPlainText()
                    self.assertIn("[IR 안내]", log_text)
                    self.assertIn("128px 미만", log_text)
                    self.assertAlmostEqual(tiny_box.w_mm, 2.5, places=3)
                finally:
                    win.close()
                    QCoreApplication.processEvents()
        finally:
            set_language(prev_lang, notify=False)


if __name__ == "__main__":
    unittest.main()
