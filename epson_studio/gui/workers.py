# SPDX-License-Identifier: GPL-3.0-or-later
"""Background QThread workers for Epson scanning, live Tab 2 preview, and FIFO file export."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import queue
import threading
from typing import Any, Optional

import numpy as np
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QWidget

from ..models import FrameBox, ScanResult
from ..processing import (
    RenderParams,
    _is_positive_film,
    develop_film_frame,
    prepare_linear_raw_frame,
    save_image,
)


class FlatbedScanWorker(QThread):
    """Background worker executing Epson flatbed/TPU I/O off the UI thread."""

    progressChanged = pyqtSignal(int, str)
    diagnosticsReady = pyqtSignal(object)
    overviewReady = pyqtSignal(object)
    frameScanned = pyqtSignal(int, object)
    finishedTask = pyqtSignal(str, bool, str)

    def __init__(
        self,
        scanner,
        action: str,
        frames: Optional[list[FrameBox]] = None,
        scan_cfg: Optional[dict[str, Any]] = None,
        usb_lock: Optional[threading.Lock] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.scanner = scanner
        self.action = action
        self.frames = frames or []
        self.scan_cfg = scan_cfg or {}
        self.usb_lock = usb_lock
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()
        try:
            self.scanner.cancel_pending_io()
        except Exception:
            pass

    def _emit_prog(self, frac: float, msg: str) -> None:
        self.progressChanged.emit(max(0, min(100, int(round(frac * 100)))), msg)

    def run(self) -> None:
        if self.usb_lock is not None:
            with self.usb_lock:
                self._run_locked()
        else:
            self._run_locked()

    def _run_locked(self) -> None:
        try:
            if self.action == "diagnostics":
                self._emit_prog(0.2, "Epson 평판 스캐너 연결 및 TPU 상태 확인 중...")
                diag = self.scanner.collect_diagnostics()
                self.diagnosticsReady.emit(diag)
                self._emit_prog(1.0, "진단 완료")
                self.finishedTask.emit(self.action, True, f"연결 완료: {diag.model_name}")
            elif self.action == "overview":
                dpi = int(self.scan_cfg.get("overview_dpi", 300))
                film_type = str(self.scan_cfg.get("film_type", "color_negative"))
                res = self.scanner.scan_overview(
                    dpi=dpi,
                    film_type=film_type,
                    cancel_event=self.cancel_event,
                    progress_cb=self._emit_prog,
                )
                self.overviewReady.emit(res)
                self._emit_prog(1.0, "평판 전체 프리뷰 완료")
                self.finishedTask.emit(
                    self.action,
                    True,
                    f"평판 전체 프리뷰 완료 ({res.width_px}x{res.height_px}, {res.elapsed_s:.2f}s)",
                )
            elif self.action == "scan_frames":
                total = len(self.frames)
                dpi = int(self.scan_cfg.get("dpi", 2400))
                include_ir = bool(self.scan_cfg.get("include_ir", True))
                film_type = str(self.scan_cfg.get("film_type", "color_negative"))
                for idx, box in enumerate(self.frames):
                    if self.cancel_event.is_set():
                        raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")

                    def sub_cb(frac: float, msg: str, i: int = idx, fnum: int = box.index) -> None:
                        self._emit_prog((i + frac) / max(1, total), f"[F{fnum} ({i + 1}/{total})] {msg}")

                    res = self.scanner.scan_window(
                        x_mm=box.x_mm,
                        y_mm=box.y_mm,
                        w_mm=box.w_mm,
                        h_mm=box.h_mm,
                        dpi=dpi,
                        bit_depth=16,
                        include_ir=include_ir,
                        film_type=film_type,
                        cancel_event=self.cancel_event,
                        progress_cb=sub_cb,
                    )
                    self.frameScanned.emit(box.index, res)
                self._emit_prog(1.0, "스캔 완료")
                self.finishedTask.emit(self.action, True, f"{total}개 프레임 스캔 완료")
        except InterruptedError as exc:
            self.finishedTask.emit(self.action, False, str(exc))
        except Exception as exc:
            self.finishedTask.emit(self.action, False, f"오류: {exc}")


class DevelopPreviewWorker(QThread):
    """Latest-wins background worker for responsive Tab 2 develop & IR preview."""

    previewReady = pyqtSignal(int, int, object, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending: Optional[tuple[int, int, np.ndarray, Optional[np.ndarray], int, RenderParams, str]] = None
        self._stop = False

    def enqueue(
        self,
        gen: int,
        frame_index: int,
        rgb: np.ndarray,
        ir: Optional[np.ndarray],
        dpi: int,
        params: RenderParams,
        view_mode: str,
    ) -> None:
        with self._lock:
            self._pending = (gen, frame_index, rgb, ir, dpi, replace(params), view_mode)
            self._cond.notify()

    def stop(self) -> None:
        with self._lock:
            self._stop = True
            self._pending = None
            self._cond.notify_all()

    def run(self) -> None:
        while True:
            with self._lock:
                while self._pending is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                job = self._pending
                self._pending = None
            gen, frame_index, rgb, ir, dpi, params, view_mode = job
            try:
                if view_mode == "negative":
                    disp = (rgb >> 8).astype(np.uint8) if rgb.dtype == np.uint16 else rgb.astype(np.uint8)
                elif view_mode == "ir_mask":
                    if ir is not None and ir.size > 0:
                        g = (ir >> 8).astype(np.uint8) if ir.dtype == np.uint16 else ir.astype(np.uint8)
                        disp = np.stack([g, g, g], axis=-1)
                    else:
                        disp = np.zeros((rgb.shape[0], rgb.shape[1], 3), dtype=np.uint8)
                else:
                    disp = develop_film_frame(rgb, params, raw_ir=ir, dpi=dpi, output_16bit=False)
                self.previewReady.emit(gen, frame_index, disp, None)
            except Exception as exc:
                self.previewReady.emit(gen, frame_index, None, str(exc))


class ExportWorker(QThread):
    """FIFO background worker exporting 16-bit TIFF, 8-bit JPEG, or 16-bit Linear Raw TIFF."""

    frameExported = pyqtSignal(int, str)
    exportFailed = pyqtSignal(int, str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._queue: queue.Queue[Optional[dict[str, Any]]] = queue.Queue()

    def enqueue(self, job: dict[str, Any]) -> None:
        self._queue.put(job)

    def stop(self) -> None:
        self._queue.put(None)

    def run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            frame_idx = int(job["frame_index"])
            try:
                res: ScanResult = job["result"]
                params: RenderParams = job["params"]
                out_dir: Path = Path(job["out_dir"])
                out_dir.mkdir(parents=True, exist_ok=True)
                prefix: str = str(job.get("prefix", "epson"))
                fmt: str = str(job.get("fmt", "tif"))
                save_num: int = int(job.get("save_num", frame_idx))
                stem = f"{prefix}_F{save_num:02d}"

                saved_paths: list[str] = []
                if fmt in ("tif", "both"):
                    img16 = develop_film_frame(res.rgb, params, raw_ir=res.ir, dpi=res.dpi, output_16bit=True)
                    p_tif = out_dir / f"{stem}.tif"
                    save_image(img16, str(p_tif), dpi=res.dpi)
                    saved_paths.append(str(p_tif))
                if fmt in ("jpg", "both"):
                    img8 = develop_film_frame(res.rgb, params, raw_ir=res.ir, dpi=res.dpi, output_16bit=False)
                    p_jpg = out_dir / f"{stem}.jpg"
                    save_image(img8, str(p_jpg), dpi=res.dpi, jpg_quality=95)
                    saved_paths.append(str(p_jpg))
                if fmt in ("linear_tif", "linear_both"):
                    lin16 = prepare_linear_raw_frame(
                        res.rgb,
                        rotation_deg=params.rotation_deg,
                        flip_horizontal=params.flip_horizontal,
                    )
                    p_lin = out_dir / f"{stem}_linear.tif"
                    save_image(lin16, str(p_lin), dpi=res.dpi)
                    saved_paths.append(str(p_lin))
                    if fmt == "linear_both":
                        img16 = develop_film_frame(res.rgb, params, raw_ir=res.ir, dpi=res.dpi, output_16bit=True)
                        p_tif = out_dir / f"{stem}.tif"
                        save_image(img16, str(p_tif), dpi=res.dpi)
                        saved_paths.append(str(p_tif))

                self.frameExported.emit(frame_idx, ", ".join(saved_paths))
            except Exception as exc:
                self.exportFailed.emit(frame_idx, str(exc))
