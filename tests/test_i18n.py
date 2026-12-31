# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit & headless GUI tests for runtime Korean/English (i18n) live toggling."""
from __future__ import annotations

import os
import re
import string
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QSettings
from PyQt5.QtWidgets import QAbstractButton, QApplication, QGroupBox

from epson_studio.gui.custom_grid_dialog import CustomGridDialog
from epson_studio.gui.focus_cal_dialog import FocusCalibrationDialog
from epson_studio.gui.focus_tutorial import FocusTutorialPromptDialog
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.gui.scan_controls_panel import build_about_html
from epson_studio.gui.shortcuts_dialog import ShortcutsHelpDialog, build_shortcuts_help_html
from epson_studio.i18n import (
    detect_system_language,
    get_language,
    init_language,
    normalize_language,
    set_language,
    tr,
)
from epson_studio.ir_preview import format_ir_mask_label
from epson_studio.locales import en as en_locale
from epson_studio.locales import ko as ko_locale
from epson_studio.models import EpsonDiagnostic, FrameBox
from epson_studio.scanner import EpsonScanner
from epson_studio.simulator import SimulatedEpsonScanner
from epson_studio.transport import EpsonTransportError

_HANGUL_RE = re.compile(r"[\uAC00-\uD7A3]")
_SINGLE_AMP_RE = re.compile(r"(?<!&)&(?!&)")


_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _APP = app  # type: ignore[assignment]
    return app  # type: ignore[return-value]


def _format_fields(template: str) -> set[str]:
    fields: set[str] = set()
    for _, field_name, _, _ in string.Formatter().parse(template):
        if field_name:
            fields.add(field_name.split(".")[0].split("[")[0])
    return fields


class TestI18nCatalogAndDetection(unittest.TestCase):
    """Verify catalog parity, English purity, format placeholders, and OS locale detection."""

    def setUp(self) -> None:
        prev = get_language()
        self.addCleanup(set_language, prev, notify=False)

    def test_catalog_keys_and_placeholders_match_100_percent(self) -> None:
        ko_keys = set(ko_locale.STRINGS.keys())
        en_keys = set(en_locale.STRINGS.keys())
        self.assertEqual(ko_keys, en_keys, f"Key mismatch: ko-en={ko_keys - en_keys}, en-ko={en_keys - ko_keys}")

        for key in sorted(ko_keys):
            ko_val = ko_locale.STRINGS[key]
            en_val = en_locale.STRINGS[key]
            self.assertTrue(ko_val.strip(), f"Empty KO string for {key}")
            self.assertTrue(en_val.strip(), f"Empty EN string for {key}")
            self.assertEqual(
                _format_fields(ko_val),
                _format_fields(en_val),
                f"Placeholder mismatch for key '{key}': {ko_val!r} vs {en_val!r}",
            )
            self.assertIsNone(
                _HANGUL_RE.search(en_val),
                f"Hangul leaked into EN catalog for '{key}': {en_val!r}",
            )

    def test_special_invariants_preserved_in_english(self) -> None:
        set_language("en", notify=False)
        self.assertIn(">22%", format_ir_mask_label(None, {"skipped_reason": "defect_ratio_gt_0.22"}))
        html = build_shortcuts_help_html()
        for token in ("Tab", "Space", "J", "Esc", "Delete", "1~9", "Shift", "Ctrl", "ScanStudioForEpson"):
            self.assertIn(token, html)

    def test_normalize_and_os_auto_detection(self) -> None:
        self.assertEqual(normalize_language("ko_KR"), "ko")
        self.assertEqual(normalize_language("KR"), "ko")
        self.assertEqual(normalize_language("en-US"), "en")
        self.assertIsNone(normalize_language("fr_FR"))

        with patch.dict(os.environ, {"EPSON_STUDIO_LANG": ""}, clear=False):
            with patch("PyQt5.QtCore.QLocale.system") as mock_loc:
                mock_loc.return_value.name.return_value = "ko_KR"
                self.assertEqual(detect_system_language(), "ko")
                mock_loc.return_value.name.return_value = "en_US"
                self.assertEqual(detect_system_language(), "en")
                mock_loc.return_value.name.return_value = "ja_JP"
                self.assertEqual(detect_system_language(), "en")
                mock_loc.return_value.name.return_value = "de_DE"
                self.assertEqual(detect_system_language(), "en")

    def test_qsettings_overrides_os_detection_and_auto_detect_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "lang.ini"), QSettings.IniFormat)
            with patch.dict(os.environ, {"EPSON_STUDIO_LANG": "en"}, clear=False):
                self.assertEqual(init_language(s), "en")
                self.assertFalse(s.contains("ui/language"))

            set_language("ko", settings=s, notify=False)
            self.assertEqual(s.value("ui/language"), "ko")
            with patch.dict(os.environ, {"EPSON_STUDIO_LANG": "en"}, clear=False):
                self.assertEqual(init_language(s), "ko")


