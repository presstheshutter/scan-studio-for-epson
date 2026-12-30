# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless GUI tests verifying real Qt shortcut dispatch and the ? shortcuts help dialog."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication

from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.gui.shortcuts_dialog import ShortcutsHelpDialog, build_shortcuts_help_html
from epson_studio.models import FrameBox

_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    _APP = app
    return app


def _send_key(
    target,
    key: int,
    mods: Qt.KeyboardModifiers = Qt.NoModifier,
    etype: QEvent.Type = QEvent.KeyPress,
    auto_repeat: bool = False,
) -> bool:
    ev = QKeyEvent(etype, key, mods, "", auto_repeat)
    return bool(QApplication.sendEvent(target, ev))


class TestShortcutsAndHelpDialog(unittest.TestCase):
    """Verify application-scoped eventFilter shortcuts across realistic focused child widgets."""

    def _make_window(self, tmpdir: str) -> EpsonMainWindow:
        _ensure_qapp()
        s = QSettings(os.path.join(tmpdir, "shortcuts.ini"), QSettings.IniFormat)
        win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
        win.show()
        QCoreApplication.processEvents()
        return win

    def test_tab_toggles_zen_mode_except_in_editable_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            win = self._make_window(tmpdir)
            try:
                # Focus on non-text widgets: Tab MUST toggle Zen mode ON and OFF
                non_text_targets = [
                    win._btn_scan_single,
                    win._combo_film,       # read-only QComboBox
                    win._frame_list,       # QListWidget
                    win._canvas,           # FlatbedCanvasWidget
                    win._log_box,          # read-only QPlainTextEdit
                ]
                for w in non_text_targets:
                    w.setFocus()
                    QCoreApplication.processEvents()
                    self.assertFalse(win._zen_mode)
                    _send_key(w, Qt.Key_Tab)
                    QCoreApplication.processEvents()
                    self.assertTrue(win._zen_mode, msg=f"Tab failed to enter Zen mode on {type(w).__name__}")
                    _send_key(w, Qt.Key_Tab)
                    QCoreApplication.processEvents()
                    self.assertFalse(win._zen_mode, msg=f"Tab failed to exit Zen mode on {type(w).__name__}")

                # Tab 2 preview widget also toggles Zen mode
                win._tabs.setCurrentIndex(1)
                win._develop_panel._preview.setFocus()
                QCoreApplication.processEvents()
                _send_key(win._develop_panel._preview, Qt.Key_Tab)
                self.assertTrue(win._zen_mode)
                _send_key(win._develop_panel._preview, Qt.Key_Tab)
                self.assertFalse(win._zen_mode)

                # Editable text/numeric inputs MUST NOT toggle Zen mode
                win._tabs.setCurrentIndex(0)
                for editable in (win._edit_prefix, win._spin_start):
                    editable.setFocus()
                    QCoreApplication.processEvents()
                    _send_key(editable, Qt.Key_Tab)
                    self.assertFalse(win._zen_mode, msg=f"Tab should not toggle Zen in {type(editable).__name__}")
            finally:
                win.close()

    def test_tab2_space_j_and_esc_work_regardless_of_focused_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            win = self._make_window(tmpdir)
            try:
                dp = win._develop_panel
                win._tabs.setCurrentIndex(1)
                QCoreApplication.processEvents()

                # Space press/repeat/release holds BEFORE without clicking focused QPushButton
                btn_clicks: list[bool] = []
                dp.btn_apply_all.clicked.connect(lambda: btn_clicks.append(True))
                dp.btn_apply_all.setFocus()
                QCoreApplication.processEvents()
                _send_key(dp.btn_apply_all, Qt.Key_Space, etype=QEvent.KeyPress)
                self.assertTrue(dp._preview._hold_before)
                _send_key(dp.btn_apply_all, Qt.Key_Space, etype=QEvent.KeyPress, auto_repeat=True)
                self.assertTrue(dp._preview._hold_before)
                _send_key(dp.btn_apply_all, Qt.Key_Space, etype=QEvent.KeyRelease)
                self.assertFalse(dp._preview._hold_before)
                self.assertEqual(btn_clicks, [])

                # WindowDeactivate clears stuck _hold_before
                _send_key(dp.btn_apply_all, Qt.Key_Space, etype=QEvent.KeyPress)
                self.assertTrue(dp._preview._hold_before)
                QApplication.sendEvent(win, QEvent(QEvent.WindowDeactivate))
                self.assertFalse(dp._preview._hold_before)

                # J toggles clipping overlay even when read-only QComboBox has focus
                dp._combo_frame.setFocus()
                QCoreApplication.processEvents()
                self.assertFalse(dp._btn_clipping.isChecked())
                _send_key(dp._combo_frame, Qt.Key_J)
                self.assertTrue(dp._btn_clipping.isChecked())
                _send_key(dp._combo_frame, Qt.Key_J)
                self.assertFalse(dp._btn_clipping.isChecked())

                # Esc cancels straighten mode even when _btn_straighten has focus
                dp._btn_straighten.setChecked(True)
                dp._btn_straighten.setFocus()
                QCoreApplication.processEvents()
                self.assertTrue(dp._btn_straighten.isChecked())
                _send_key(dp._btn_straighten, Qt.Key_Escape)
                self.assertFalse(dp._btn_straighten.isChecked())
            finally:
                win.close()

    def test_noritsu_keys_and_delete_respect_readonly_vs_editable_focus(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            win = self._make_window(tmpdir)
            try:
                boxes = [
                    FrameBox(1, 20.0, 20.0, 36.0, 24.0, True),
                    FrameBox(2, 65.0, 20.0, 36.0, 24.0, True),
                ]
                win._canvas.set_frames(boxes, select_idx=0)
                QCoreApplication.processEvents()

                # Noritsu keys 4 (+C) and Shift+4 (+5C) work when focus is on QListWidget / read-only QComboBox
                win._frame_list.setFocus()
                QCoreApplication.processEvents()
                _send_key(win._frame_list, Qt.Key_4)
                self.assertEqual(win._develop_panel.get_params(1).cmy_c, 1)

                win._combo_film.setFocus()
                QCoreApplication.processEvents()
                _send_key(win._combo_film, Qt.Key_4, mods=Qt.ShiftModifier)
                self.assertEqual(win._develop_panel.get_params(1).cmy_c, 6)

                # Editable QLineEdit ignores Noritsu keys and Delete
                win._edit_prefix.setFocus()
                QCoreApplication.processEvents()
                _send_key(win._edit_prefix, Qt.Key_4)
                self.assertEqual(win._develop_panel.get_params(1).cmy_c, 6)
                _send_key(win._edit_prefix, Qt.Key_Delete)
                self.assertEqual(len(win._canvas.frames), 2)

                # Delete works when focus is on read-only QComboBox
                win._combo_film.setFocus()
                QCoreApplication.processEvents()
                _send_key(win._combo_film, Qt.Key_Delete)
                self.assertEqual(len(win._canvas.frames), 1)
            finally:
                win.close()

    def test_help_button_position_and_shortcuts_dialog_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            win = self._make_window(tmpdir)
            try:
                tb_lay = win._toolbar.layout()
                idx_about = tb_lay.indexOf(win._toolbar.btn_about)
                idx_help = tb_lay.indexOf(win._toolbar.btn_help)
                self.assertGreaterEqual(idx_about, 0)
                self.assertEqual(idx_help, idx_about + 1)
                self.assertEqual(win._toolbar.btn_help.text(), "?")

                dlg = ShortcutsHelpDialog(parent=win)
                try:
                    html = build_shortcuts_help_html()
                    for token in ("Tab", "Space", "J", "Esc", "Delete", "1~9", "Shift", "Ctrl", "ScanStudioForEpson"):
                        self.assertIn(token, html)
                    self.assertIn("Tab", dlg._browser.toPlainText())
                finally:
                    dlg.close()
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
