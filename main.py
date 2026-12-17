# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point for Scan Studio for Epson with startup diagnostics & CPU compatibility guards."""
from __future__ import annotations

import ctypes
import faulthandler
import os
from pathlib import Path
import sys
import tempfile
from typing import Optional, TextIO


def _apply_cpu_compat() -> None:
    if sys.platform != "win32":
        return
    try:
        has_avx2 = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
    except Exception:
        has_avx2 = True
    if not has_avx2:
        os.environ.setdefault("NPY_DISABLE_CPU_FEATURES", "AVX2,FMA3,AVX512F,AVX512CD,AVX512_SKX")
        os.environ.setdefault("OPENCV_CPU_DISABLE", "AVX2,FMA3,AVX512_SKX")
        os.environ.setdefault("OPENBLAS_CORETYPE", "SANDYBRIDGE")


def _open_diag_log() -> Optional[TextIO]:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    for p in (base / "logs" / "startup_diag.log", Path(tempfile.gettempdir()) / "ScanStudioForEpson_logs" / "startup_diag.log"):
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            return open(p, "w", encoding="utf-8", buffering=1)
        except OSError:
            continue
    return None


def main() -> int:
    _apply_cpu_compat()
    log_fp = _open_diag_log()
    if log_fp is not None:
        try:
            faulthandler.enable(file=log_fp, all_threads=True)
        except Exception:
            pass

    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication
    from epson_studio import __app_name__
    from epson_studio.gui.main_window import EpsonMainWindow
    from epson_studio.gui.scan_controls_panel import has_detached_running_threads

    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setStyle("Fusion")
    win = EpsonMainWindow()
    win.show()
    rc = 0
    try:
        rc = int(app.exec_())
    finally:
        if log_fp is not None:
            try:
                faulthandler.disable()
            except Exception:
                pass
            try:
                log_fp.flush()
                log_fp.close()
            except Exception:
                pass
    if has_detached_running_threads():
        os._exit(rc)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
