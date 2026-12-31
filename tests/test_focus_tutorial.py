# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and headless GUI tests for the focus calibration tutorial workflow."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QSettings, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox

from epson_studio.esci2 import resolve_option_unit_optics
from epson_studio.focus import FocusMeasurement
from epson_studio.gui.focus_cal_dialog import FocusCalibrationDialog
from epson_studio.gui.focus_tutorial import (
    CHOICE_CANCEL,
    CHOICE_NORMAL,
    CHOICE_TUTORIAL,
    SKIP_TUTORIAL_PROMPT_KEY,
    FocusTutorialPromptDialog,
    compute_tutorial_state,
    prompt_focus_tutorial_mode,
    should_skip_tutorial_prompt,
)
from epson_studio.gui.scan_controls_panel import FlatbedActionBarWidget, open_focus_calibration_dialog
from epson_studio.i18n import get_language, set_language
from epson_studio.simulator import SimulatedEpsonScanner


_PREV_LANG: str = "ko"


def setUpModule() -> None:
    global _PREV_LANG
    _PREV_LANG = get_language()
    set_language("ko", notify=False)


def tearDownModule() -> None:
    set_language(_PREV_LANG, notify=False)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_fake_prompt(choice: str, skip_checked: bool, exec_result: int = QDialog.Accepted):
    class _FakePrompt:
        def __init__(self, _parent=None) -> None:
            self.choice = choice
            self._skip = skip_checked

        def exec_(self) -> int:
            return exec_result

        def dont_ask_again(self) -> bool:
            return self._skip

    return _FakePrompt


class TestFocusTutorialState(unittest.TestCase):
    def test_step_transitions_and_duplicate_warning(self) -> None:
        s0 = compute_tutorial_state([], current_height_mm=2.50)
        self.assertEqual(s0.step, 1)
        self.assertFalse(s0.can_complete)
        self.assertIsNone(s0.highlight_best)
        self.assertIsNone(s0.duplicate_height_warning)
        self.assertIn("0 / 3~5회", s0.progress_badge)

        m1 = FocusMeasurement(2.50, 20.0, 6.0, 2400)
        s1_dup = compute_tutorial_state([m1], current_height_mm=2.50)
        self.assertEqual(s1_dup.step, 2)
        self.assertFalse(s1_dup.can_complete)
        self.assertIsNotNone(s1_dup.duplicate_height_warning)
        self.assertIn("2.50 mm", s1_dup.duplicate_height_warning)

        s1_ok = compute_tutorial_state([m1], current_height_mm=3.00)
        self.assertEqual(s1_ok.step, 2)
        self.assertIsNone(s1_ok.duplicate_height_warning)
        self.assertIn("2곳 더 측정", s1_ok.body)

        # Repeated scans at the SAME height (2.50 mm x 3) must NOT prematurely unlock Step 3
        s_same3 = compute_tutorial_state([m1, m1, m1], current_height_mm=2.50)
        self.assertEqual(s_same3.step, 2)
        self.assertEqual(s_same3.distinct_height_count, 1)
        self.assertFalse(s_same3.can_complete)
        self.assertIn("고유 높이 1곳", s_same3.progress_badge)

        m2 = FocusMeasurement(3.00, 48.5, 15.0, 2400)
        s2 = compute_tutorial_state([m1, m2], current_height_mm=3.50)
        self.assertEqual(s2.step, 2)
        self.assertFalse(s2.can_complete)
        self.assertIn("1곳 더 측정", s2.body)

        m3 = FocusMeasurement(3.50, 31.2, 10.0, 2400)
        s3 = compute_tutorial_state([m1, m2, m3], current_height_mm=3.25)
        self.assertEqual(s3.step, 3)
        self.assertTrue(s3.can_complete)
        self.assertIn("3 / 3~5회", s3.progress_badge)
        self.assertIsNotNone(s3.highlight_best)
        self.assertIn("3.00 mm", s3.highlight_best)
        self.assertIsNone(s3.duplicate_height_warning)

        extra = [FocusMeasurement(3.00 + 0.1 * i, 10.0, 3.0, 2400) for i in range(1, 5)]
        s6 = compute_tutorial_state([m1, m2, m3] + extra, current_height_mm=3.00)
        self.assertEqual(s6.step, 3)
        self.assertIn("7곳", s6.progress_badge)
        self.assertIsNone(s6.duplicate_height_warning)


class TestFocusTutorialGUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def test_prompt_dialog_buttons_and_checkbox(self) -> None:
        dlg = FocusTutorialPromptDialog()
        self.assertEqual(dlg.choice, CHOICE_CANCEL)
        self.assertFalse(dlg.dont_ask_again())
        self.assertEqual(dlg.btn_yes.text(), "예 (튜토리얼 시작)")
        self.assertEqual(dlg.btn_no.text(), "아니오 (일반 모드)")
        self.assertEqual(dlg.btn_cancel.text(), "취소")
        self.assertEqual(dlg.chk_skip.text(), "다음부터 묻지 않고 바로 일반 모드로 열기")

        dlg._on_yes()
        self.assertEqual(dlg.choice, CHOICE_TUTORIAL)
        dlg._on_no()
        self.assertEqual(dlg.choice, CHOICE_NORMAL)
        dlg.chk_skip.setChecked(True)
        self.assertTrue(dlg.dont_ask_again())
        dlg._on_cancel()
        self.assertEqual(dlg.choice, CHOICE_CANCEL)
        dlg.close()

    def test_prompt_persistence_and_cancel_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson.ini"), QSettings.IniFormat)
            self.assertFalse(should_skip_tutorial_prompt(s))

            # Cancel with checkbox checked must NOT save skip setting
            res = prompt_focus_tutorial_mode(
                settings=s,
                dialog_factory=_make_fake_prompt(CHOICE_CANCEL, True, exec_result=QDialog.Rejected),
            )
            self.assertIsNone(res)
            self.assertFalse(should_skip_tutorial_prompt(s))

            # Window close (Rejected) with CHOICE_TUTORIAL must also NOT save
            res = prompt_focus_tutorial_mode(
                settings=s,
                dialog_factory=_make_fake_prompt(CHOICE_TUTORIAL, True, exec_result=QDialog.Rejected),
            )
            self.assertIsNone(res)
            self.assertFalse(should_skip_tutorial_prompt(s))

            # Yes without checkbox -> tutorial mode, keep asking
            res = prompt_focus_tutorial_mode(
                settings=s,
                dialog_factory=_make_fake_prompt(CHOICE_TUTORIAL, False),
            )
            self.assertTrue(res)
            self.assertFalse(should_skip_tutorial_prompt(s))

            # No with checkbox -> normal mode and persist skip
            res = prompt_focus_tutorial_mode(
                settings=s,
                dialog_factory=_make_fake_prompt(CHOICE_NORMAL, True),
            )
            self.assertFalse(res)
            self.assertTrue(should_skip_tutorial_prompt(s))

            # Subsequent call bypasses popup entirely
            called = {"count": 0}

            def _should_not_be_called(_parent=None):
                called["count"] += 1
                return _make_fake_prompt(CHOICE_TUTORIAL, False)(_parent)

            res = prompt_focus_tutorial_mode(settings=s, dialog_factory=_should_not_be_called)
            self.assertFalse(res)
            self.assertEqual(called["count"], 0)

            # Yes with checkbox on a fresh settings object -> tutorial mode now, skip saved for next time
            s2 = QSettings(os.path.join(tmpdir, "epson2.ini"), QSettings.IniFormat)
            res = prompt_focus_tutorial_mode(
                settings=s2,
                dialog_factory=_make_fake_prompt(CHOICE_TUTORIAL, True),
            )
            self.assertTrue(res)
            self.assertTrue(should_skip_tutorial_prompt(s2))

    def test_dialog_tutorial_toggle_steps_complete_and_crop_restore(self) -> None:
        dlg = FocusCalibrationDialog(
            scanner=SimulatedEpsonScanner(),
            usb_lock=threading.Lock(),
            tutorial_mode=False,
        )
        try:
            self.assertTrue(dlg._tutorial_banner.isHidden())
            self.assertEqual(dlg._btn_tutorial.text(), "튜토리얼 시작하기")

            # Toggle tutorial ON from inside normal mode
            dlg._btn_tutorial.click()
            self.assertFalse(dlg._tutorial_banner.isHidden())
            self.assertEqual(dlg._btn_tutorial.text(), "튜토리얼 종료")
            self.assertEqual(dlg._tutorial_banner.current_state.step, 1)
            self.assertTrue(dlg._tutorial_banner._btn_complete.isHidden())

            crop_red = np.zeros((32, 32, 3), dtype=np.uint8)
            crop_red[:, :, 0] = 220
            crop_green = np.zeros((32, 32, 3), dtype=np.uint8)
            crop_green[:, :, 1] = 220
            crop_blue = np.zeros((32, 32, 3), dtype=np.uint8)
            crop_blue[:, :, 2] = 220

            dlg._spin_height.setValue(2.50)
            dlg.record_measurement(FocusMeasurement(2.50, 18.0, 5.0, 2400, crop_rgb_u8=crop_red))
            self.assertEqual(dlg._tutorial_banner.current_state.step, 2)
            # Duplicate height warning appears while spinbox still at 2.50
            self.assertFalse(dlg._tutorial_banner._lbl_warn.isHidden())

            dlg._spin_height.setValue(3.00)
            self.assertTrue(dlg._tutorial_banner._lbl_warn.isHidden())
            dlg.record_measurement(FocusMeasurement(3.00, 52.0, 16.0, 2400, crop_rgb_u8=crop_green))
            self.assertEqual(dlg._tutorial_banner.current_state.step, 2)

            dlg._spin_height.setValue(3.50)
            dlg.record_measurement(FocusMeasurement(3.50, 29.0, 9.0, 2400, crop_rgb_u8=crop_blue))
            self.assertEqual(dlg._tutorial_banner.current_state.step, 3)
            self.assertFalse(dlg._tutorial_banner._btn_complete.isHidden())
            self.assertFalse(dlg._tutorial_banner._lbl_best.isHidden())
            self.assertIn("3.00 mm", dlg._tutorial_banner._lbl_best.text())

            # Optional 4th fine-tuning scan stays in step 3
            dlg.record_measurement(FocusMeasurement(3.25, 44.0, 12.0, 2400, crop_rgb_u8=crop_green))
            self.assertEqual(dlg._tutorial_banner.current_state.step, 3)

            # Clicking row 0 restores red crop preview
            dlg._on_table_row_selected(0, 0)
            pm = dlg._lbl_crop.pixmap()
            self.assertIsNotNone(pm)
            self.assertFalse(pm.isNull())
            img = pm.toImage()
            px = img.pixelColor(img.width() // 2, img.height() // 2)
            self.assertGreater(px.red(), 150)
            self.assertLess(px.green(), 50)

            # Complete tutorial -> returns to normal mode, measurements preserved
            dlg._tutorial_banner._btn_complete.click()
            QCoreApplication.processEvents()
            self.assertTrue(dlg._tutorial_banner.isHidden())
            self.assertEqual(dlg._btn_tutorial.text(), "튜토리얼 시작하기")
            self.assertEqual(len(dlg.measurements), 4)
            self.assertIn("3.00 mm", dlg._lbl_status.text())

            # Re-open tutorial and clear -> back to step 1, crop placeholder & locks restored
            dlg._btn_tutorial.click()
            self.assertFalse(dlg._spin_cx.isEnabled())
            self.assertFalse(dlg._combo_dpi.isEnabled())
            dlg.clear_measurements()
            self.assertEqual(dlg._tutorial_banner.current_state.step, 1)
            self.assertTrue(dlg._tutorial_banner._btn_complete.isHidden())
            self.assertTrue(dlg._spin_cx.isEnabled())
            self.assertTrue(dlg._combo_dpi.isEnabled())
            self.assertIsNone(dlg._lbl_crop.pixmap())
            self.assertEqual(dlg._lbl_crop.text(), "측정 대기 중")
        finally:
            dlg.close()

    def test_enter_key_in_spinbox_does_not_dismiss_step3_and_arrow_keys_switch_crop(self) -> None:
        dlg = FocusCalibrationDialog(
            scanner=SimulatedEpsonScanner(),
            usb_lock=threading.Lock(),
            tutorial_mode=True,
        )
        dlg.show()
        try:
            c0 = np.full((24, 24, 3), (240, 10, 10), dtype=np.uint8)
            c1 = np.full((24, 24), 200, dtype=np.uint8)  # 2D grayscale defensive path
            c2 = np.full((24, 24, 4), (10, 10, 240, 255), dtype=np.uint8)  # 4-ch RGBA path
            dlg.record_measurement(FocusMeasurement(2.50, 18.0, 5.0, 2400, crop_rgb_u8=c0))
            dlg.record_measurement(FocusMeasurement(3.00, 52.0, 16.0, 2400, crop_rgb_u8=c1))
            dlg.record_measurement(FocusMeasurement(3.50, 29.0, 9.0, 2400, crop_rgb_u8=c2))
            self.assertEqual(dlg._btn_scan.text(), "100% 크롭 스캔 && 선예도 측정")
            self.assertEqual(dlg._tutorial_banner.current_state.step, 3)
            self.assertTrue(dlg._tutorial_banner._lbl_warn.isHidden())
            self.assertEqual(dlg._table.currentRow(), 2)

            # Pressing Enter in height spinbox during Step 3 must NOT trigger '튜토리얼 완료'
            dlg._spin_height.setFocus()
            dlg._spin_height.setValue(3.25)
            QTest.keyClick(dlg._spin_height.lineEdit(), Qt.Key_Return)
            QCoreApplication.processEvents()
            self.assertTrue(dlg._tutorial_active)
            self.assertFalse(dlg._tutorial_banner.isHidden())
            self.assertIsNone(dlg._worker)

            # Navigating table rows via setCurrentCell (keyboard arrow behavior) updates crop preview
            dlg._display_crop_u8(c2)
            dlg._table.setCurrentCell(0, 0)
            QCoreApplication.processEvents()
            px0 = dlg._lbl_crop.pixmap().toImage().pixelColor(10, 10)
            self.assertGreater(px0.red(), 180)
            self.assertLess(px0.blue(), 50)

            # 2D grayscale crop renders cleanly without ValueError
            dlg._table.setCurrentCell(1, 0)
            QCoreApplication.processEvents()
            px1 = dlg._lbl_crop.pixmap().toImage().pixelColor(10, 10)
            self.assertEqual(px1.red(), px1.green())
            self.assertGreater(px1.red(), 150)

            # Scanning busy lock disables spinboxes, clear, tutorial toggle, and banner buttons
            dlg._set_scanning_ui(True, "측정 중...")
            self.assertFalse(dlg._spin_height.isEnabled())
            self.assertFalse(dlg._btn_clear.isEnabled())
            self.assertFalse(dlg._btn_tutorial.isEnabled())
            self.assertFalse(dlg._tutorial_banner._btn_complete.isEnabled())
            dlg._set_scanning_ui(False, "대기 중")
            self.assertEqual(dlg._btn_scan.text(), "100% 크롭 스캔 && 선예도 측정")
            self.assertTrue(dlg._spin_height.isEnabled())
            self.assertTrue(dlg._btn_clear.isEnabled())
            self.assertFalse(dlg._spin_cx.isEnabled())  # still locked because measurements exist
        finally:
            dlg.close()

    def test_non_tpu_source_optics_disables_button_and_guards_dialog(self) -> None:
        bar = FlatbedActionBarWidget(lambda _k: None)
        bar.apply_source_optics(resolve_option_unit_optics("flatbed"))
        self.assertFalse(bar.btn_focus_cal.isEnabled())
        bar.set_busy(False)
        self.assertFalse(bar.btn_focus_cal.isEnabled())

        bar.apply_source_optics(resolve_option_unit_optics("tpu2"))
        self.assertFalse(bar.btn_focus_cal.isEnabled())

        bar.apply_source_optics(resolve_option_unit_optics("tpu"))
        self.assertTrue(bar.btn_focus_cal.isEnabled())

        with patch.object(QMessageBox, "information") as mock_info, patch(
            "epson_studio.gui.focus_cal_dialog.FocusCalibrationDialog.exec_"
        ) as mock_exec:
            open_focus_calibration_dialog(
                SimulatedEpsonScanner(),
                threading.Lock(),
                [],
                -1,
                "color_negative",
                option_unit="flatbed",
            )
            mock_info.assert_called_once()
            mock_exec.assert_not_called()

    def test_open_focus_calibration_dialog_cancel_and_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "epson.ini"), QSettings.IniFormat)
            scanner = SimulatedEpsonScanner()
            lock = threading.Lock()

            with patch(
                "epson_studio.gui.focus_tutorial.prompt_focus_tutorial_mode",
                return_value=None,
            ), patch(
                "epson_studio.gui.focus_cal_dialog.FocusCalibrationDialog.exec_",
            ) as mock_exec:
                open_focus_calibration_dialog(scanner, lock, [], -1, "color_negative", settings=s)
                mock_exec.assert_not_called()

            s.setValue(SKIP_TUTORIAL_PROMPT_KEY, True)
            s.sync()
            created = {}

            orig_init = FocusCalibrationDialog.__init__

            def _capture_init(self_dlg, *args, **kwargs):
                created["tutorial_mode"] = kwargs.get("tutorial_mode")
                return orig_init(self_dlg, *args, **kwargs)

            with patch.object(FocusCalibrationDialog, "__init__", _capture_init), patch.object(
                FocusCalibrationDialog, "exec_", return_value=QDialog.Accepted
            ) as mock_exec:
                open_focus_calibration_dialog(scanner, lock, [], -1, "color_negative", settings=s)
                mock_exec.assert_called_once()
                self.assertIs(created.get("tutorial_mode"), False)


if __name__ == "__main__":
    unittest.main()
