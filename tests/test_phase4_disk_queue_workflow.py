# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 4 unit & headless GUI tests: disk-backed queue, develop-first workflow, and cleanup."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np
from PyQt5.QtCore import QCoreApplication, QSettings
from PyQt5.QtWidgets import QApplication

from epson_studio.disk_queue import (
    DiskBackedScanQueue,
    check_queue_disk_space,
    cleanup_stale_queue_sessions,
    estimate_queue_batch_bytes,
)
from epson_studio.gui.main_window import EpsonMainWindow
from epson_studio.models import FrameBox, ScanResult
from epson_studio.processing import RenderParams

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _QAPP = app  # type: ignore[assignment]
    return app  # type: ignore[return-value]


class TestPhase4DiskQueueWorkflow(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_qapp()

    def test_disk_queue_stage_load_proxy_metadata_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dq = DiskBackedScanQueue(base_dir=root)
            try:
                rgb = np.arange(80 * 60 * 3, dtype=np.uint16).reshape((60, 80, 3))
                ir = np.full((60, 80), 42000, dtype=np.uint16)
                res = ScanResult(
                    rgb=rgb,
                    ir=ir,
                    dpi=600,
                    bit_depth=16,
                    width_px=80,
                    height_px=60,
                    x_mm=10.0,
                    y_mm=20.0,
                    w_mm=24.0,
                    h_mm=36.0,
                    option_unit="tpu",
                    stitch_info={"upright": True, "pre_rotated_deg": 2.5},
                )
                lock_cal = {"base_rgb_norm": np.array([0.8, 0.5, 0.3], dtype=np.float32), "d_high": [1.0, 1.1, 1.2]}
                ref = dq.stage_frame(
                    3,
                    res,
                    film_type="color_negative",
                    view_rotation_deg=90,
                    view_flip_h=True,
                    locked_calibration=lock_cal,
                    proxy_max_dim=40,
                )
                self.assertTrue(ref.rgb_path.exists())
                self.assertIsNotNone(ref.ir_path)
                assert ref.ir_path is not None
                self.assertTrue(ref.ir_path.exists())
                self.assertTrue(ref.proxy_rgb_path.exists())
                self.assertTrue(ref.meta_path.exists())
                self.assertFalse(ref.saved)

                p_rgb, p_ir, p_dpi = dq.load_proxy(ref)
                self.assertLessEqual(max(p_rgb.shape[:2]), 40)
                self.assertIsNotNone(p_ir)
                self.assertLess(p_dpi, 600)

                full = dq.load_full_scan_result(ref)
                np.testing.assert_array_equal(full.rgb, rgb)
                assert full.ir is not None
                np.testing.assert_array_equal(full.ir, ir)
                self.assertEqual(full.stitch_info["pre_rotated_deg"], 2.5)

                meta = json.loads(ref.meta_path.read_text(encoding="utf-8"))
                self.assertEqual(meta["view_rotation_deg"], 90)
                self.assertTrue(meta["view_flip_h"])
                self.assertEqual(meta["film_type"], "color_negative")

                dq.mark_saved(3, True)
                self.assertFalse(dq.has_unsaved())

                # Stale dead-PID session gets cleaned while active session stays
                stale = root / "session_99999999_dead"
                stale.mkdir(parents=True, exist_ok=True)
                (stale / "session.json").write_text(
                    json.dumps({"pid": 99999999, "created_ts": time.time() - 7200}),
                    encoding="utf-8",
                )
                removed = cleanup_stale_queue_sessions(root, current_session_dir=dq.session_dir)
                self.assertEqual(removed, 1)
                self.assertFalse(stale.exists())
                self.assertTrue(dq.session_dir.exists())

                dq.clear()
                self.assertEqual(len(dq.all_refs()), 0)
            finally:
                dq.cleanup_session()
            self.assertFalse(dq.session_dir.exists())

    def test_develop_first_end_to_end_streaming_apply_all_and_counter(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, "out")
            ini = os.path.join(tmpdir, "wf.ini")
            s = QSettings(ini, QSettings.IniFormat)
            win = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s)
            session_dir = win._disk_queue.session_dir
            exported: list[tuple[int, str]] = []
            failed: list[tuple[int, str]] = []
            win._export_worker.frameExported.connect(lambda idx, p: exported.append((idx, p)))
            win._export_worker.exportFailed.connect(lambda idx, e: failed.append((idx, e)))
            try:
                win._edit_dir.setText(out_dir)
                win._edit_prefix.setText("qtest")
                win._combo_dpi.setCurrentIndex(win._combo_dpi.findData(300))
                win._combo_fmt.setCurrentIndex(win._combo_fmt.findData("jpg"))
                win._spin_start.setValue(10)
                win._controls.workflow_mode_bar.set_value("develop_first", emit=True)
                self.assertEqual(win._workflow_mode(), "develop_first")

                frames = [
                    FrameBox(1, 24.0, 10.0, 24.0, 36.0, True),
                    FrameBox(2, 24.0, 48.5, 24.0, 36.0, True),
                ]
                win._canvas.set_frames(frames, select_idx=0)
                win._start_worker("scan_frames", frames=frames)
                deadline = time.monotonic() + 20.0
                while (
                    (win._worker is not None and win._worker.isRunning())
                    or len(win._disk_queue.all_refs()) < 2
                    or len(win._develop_panel._queued_refs) < 2
                ) and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.02)
                QCoreApplication.processEvents()

                self.assertEqual(len(win._disk_queue.all_refs()), 2)
                self.assertTrue(win._disk_queue.has_unsaved())
                # RAM protection: no full-res ScanResult retained in RAM maps
                self.assertEqual(len(win._scanned_frames), 0)
                self.assertEqual(len(win._develop_panel._frames), 0)
                self.assertEqual(len(win._develop_panel._queued_refs), 2)
                # spin_start does NOT advance during develop_first scan
                self.assertEqual(win._spin_start.value(), 10)

                # Apply all copies develop/CMYD/IR while preserving F2 rotation
                win._develop_panel.set_params(1, RenderParams(exposure_ev=0.5, cmy_c=4, rotation_deg=0))
                win._develop_panel.set_params(2, RenderParams(exposure_ev=0.0, cmy_c=0, rotation_deg=90))
                win._develop_panel._refresh_combo(select_idx=1)
                win._develop_panel.btn_apply_all.click()
                p2 = win._develop_panel.get_params(2)
                self.assertAlmostEqual(p2.exposure_ev, 0.5, places=2)
                self.assertEqual(p2.cmy_c, 4)
                self.assertEqual(p2.rotation_deg, 90)

                # Streaming export from disk saves 2 files, marks saved=True, advances spin_start 10 -> 12
                win._on_export_all_requested()
                deadline = time.monotonic() + 20.0
                while len(exported) + len(failed) < 2 and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.02)
                self.assertEqual(failed, [])
                self.assertEqual(len(exported), 2)
                self.assertFalse(win._disk_queue.has_unsaved())
                self.assertEqual(win._spin_start.value(), 12)
                for _idx, path_str in exported:
                    self.assertTrue(Path(path_str.split(", ")[0]).exists())
            finally:
                win.close()
                s.sync()
                QCoreApplication.processEvents()
            self.assertFalse(session_dir.exists())

    def test_workflow_mode_persistence_and_disk_space_check(self) -> None:
        # Disk space guard math
        req = estimate_queue_batch_bytes(
            [FrameBox(1, 10.0, 10.0, 56.0, 56.0, True)], 2400, include_ir=True, film_type="color_negative"
        )
        self.assertGreater(req, 100 * 1024 * 1024)
        ok_huge, _free_b, _req_b = check_queue_disk_space(Path(tempfile.gettempdir()), 10**18)
        self.assertFalse(ok_huge)

        with tempfile.TemporaryDirectory() as tmpdir:
            ini = os.path.join(tmpdir, "wf_persist.ini")
            s1 = QSettings(ini, QSettings.IniFormat)
            win1 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s1)
            try:
                win1._controls.workflow_mode_bar.set_value("develop_first", emit=True)
            finally:
                win1.close()
                s1.sync()
                QCoreApplication.processEvents()

            s2 = QSettings(ini, QSettings.IniFormat)
            win2 = EpsonMainWindow(initial_simulation=True, auto_connect=False, settings=s2)
            try:
                self.assertEqual(win2._workflow_mode(), "develop_first")
            finally:
                win2.close()
                QCoreApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
