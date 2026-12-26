# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the standalone GT-X900 banding diagnostic tool."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import zipfile

import numpy as np

from tools.diag_gtx900_banding import (
    DEFAULT_CASES,
    DiagCase,
    analyze_banding_metrics,
    run_diagnostic,
)


class TestDiagGtx900Banding(unittest.TestCase):
    def test_analyze_banding_detects_block_boundary_jumps(self) -> None:
        # Build synthetic 32-line periodic banding image (dark/light step at every 32 rows).
        img = np.full((320, 120, 3), 30000, dtype=np.uint16)
        for y in range(0, 320, 32):
            img[y : y + 16] = 10000
        m = analyze_banding_metrics(img, block_lines=32)
        self.assertGreater(m["boundary_jump_ratio"], 2.0)
        self.assertIsNotNone(m["estimated_period_px"])

    def test_analyze_banding_flat_image_has_low_ratio(self) -> None:
        img = np.full((256, 120, 3), 25000, dtype=np.uint16)
        m = analyze_banding_metrics(img, block_lines=32)
        self.assertEqual(m["boundary_jump_ratio"], 0.0)

    def test_run_diagnostic_simulator_produces_zip_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = run_diagnostic(
                output_root=Path(tmp),
                simulator=True,
                y_mm=20.0,
                h_mm=40.0,
                cases=(DEFAULT_CASES[0], DiagCase("case_bl0", 150, 16, 0, "continuous")),
                printer=lambda _msg: None,
            )
            self.assertTrue(zip_path.exists())
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
                self.assertTrue(any(n.endswith("report.json") for n in names))
                self.assertTrue(any(n.endswith("summary.txt") for n in names))
                self.assertTrue(any(n.endswith("comparison_sheet.png") for n in names))
                self.assertTrue(any(n.endswith("case0_bl32_16bit_raw.png") for n in names))
                self.assertTrue(any(n.endswith("case_bl0_preview.png") for n in names))


if __name__ == "__main__":
    unittest.main()