class TestI18nGuiLiveToggle(unittest.TestCase):
    """Verify instant KR/EN toggle across MainWindow, dialogs, and backend logs."""

    def setUp(self) -> None:
        _ensure_qapp()
        prev = get_language()
        self.addCleanup(set_language, prev, notify=False)

    def test_live_toggle_preserves_state_and_toolbar_layout_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "toggle.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                tb_lay = win._toolbar.layout()
                self.assertEqual(
                    tb_lay.indexOf(win._toolbar.btn_help),
                    tb_lay.indexOf(win._toolbar.btn_about) + 1,
                )
                self.assertGreater(
                    tb_lay.indexOf(win._toolbar.lang_toggle),
                    tb_lay.indexOf(win._toolbar.btn_help),
                )

                boxes = [
                    FrameBox(1, 20.0, 20.0, 36.0, 24.0, True),
                    FrameBox(2, 65.0, 20.0, 36.0, 24.0, True),
                ]
                win._canvas.set_frames(boxes, select_idx=1)
                win._develop_panel.adjust_cmyd(2, "c", 3)
                QCoreApplication.processEvents()

                self.assertEqual(win._toolbar.btn_connect.text(), "연결 / 진단")
                self.assertEqual(win._controls.btn_scan_batch.text(), "체크된 프레임 일괄 스캔")

                # Switch live to EN via toolbar toggle
                win._toolbar.lang_toggle.buttons["en"].click()
                QCoreApplication.processEvents()

                self.assertEqual(get_language(), "en")
                self.assertEqual(s.value("ui/language"), "en")
                self.assertEqual(win._toolbar.btn_connect.text(), "Connect / Diag")
                self.assertEqual(win._toolbar.btn_refresh.text(), "Refresh")
                self.assertEqual(win._toolbar.btn_about.text(), "About")
                self.assertEqual(win._controls.btn_scan_batch.text(), "Scan Checked Frames")
                self.assertEqual(win._controls.export_group.title(), "Export Settings")
                self.assertEqual(win._action_bar.btn_overview.text(), "Overview")
                self.assertEqual(win._action_bar.preset_buttons["v700_35mm_12"].text(), "35mm ×12")
                self.assertEqual(win._frame_panel.title(), "Frames")
                self.assertEqual(win._develop_panel.btn_apply_all.text(), "Apply to All")
                self.assertIsNone(_HANGUL_RE.search(win._frame_panel.frame_list.item(0).text()))
                self.assertIsNone(_HANGUL_RE.search(win._tabs.tabText(0)))
                self.assertIsNone(_HANGUL_RE.search(win._tabs.tabText(1)))

                # State preserved!
                self.assertEqual(len(win._canvas.frames), 2)
                self.assertEqual(win._canvas.selected_idx, 1)
                self.assertEqual(win._develop_panel.get_params(2).cmy_c, 3)

                # Switch back live to KO
                win._toolbar.lang_toggle.buttons["ko"].click()
                QCoreApplication.processEvents()
                self.assertEqual(get_language(), "ko")
                self.assertEqual(win._toolbar.btn_connect.text(), "연결 / 진단")
                self.assertEqual(win._controls.btn_scan_batch.text(), "체크된 프레임 일괄 스캔")
                self.assertEqual(win._develop_panel.get_params(2).cmy_c, 3)
            finally:
                win.close()

    def test_dialogs_render_english_without_hangul(self) -> None:
        set_language("en", notify=False)
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "dlgs.ini"), QSettings.IniFormat)
            grid_dlg = CustomGridDialog(bed_w_mm=149.0, bed_h_mm=246.0, settings=s)
            try:
                self.assertIsNone(_HANGUL_RE.search(grid_dlg.windowTitle()))
                self.assertIsNone(_HANGUL_RE.search(grid_dlg.lbl_total.text()))
                self.assertIsNone(_HANGUL_RE.search(grid_dlg.lbl_fit_status.text()))
                self.assertIsNone(_HANGUL_RE.search(grid_dlg.btn_generate.text()))
            finally:
                grid_dlg.close()

            help_dlg = ShortcutsHelpDialog()
            try:
                self.assertIsNone(_HANGUL_RE.search(help_dlg.windowTitle()))
                self.assertIsNone(_HANGUL_RE.search(help_dlg._browser.toPlainText()))
            finally:
                help_dlg.close()

            tut_dlg = FocusTutorialPromptDialog()
            try:
                self.assertIsNone(_HANGUL_RE.search(tut_dlg.windowTitle()))
                self.assertIsNone(_HANGUL_RE.search(tut_dlg.btn_yes.text()))
                self.assertIsNone(_HANGUL_RE.search(tut_dlg.btn_no.text()))
                self.assertIsNone(_HANGUL_RE.search(tut_dlg.chk_skip.text()))
            finally:
                tut_dlg.close()

            fc_dlg = FocusCalibrationDialog(
                scanner=SimulatedEpsonScanner(),
                usb_lock=threading.Lock(),
                tutorial_mode=True,
            )
            try:
                self.assertIsNone(_HANGUL_RE.search(fc_dlg.windowTitle()))
                self.assertIsNone(_HANGUL_RE.search(fc_dlg._btn_scan.text()))
                self.assertIsNone(_HANGUL_RE.search(fc_dlg._lbl_best.text()))
                self.assertIsNone(_HANGUL_RE.search(fc_dlg._tutorial_banner.current_state.body))
            finally:
                fc_dlg.close()

            about_html = build_about_html("Scan Studio for Epson", "0.6.0")
            self.assertIsNone(_HANGUL_RE.search(about_html))
            self.assertIn("ko-fi.com/presstheshutter", about_html)

    def test_no_unescaped_qt_mnemonic_ampersands_in_widgets(self) -> None:
        """Ensure QAbstractButton.text() and QGroupBox.title() escape '&' as '&&' in KO & EN."""
        for lang in ("en", "ko"):
            with self.subTest(lang=lang):
                with tempfile.TemporaryDirectory() as tmpdir:
                    s = QSettings(os.path.join(tmpdir, f"amp_{lang}.ini"), QSettings.IniFormat)
                    s.setValue("ui/language", lang)
                    set_language(lang, notify=False)
                    win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
                    grid_dlg = CustomGridDialog(bed_w_mm=149.0, bed_h_mm=246.0, settings=s)
                    help_dlg = ShortcutsHelpDialog()
                    tut_dlg = FocusTutorialPromptDialog()
                    fc_dlg = FocusCalibrationDialog(
                        scanner=SimulatedEpsonScanner(),
                        usb_lock=threading.Lock(),
                        tutorial_mode=True,
                    )
                    try:
                        bad: list[tuple[str, str, str]] = []
                        for root_name, root in (
                            ("MainWindow", win),
                            ("CustomGridDialog", grid_dlg),
                            ("ShortcutsHelpDialog", help_dlg),
                            ("FocusTutorialPromptDialog", tut_dlg),
                            ("FocusCalibrationDialog", fc_dlg),
                        ):
                            for btn in root.findChildren(QAbstractButton):
                                txt = btn.text()
                                if txt and _SINGLE_AMP_RE.search(txt):
                                    bad.append((root_name, type(btn).__name__, txt))
                            for grp in root.findChildren(QGroupBox):
                                title = grp.title()
                                if title and _SINGLE_AMP_RE.search(title):
                                    bad.append((root_name, type(grp).__name__, title))
                        self.assertEqual(
                            bad,
                            [],
                            f"Unescaped Qt mnemonic '&' found for lang={lang}: {bad}",
                        )
                    finally:
                        fc_dlg.close()
                        tut_dlg.close()
                        help_dlg.close()
                        grid_dlg.close()
                        win.close()

    def test_backend_simulator_and_error_wrapping_in_english(self) -> None:
        set_language("en", notify=False)
        sim = SimulatedEpsonScanner()
        diag = sim.collect_diagnostics()
        self.assertIsNone(_HANGUL_RE.search(diag.model_name))
        self.assertIsNone(_HANGUL_RE.search(diag.status_text))

        msgs: list[str] = []
        sim.scan_overview(dpi=150, progress_cb=lambda _f, m: msgs.append(m))
        sim.scan_window(10, 10, 20, 20, dpi=150, include_ir=True, progress_cb=lambda _f, m: msgs.append(m))
        self.assertTrue(msgs)
        for m in msgs:
            self.assertIsNone(_HANGUL_RE.search(m), f"Hangul in EN progress message: {m!r}")

        # Verify scanner.py power-cycle guard prevents double-wrapping in English
        class _FailTransport:
            is_open = True
            summary = None

            def open(self):
                return None

            def close(self):
                self.is_open = False

            def set_timeouts(self, *_a):
                return None

        scanner = EpsonScanner(transport=_FailTransport())  # type: ignore[arg-type]
        already_wrapped = tr("scanner.fw_unresponsive", err_tag=" (WinError=121)")
        with patch.object(scanner, "_ensure_open", return_value=None):
            with patch.object(scanner, "_run_esci2_pass_once", side_effect=EpsonTransportError(already_wrapped, winerror=121, timeout=True)):
                with patch.object(scanner, "recover_stuck_session", return_value=False):
                    with self.assertRaises(EpsonTransportError) as ctx:
                        scanner._run_esci2_pass(
                            x_px=0, y_px=0, w_px=16, h_px=16, dpi=300,
                            color_mode="rgb", film_type="color_negative",
                            cancel_event=None, progress_cb=None, label="test",
                        )
        err_text = str(ctx.exception)
        self.assertIsNone(_HANGUL_RE.search(err_text))
        self.assertEqual(err_text.lower().count("power-cycle"), 1)

    def test_live_toggle_retranslates_connection_badge_status_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            s = QSettings(os.path.join(tmpdir, "live_log.ini"), QSettings.IniFormat)
            s.setValue("ui/language", "ko")
            set_language("ko", notify=False)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            try:
                diag = EpsonDiagnostic(
                    device_path=r"\\.\usbscan0",
                    bus_type="usb",
                    model_name="GT-X900",
                    command_level="ESC/I-2",
                    optical_dpi=4800,
                    tpu_installed=True,
                    tpu_cover_open=False,
                    warming_up=False,
                    fatal_error=False,
                    status_text=tr("scanner.st_tpu_ready"),
                    status_key="scanner.st_tpu_ready",
                )
                win._on_diagnostics_ready(diag)

                class _FakeWorker:
                    last_finished_entry = tr("worker.diag_connected", model="GT-X900")
                    last_progress_entry = None

                win._worker = _FakeWorker()  # type: ignore[assignment]
                win._on_worker_finished("diagnostics", True, str(win._worker.last_finished_entry))
                win._worker = None

                self.assertIn("TPU 준비됨", win._toolbar.lbl_status.text())
                self.assertIn("연결 완료: GT-X900", win._controls.lbl_prog.fullText())
                self.assertIn("연결 완료: GT-X900", win._develop_panel._log_mirror.lbl_status.fullText())
                self.assertIn("[진단]", win._log_box.toPlainText())
                self.assertIn("연결 완료: GT-X900", win._develop_panel._log_mirror.log_box.toPlainText())

                # Live switch KO -> EN without calling Refresh or Connect
                win._toolbar.lang_toggle.buttons["en"].click()
                QCoreApplication.processEvents()

                for txt in (
                    win._toolbar.lbl_status.text(),
                    win._controls.lbl_prog.fullText(),
                    win._develop_panel._log_mirror.lbl_status.fullText(),
                    win._log_box.toPlainText(),
                    win._develop_panel._log_mirror.log_box.toPlainText(),
                ):
                    self.assertIsNone(_HANGUL_RE.search(txt), f"Hangul remained after toggle: {txt!r}")

                self.assertIn("TPU Ready", win._toolbar.lbl_status.text())
                self.assertIn("Connected: GT-X900", win._controls.lbl_prog.fullText())
                self.assertIn("Connected: GT-X900", win._develop_panel._log_mirror.lbl_status.fullText())
                self.assertIn("[Diag]", win._log_box.toPlainText())
                self.assertIn("Connected: GT-X900", win._log_box.toPlainText())
                self.assertIn("[Diag]", win._develop_panel._log_mirror.log_box.toPlainText())

                # Toggle back EN -> KO
                win._toolbar.lang_toggle.buttons["ko"].click()
                QCoreApplication.processEvents()

                ko_log = win._log_box.toPlainText()
                self.assertIn("TPU 준비됨", win._toolbar.lbl_status.text())
                self.assertIn("연결 완료: GT-X900", win._controls.lbl_prog.fullText())
                self.assertIn("[진단]", ko_log)
                self.assertIn("[언어] 표시 언어를 영어로 전환했습니다.", ko_log)
                self.assertIn("[언어] 표시 언어를 한국어로 전환했습니다.", ko_log)

                # Toggle KO -> EN again and ensure both historical target languages remain distinct
                win._toolbar.lang_toggle.buttons["en"].click()
                QCoreApplication.processEvents()

                en_log = win._log_box.toPlainText()
                self.assertIsNone(_HANGUL_RE.search(en_log), f"Hangul remained after toggle: {en_log!r}")
                self.assertIn("[Language] Switched UI language to English.", en_log)
                self.assertIn("[Language] Switched UI language to Korean.", en_log)
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
