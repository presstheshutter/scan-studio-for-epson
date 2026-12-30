# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit & headless GUI tests for cross-platform default save dir and Tab 1 rail layout."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PyQt5.QtCore import QCoreApplication, QEvent, QPointF, QSettings, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QFormLayout, QMessageBox

from epson_studio.gui.export_controls import ExportSettingsGroup
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.models import FrameBox, ScanResult
from epson_studio.gui.session_settings import (
    DEFAULT_SCAN_FOLDER_NAME,
    DEFAULT_TAB1_SPLITTER_SIZES,
    TAB1_LEFT_MIN_WIDTH,
    TAB1_RIGHT_MIN_WIDTH,
    default_output_dir,
    is_unusable_output_dir,
    load_tab1_splitter_sizes,
    resolve_safe_output_dir,
    save_tab1_splitter_sizes,
)


_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    _APP = app  # Keep a strong reference so QApplication is never GC'd between calls.
    return app


class TestDefaultSaveDirAndLayout(unittest.TestCase):
    """Verify Option A save dir safety guards, 2-row export dir UI, and Tab 1 splitter ratio."""

    def test_default_output_dir_option_a_windows_and_macos(self) -> None:
        fake_home = Path("/Users/alice") if os.name != "nt" else Path(r"C:\Users\alice")
        for plat in ("win32", "darwin"):
            out = default_output_dir(platform=plat, home_dir=fake_home)
            self.assertEqual(out, str(fake_home / "Pictures" / DEFAULT_SCAN_FOLDER_NAME))

    def test_is_unusable_and_resolve_safe_output_dir(self) -> None:
        # macOS invalid / protected paths
        for bad_mac in (
            "",
            "   ",
            "scans",
            "/",
            "/scans",
            "/Applications/Scan Studio for Epson.app/Contents/MacOS/scans",
            "/private/var/folders/ab/T/AppTranslocation/123/d/Scan Studio for Epson.app/Contents/MacOS/scans",
        ):
            self.assertTrue(is_unusable_output_dir(bad_mac, platform="darwin"), msg=bad_mac)

        resolved, replaced = resolve_safe_output_dir(
            "/scans",
            fallback_dir="/Users/alice/Pictures/ScanStudioForEpson",
            platform="darwin",
        )
        self.assertTrue(replaced)
        self.assertEqual(resolved, "/Users/alice/Pictures/ScanStudioForEpson")

        # macOS valid user path (use a real writable tempdir when executing live on darwin CI)
        with tempfile.TemporaryDirectory() as tmpdir:
            valid_mac = (
                os.path.join(tmpdir, "MyScans")
                if sys.platform == "darwin"
                else "/Users/alice/Pictures/MyScans"
            )
            fallback_mac = (
                os.path.join(tmpdir, DEFAULT_SCAN_FOLDER_NAME)
                if sys.platform == "darwin"
                else "/Users/alice/Pictures/ScanStudioForEpson"
            )
            self.assertFalse(is_unusable_output_dir(valid_mac, platform="darwin"))
            res_ok, rep_ok = resolve_safe_output_dir(
                valid_mac,
                fallback_dir=fallback_mac,
                platform="darwin",
            )
            self.assertFalse(rep_ok)
            self.assertEqual(res_ok, valid_mac)

        # Windows invalid / protected paths
        for bad_win in (
            r"C:\Windows\System32\scans",
            r"C:\Windows\SysWOW64\scans",
            r"C:\Program Files\ScanStudio\scans",
            r"C:\Program Files (x86)\ScanStudio\scans",
            "scans",
            "",
        ):
            self.assertTrue(is_unusable_output_dir(bad_win, platform="win32"), msg=bad_win)

        # Windows valid user path
        self.assertFalse(is_unusable_output_dir(r"D:\FilmScans\Roll01", platform="win32"))

        # Existing regular file path must be rejected on current platform
        with tempfile.TemporaryDirectory() as tmpdir:
            f_path = Path(tmpdir) / "not_a_dir.txt"
            f_path.write_text("x", encoding="utf-8")
            self.assertTrue(is_unusable_output_dir(str(f_path)))

    def test_splitter_settings_helpers_validate_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "split.ini")
            s = QSettings(ini, QSettings.IniFormat)
            self.assertEqual(load_tab1_splitter_sizes(s), list(DEFAULT_TAB1_SPLITTER_SIZES))

            save_tab1_splitter_sizes(s, [380, 720, 310])
            s.sync()
            s2 = QSettings(ini, QSettings.IniFormat)
            self.assertEqual(load_tab1_splitter_sizes(s2), [380, 720, 310])

            # Corrupt / out-of-range values fall back safely
            for bad in ("", "100,200", "abc,def,ghi", "0,800,300", "300,200,300", "5000,5000,5000"):
                s2.setValue("flatbed/splitter_sizes", bad)
                self.assertEqual(load_tab1_splitter_sizes(s2), list(DEFAULT_TAB1_SPLITTER_SIZES), msg=bad)

    def test_export_group_two_row_layout_tooltip_migration_and_open_error(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "export_layout.ini")
            s = QSettings(ini, QSettings.IniFormat)
            s.setValue("export/dir", "/scans")
            fallback = os.path.join(tmpdir, "Pictures", DEFAULT_SCAN_FOLDER_NAME)

            def _fake_resolve(saved: str, fallback_dir: str | None = None, *, platform: str | None = None):
                return resolve_safe_output_dir(saved, fallback_dir=fallback_dir, platform="darwin")

            with patch("epson_studio.gui.export_controls.resolve_safe_output_dir", side_effect=_fake_resolve):
                eg = ExportSettingsGroup(fallback, settings=s)

            # 1. Legacy /scans migrated to safe fallback and saved back
            self.assertEqual(eg.edit_dir.text(), fallback)
            self.assertEqual(eg.replaced_dir_notice, ("/scans", fallback))
            self.assertEqual(s.value("export/dir", ""), fallback)

            # 2. edit_dir occupies its own spanning row separate from folder/open buttons
            form = eg.layout()
            self.assertIsInstance(form, QFormLayout)
            row_edit, role_edit = form.getWidgetPosition(eg.edit_dir)
            row_btn, _role_btn = form.getWidgetPosition(eg.btn_dir)
            self.assertEqual(role_edit, QFormLayout.SpanningRole)
            self.assertGreater(row_edit, row_btn)

            # 3. Tooltip mirrors text updates
            custom_dir = os.path.join(tmpdir, "Roll_2026_SuperLongFolderName")
            eg.edit_dir.setText(custom_dir)
            self.assertEqual(eg.edit_dir.toolTip(), custom_dir)

            # 4. _open_dir catches OSError and shows QMessageBox.warning
            with patch.object(Path, "mkdir", side_effect=PermissionError("read-only")), patch.object(
                QMessageBox, "warning"
            ) as mock_warn:
                eg._open_dir()
                mock_warn.assert_called_once()

    def test_main_window_default_dir_initial_ratio_shrink_and_zen_guard(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "mw_layout.ini")
            s1 = QSettings(ini, QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s1)
            try:
                win.show()
                QCoreApplication.processEvents()

                # 1. Option A default save directory
                self.assertEqual(Path(win._output_dir).name, DEFAULT_SCAN_FOLDER_NAME)
                self.assertEqual(Path(win._output_dir).parent.name, "Pictures")

                # 2. Wider initial Tab 1 rail widths
                sizes0 = win._splitter.sizes()
                self.assertGreaterEqual(sizes0[0], 340)
                self.assertGreaterEqual(sizes0[2], 310)

                # 3. Can shrink narrower to 180px left / 200px right
                win._splitter.setSizes([TAB1_LEFT_MIN_WIDTH, 960, TAB1_RIGHT_MIN_WIDTH])
                QCoreApplication.processEvents()
                self.assertEqual(win._controls.width(), TAB1_LEFT_MIN_WIDTH)
                self.assertEqual(win._tab1_right_rail.width(), TAB1_RIGHT_MIN_WIDTH)

                # 4. Custom widths persist across restart, and closing in Zen mode does not clobber them
                win._splitter.setSizes([310, 820, 290])
                QCoreApplication.processEvents()
                expected_sizes = list(win._splitter.sizes())
                self.assertEqual(expected_sizes[0], 310)
                self.assertEqual(expected_sizes[2], 290)
                win._flush_flatbed_settings()
                win._toggle_zen_mode()
                QCoreApplication.processEvents()
                win._flush_flatbed_settings()
                s1.sync()
                self.assertEqual(load_tab1_splitter_sizes(s1), expected_sizes)
            finally:
                win.close()

            s2 = QSettings(ini, QSettings.IniFormat)
            win2 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s2)
            try:
                win2.show()
                QCoreApplication.processEvents()
                self.assertEqual(win2._splitter.sizes()[0], 310)
                self.assertEqual(win2._splitter.sizes()[2], 290)
            finally:
                win2.close()

    def test_canvas_double_click_never_jumps_to_tab2_and_preserves_adjustments(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "dblclick.ini"), QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                win.show()
                QCoreApplication.processEvents()
                canvas = win._canvas
                box = FrameBox(1, 30.0, 40.0, 36.0, 24.0, True, 15.0)
                canvas.set_frames([box], select_idx=0)
                # Populate _scanned_frames so legacy code WOULD have jumped to Tab 2
                win._scanned_frames[1] = ScanResult(
                    rgb=np.zeros((16, 16, 3), dtype=np.uint16),
                    ir=None,
                    dpi=300,
                    bit_depth=16,
                    width_px=16,
                    height_px=16,
                    x_mm=30.0,
                    y_mm=40.0,
                    w_mm=36.0,
                    h_mm=24.0,
                    elapsed_s=0.01,
                )
                QCoreApplication.processEvents()
                bed = canvas._bed_rect()
                center_px, hw, hh = canvas._box_geom_px(canvas.frames[0], bed)

                def _mev(etype, pos, btn=Qt.LeftButton, btns=Qt.LeftButton, mods=Qt.NoModifier):
                    return QMouseEvent(etype, pos, btn, btns, mods)

                # 1. Left double-click interior: stays on Tab 1 and begins move drag
                canvas.mouseDoubleClickEvent(_mev(QEvent.MouseButtonDblClick, center_px))
                self.assertEqual(win._tabs.currentIndex(), 0)
                self.assertEqual(canvas._drag_mode, "move")
                canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, center_px, Qt.LeftButton, Qt.NoButton))

                # 2. Left double-click resize handle: stays on Tab 1 and begins resize drag
                edge_pt = canvas._from_local_px(hw, 0.0, center_px, canvas._visual_rot_deg(canvas.frames[0]))
                hit_idx, hit_mode = canvas._hit_test(edge_pt)
                self.assertEqual(hit_idx, 0)
                self.assertIn(hit_mode, ("left", "right", "top", "bottom", "tl", "tr", "bl", "br"))
                canvas.mouseDoubleClickEvent(_mev(QEvent.MouseButtonDblClick, edge_pt))
                self.assertEqual(win._tabs.currentIndex(), 0)
                self.assertEqual(canvas._drag_mode, hit_mode)
                canvas.mouseReleaseEvent(_mev(QEvent.MouseButtonRelease, edge_pt, Qt.LeftButton, Qt.NoButton))

                # 3. Right double-click frame: stays on Tab 1 and toggles enabled
                self.assertTrue(canvas.frames[0].enabled)
                canvas.mouseDoubleClickEvent(
                    _mev(QEvent.MouseButtonDblClick, center_px, Qt.RightButton, Qt.RightButton)
                )
                self.assertEqual(win._tabs.currentIndex(), 0)
                self.assertFalse(canvas.frames[0].enabled)

                # 4. Left double-click rotate knob: still resets rotation_deg to 0.0 and stays on Tab 1
                knob = canvas._rot_knob_px(canvas.frames[0], bed)
                self.assertEqual(canvas._hit_test(knob), (0, "rotate"))
                canvas.mouseDoubleClickEvent(_mev(QEvent.MouseButtonDblClick, knob))
                self.assertEqual(win._tabs.currentIndex(), 0)
                self.assertEqual(canvas.frames[0].rotation_deg, 0.0)
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
