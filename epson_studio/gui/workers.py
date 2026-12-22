# SPDX-License-Identifier: GPL-3.0-or-later
"""Background QThread workers for Epson scanning, live Tab 2 preview, and FIFO file export."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
import queue
import threading
import time
from typing import Any, Optional

import numpy as np
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QWidget

from ..esci2 import resolve_option_unit_optics
from ..frame_geometry import (
    DEFAULT_MAX_BATCH_CHUNK_FRAMES,
    DEFAULT_RGB_BATCH_BUDGET_BYTES,
    ScanCoordinateError,
    extract_rotated_scan_result,
    plan_two_phase_ir_chunks,
    validate_rotated_frame_scan_window,
)
from ..ir_preview import (
    build_preview_proxy,
    compute_proxy_ir_entry,
    format_ir_mask_label,
    ir_to_u8,
    render_ir_mask_overlay,
)
from ..models import FrameBox, ScanResult
from ..processing import (
    RenderParams,
    append_scan_debug_log,
    apply_frame_orientation,
    compute_raw_ir_stats,
    develop_film_frame,
    prepare_linear_raw_frame,
    save_image,
    save_raw_ir_dump,
)


class FlatbedScanWorker(QThread):
    """Background worker executing Epson flatbed/TPU I/O off the UI thread."""

    INTER_FRAME_EXPORT_SETTLE_S: float = 1.5
    RGB_PHASE_INTER_FRAME_SETTLE_S: float = 0.35
    TWO_PHASE_RGB_BUDGET_BYTES: int = DEFAULT_RGB_BATCH_BUDGET_BYTES
    TWO_PHASE_MAX_CHUNK_FRAMES: int = DEFAULT_MAX_BATCH_CHUNK_FRAMES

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
        export_worker: Optional["ExportWorker"] = None,
        export_sync_event: Optional[threading.Event] = None,
        inter_frame_delay_s: Optional[float] = None,
        rgb_budget_bytes: Optional[int] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.scanner = scanner
        self.action = action
        self.frames = frames or []
        self.scan_cfg = scan_cfg or {}
        self.usb_lock = usb_lock
        self._export_worker = export_worker
        self._export_sync_event = export_sync_event
        self._inter_frame_delay_s = inter_frame_delay_s
        self._rgb_budget_bytes = rgb_budget_bytes
        self.cancel_event = threading.Event()

    def cancel(self, force_abort_io: bool = False) -> None:
        self.cancel_event.set()
        if force_abort_io:
            try:
                self.scanner.cancel_pending_io()
            except Exception:
                pass

    def _emit_prog(self, frac: float, msg: str) -> None:
        self.progressChanged.emit(max(0, min(100, int(round(frac * 100)))), msg)

    def _wait_export_and_settle(self, prog_frac: float, label: str) -> None:
        self._emit_prog(prog_frac, label)
        if self._export_sync_event is not None:
            for _ in range(60):
                if self.cancel_event.is_set():
                    raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")
                if self._export_sync_event.wait(0.05):
                    break
        if self._export_worker is not None:
            self._export_worker.wait_until_idle(timeout_s=120.0, cancel_event=self.cancel_event)
        settle_s = (
            self.INTER_FRAME_EXPORT_SETTLE_S
            if self._inter_frame_delay_s is None
            else max(0.0, float(self._inter_frame_delay_s))
        )
        if settle_s > 0.0 and self.cancel_event.wait(settle_s):
            raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")

    def run(self) -> None:
        if self.usb_lock is not None:
            with self.usb_lock:
                self._run_locked()
        else:
            self._run_locked()

    def _run_locked(self) -> None:
        try:
            option_unit = str(self.scan_cfg.get("option_unit", "tpu"))
            optics = resolve_option_unit_optics(option_unit)
            lens_hint = f"[{optics.active_lens} · 초점 {optics.focus_plane_mm:.1f}mm]"

            if self.action == "diagnostics":
                self._emit_prog(0.2, "Epson 평판 스캐너 연결 및 TPU 상태 확인 중...")
                diag = self.scanner.collect_diagnostics()
                self.diagnosticsReady.emit(diag)
                self._emit_prog(1.0, "진단 완료")
                self.finishedTask.emit(self.action, True, f"연결 완료: {diag.model_name}")
            elif self.action == "overview":
                dpi = int(self.scan_cfg.get("overview_dpi", 150))
                film_type = str(self.scan_cfg.get("film_type", "color_negative"))
                res = self.scanner.scan_overview(
                    dpi=dpi,
                    film_type=film_type,
                    cancel_event=self.cancel_event,
                    progress_cb=lambda f, m: self._emit_prog(f, f"{lens_hint} {m}"),
                    option_unit=optics.option_unit,
                )
                self.overviewReady.emit(res)
                self._emit_prog(1.0, f"평판 전체 프리뷰 완료 {lens_hint}")
                self.finishedTask.emit(
                    self.action,
                    True,
                    f"평판 전체 프리뷰 완료 {lens_hint} ({res.width_px}x{res.height_px}, {res.elapsed_s:.2f}s)",
                )
            elif self.action == "scan_frames":
                total = len(self.frames)
                dpi = int(self.scan_cfg.get("dpi", 2400))
                include_ir = bool(self.scan_cfg.get("include_ir", True)) and optics.supports_ir
                film_type = str(self.scan_cfg.get("film_type", "color_negative"))
                area_w_mm, area_h_mm = self.scanner.area_bounds_mm(optics.option_unit)

                # Validate every frame upfront so invalid coordinates never trigger hardware I/O.
                validated: list[tuple[FrameBox, tuple[float, float, float, float]]] = []
                for box in self.frames:
                    try:
                        win_mm = validate_rotated_frame_scan_window(
                            box,
                            area_w_mm,
                            area_h_mm,
                            dpi,
                            option_unit=optics.option_unit,
                        )
                    except ScanCoordinateError as exc:
                        err_msg = f"[좌표 안전차단] {exc}"
                        append_scan_debug_log(
                            "epson_worker_coord_interlock",
                            {
                                "option_unit": optics.option_unit,
                                "area_w_mm": area_w_mm,
                                "area_h_mm": area_h_mm,
                                "frame_index": box.index,
                                "x_mm": box.x_mm,
                                "y_mm": box.y_mm,
                                "w_mm": box.w_mm,
                                "h_mm": box.h_mm,
                                "rotation_deg": getattr(box, "rotation_deg", 0.0),
                                "dpi": dpi,
                                "error": str(exc),
                            },
                        )
                        self._emit_prog(0.0, err_msg)
                        self.finishedTask.emit(self.action, False, err_msg)
                        return
                    validated.append((box, win_mm))

                use_two_phase = include_ir and total >= 2 and hasattr(self.scanner, "scan_window_ir_only")
                if not use_two_phase:
                    for idx, (box, (sx, sy, sw, sh)) in enumerate(validated):
                        if self.cancel_event.is_set():
                            raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")

                        def sub_cb(frac: float, msg: str, i: int = idx, fnum: int = box.index) -> None:
                            self._emit_prog(
                                (i + frac) / max(1, total),
                                f"[F{fnum} ({i + 1}/{total})] {lens_hint} {msg}",
                            )

                        rot_deg = float(getattr(box, "rotation_deg", 0.0) or 0.0)
                        res = self.scanner.scan_window(
                            x_mm=sx,
                            y_mm=sy,
                            w_mm=sw,
                            h_mm=sh,
                            dpi=dpi,
                            bit_depth=16,
                            include_ir=include_ir,
                            film_type=film_type,
                            cancel_event=self.cancel_event,
                            progress_cb=sub_cb,
                            option_unit=optics.option_unit,
                        )
                        if abs(rot_deg) >= 1e-4:
                            res = extract_rotated_scan_result(res, box)
                        if self._export_sync_event is not None:
                            self._export_sync_event.clear()
                        self.frameScanned.emit(box.index, res)
                        if idx < total - 1:
                            self._wait_export_and_settle(
                                (idx + 1) / max(1, total),
                                f"[F{box.index} ({idx + 1}/{total})] 직전 컷 현상·저장 완료 및 USB 안정화 대기 중...",
                            )
                else:
                    budget = (
                        self.TWO_PHASE_RGB_BUDGET_BYTES
                        if self._rgb_budget_bytes is None
                        else max(1, int(self._rgb_budget_bytes))
                    )
                    chunks = plan_two_phase_ir_chunks(
                        [win for _, win in validated],
                        dpi,
                        budget_bytes=budget,
                        max_chunk_frames=self.TWO_PHASE_MAX_CHUNK_FRAMES,
                    )
                    done_before_chunk = 0
                    for chunk_idx, chunk in enumerate(chunks):
                        chunk_tag = f"묶음 {chunk_idx + 1}/{len(chunks)} · " if len(chunks) > 1 else ""
                        if len(chunk) == 1:
                            pos = chunk[0]
                            box, (sx, sy, sw, sh) = validated[pos]
                            if self.cancel_event.is_set():
                                raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")

                            def single_cb(frac: float, msg: str, base: int = done_before_chunk, fnum: int = box.index, tag: str = chunk_tag) -> None:
                                self._emit_prog(
                                    (base + frac) / max(1, total),
                                    f"[{tag}F{fnum}] {lens_hint} {msg}",
                                )

                            rot_deg = float(getattr(box, "rotation_deg", 0.0) or 0.0)
                            res = self.scanner.scan_window(
                                x_mm=sx,
                                y_mm=sy,
                                w_mm=sw,
                                h_mm=sh,
                                dpi=dpi,
                                bit_depth=16,
                                include_ir=True,
                                film_type=film_type,
                                cancel_event=self.cancel_event,
                                progress_cb=single_cb,
                                option_unit=optics.option_unit,
                            )
                            if abs(rot_deg) >= 1e-4:
                                res = extract_rotated_scan_result(res, box)
                            if self._export_sync_event is not None:
                                self._export_sync_event.clear()
                            self.frameScanned.emit(box.index, res)
                            if chunk_idx < len(chunks) - 1:
                                self._wait_export_and_settle(
                                    (done_before_chunk + 1) / max(1, total),
                                    f"[{chunk_tag}F{box.index}] 직전 컷 현상·저장 완료 및 USB 안정화 대기 중...",
                                )
                        else:
                            rgb_cache: dict[int, ScanResult] = {}
                            try:
                                # Phase 1: continuous RGB sweep for this chunk (no IR->RGB lamp re-warmup)
                                for local_i, pos in enumerate(chunk):
                                    if self.cancel_event.is_set():
                                        raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")
                                    box, (sx, sy, sw, sh) = validated[pos]

                                    def rgb_cb(
                                        frac: float,
                                        msg: str,
                                        base: int = done_before_chunk,
                                        li: int = local_i,
                                        clen: int = len(chunk),
                                        fnum: int = box.index,
                                        tag: str = chunk_tag,
                                    ) -> None:
                                        self._emit_prog(
                                            (base + (li + frac) * 0.65) / max(1, total),
                                            f"[{tag}1단계 RGB {li + 1}/{clen} · F{fnum}] {lens_hint} {msg}",
                                        )

                                    rgb_cache[pos] = self.scanner.scan_window(
                                        x_mm=sx,
                                        y_mm=sy,
                                        w_mm=sw,
                                        h_mm=sh,
                                        dpi=dpi,
                                        bit_depth=16,
                                        include_ir=False,
                                        film_type=film_type,
                                        cancel_event=self.cancel_event,
                                        progress_cb=rgb_cb,
                                        option_unit=optics.option_unit,
                                    )
                                    if local_i < len(chunk) - 1:
                                        rgb_settle = (
                                            self.RGB_PHASE_INTER_FRAME_SETTLE_S
                                            if self._inter_frame_delay_s is None
                                            else min(self.RGB_PHASE_INTER_FRAME_SETTLE_S, max(0.0, float(self._inter_frame_delay_s)))
                                        )
                                        if rgb_settle > 0.0 and self.cancel_event.wait(rgb_settle):
                                            raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")

                                # Phase 2: single switch to IR lamp for this chunk + immediate RGB cache release
                                for local_i, pos in enumerate(chunk):
                                    if self.cancel_event.is_set():
                                        raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")
                                    box, (sx, sy, sw, sh) = validated[pos]
                                    target_shape = rgb_cache[pos].rgb.shape[:2]

                                    def ir_cb(
                                        frac: float,
                                        msg: str,
                                        base: int = done_before_chunk,
                                        li: int = local_i,
                                        clen: int = len(chunk),
                                        fnum: int = box.index,
                                        tag: str = chunk_tag,
                                    ) -> None:
                                        self._emit_prog(
                                            (base + clen * 0.65 + (li + frac) * 0.35) / max(1, total),
                                            f"[{tag}2단계 IR {li + 1}/{clen} · F{fnum}] {lens_hint} {msg}",
                                        )

                                    t_ir0 = time.monotonic()
                                    ir = self.scanner.scan_window_ir_only(
                                        x_mm=sx,
                                        y_mm=sy,
                                        w_mm=sw,
                                        h_mm=sh,
                                        dpi=dpi,
                                        target_shape=target_shape,
                                        film_type=film_type,
                                        cancel_event=self.cancel_event,
                                        progress_cb=ir_cb,
                                        option_unit=optics.option_unit,
                                    )
                                    rgb_res = rgb_cache.pop(pos)
                                    res = replace(
                                        rgb_res,
                                        ir=ir,
                                        elapsed_s=float(rgb_res.elapsed_s) + (time.monotonic() - t_ir0),
                                    )
                                    rot_deg = float(getattr(box, "rotation_deg", 0.0) or 0.0)
                                    if abs(rot_deg) >= 1e-4:
                                        res = extract_rotated_scan_result(res, box)
                                    if self._export_sync_event is not None:
                                        self._export_sync_event.clear()
                                    self.frameScanned.emit(box.index, res)
                                    is_last_overall = (chunk_idx == len(chunks) - 1) and (local_i == len(chunk) - 1)
                                    if not is_last_overall:
                                        self._wait_export_and_settle(
                                            (done_before_chunk + len(chunk) * 0.65 + (local_i + 1) * 0.35) / max(1, total),
                                            f"[{chunk_tag}F{box.index}] 직전 컷 현상·저장 완료 및 USB 안정화 대기 중...",
                                        )
                            finally:
                                rgb_cache.clear()
                        done_before_chunk += len(chunk)

                self._emit_prog(1.0, f"스캔 완료 {lens_hint}")
                self.finishedTask.emit(self.action, True, f"{total}개 프레임 스캔 완료 {lens_hint}")
        except InterruptedError as exc:
            self.finishedTask.emit(self.action, False, str(exc))
        except Exception as exc:
            self.finishedTask.emit(self.action, False, f"오류: {exc}")


class DevelopPreviewWorker(QThread):
    """Latest-wins background worker for responsive Tab 2 develop & IR preview."""

    previewReady = pyqtSignal(int, int, object, object, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending: Optional[tuple[int, int, np.ndarray, Optional[np.ndarray], int, RenderParams, str]] = None
        self._stop = False
        self._proxy_cache: dict[int, tuple[int, tuple[np.ndarray, Optional[np.ndarray], int]]] = {}
        self._ir_cache: OrderedDict[tuple[int, int, str, int], dict[str, Any]] = OrderedDict()

    def _get_proxy(
        self,
        frame_index: int,
        rgb: np.ndarray,
        ir: Optional[np.ndarray],
        dpi: int,
    ) -> tuple[np.ndarray, Optional[np.ndarray], int]:
        cached = self._proxy_cache.get(frame_index)
        if cached is not None and cached[0] == id(rgb):
            return cached[1]
        proxy = build_preview_proxy(rgb, ir, dpi, max_dim=2400)
        self._proxy_cache[frame_index] = (id(rgb), proxy)
        return proxy

    def _get_ir_entry(
        self,
        frame_index: int,
        rgb: np.ndarray,
        p_rgb: np.ndarray,
        p_ir: np.ndarray,
        p_dpi: int,
        params: RenderParams,
    ) -> dict[str, Any]:
        key = (frame_index, id(rgb), str(params.film_type), int(round(float(params.ir_sensitivity) * 100)))
        if key in self._ir_cache:
            self._ir_cache.move_to_end(key)
            return self._ir_cache[key]
        entry = compute_proxy_ir_entry(p_rgb, p_ir, p_dpi, params)
        self._ir_cache[key] = entry
        while len(self._ir_cache) > 6:
            self._ir_cache.popitem(last=False)
        return entry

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
                p_rgb, p_ir, p_dpi = self._get_proxy(frame_index, rgb, ir, dpi)
                info: dict[str, Any] = {"proxy_dpi": p_dpi, "ir_label": None}
                if view_mode == "negative":
                    disp = (p_rgb >> 8).astype(np.uint8) if p_rgb.dtype == np.uint16 else p_rgb.astype(np.uint8)
                    disp = apply_frame_orientation(
                        disp,
                        rotation_deg=params.rotation_deg,
                        fine_rotation_deg=params.fine_rotation_deg,
                        flip_horizontal=params.flip_horizontal,
                        border_mode=params.rotation_crop_mode,
                    )
                elif view_mode == "ir_mask":
                    if p_ir is None or p_ir.size == 0:
                        disp = np.zeros((p_rgb.shape[0], p_rgb.shape[1], 3), dtype=np.uint8)
                        info["ir_label"] = "IR 마스크: IR 데이터 없음"
                    elif not params.ir_dust_removal:
                        ir_u8 = ir_to_u8(p_ir)
                        disp = np.stack([ir_u8, ir_u8, ir_u8], axis=-1)
                        info["ir_label"] = "IR 마스크: IR 제거 꺼짐"
                    elif str(params.film_type) == "bw_negative":
                        ir_u8 = ir_to_u8(p_ir)
                        disp = np.stack([ir_u8, ir_u8, ir_u8], axis=-1)
                        info["ir_label"] = "IR 마스크: 흑백 네거티브는 IR 미지원"
                    else:
                        entry = self._get_ir_entry(frame_index, rgb, p_rgb, p_ir, p_dpi, params)
                        ir_u8 = entry.get("ir_aligned_u8")
                        if ir_u8 is None:
                            ir_u8 = ir_to_u8(p_ir)
                        disp = render_ir_mask_overlay(ir_u8, entry.get("defect_mask"))
                        info["ir_label"] = format_ir_mask_label(entry.get("defect_mask"), entry.get("diag"))
                        append_scan_debug_log(
                            "epson_preview_ir_diag",
                            {
                                "frame": frame_index,
                                "proxy_dpi": p_dpi,
                                "film_type": params.film_type,
                                "sensitivity": params.ir_sensitivity,
                                "ir_label": info["ir_label"],
                                "diag": entry.get("diag"),
                            },
                        )
                    disp = apply_frame_orientation(
                        disp,
                        rotation_deg=params.rotation_deg,
                        fine_rotation_deg=params.fine_rotation_deg,
                        flip_horizontal=params.flip_horizontal,
                        border_mode=params.rotation_crop_mode,
                    )
                else:
                    ir_state = None
                    use_ir = (
                        bool(params.ir_dust_removal)
                        and p_ir is not None
                        and p_ir.size > 0
                        and str(params.film_type) != "bw_negative"
                    )
                    if use_ir:
                        entry = self._get_ir_entry(frame_index, rgb, p_rgb, p_ir, p_dpi, params)
                        ir_state = entry.get("ir_state")
                        info["ir_label"] = format_ir_mask_label(entry.get("defect_mask"), entry.get("diag"))
                    disp = develop_film_frame(
                        p_rgb,
                        params,
                        raw_ir=None if ir_state is not None else p_ir,
                        dpi=p_dpi,
                        output_16bit=False,
                        ir_state=ir_state,
                    )
                self.previewReady.emit(gen, frame_index, disp, None, info)
            except Exception as exc:
                self.previewReady.emit(gen, frame_index, None, str(exc), {})


class ExportWorker(QThread):
    """FIFO background worker exporting 16-bit TIFF, 8-bit JPEG, or 16-bit Linear Raw TIFF."""

    frameExported = pyqtSignal(int, str)
    exportFailed = pyqtSignal(int, str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._queue: queue.Queue[Optional[dict[str, Any]]] = queue.Queue()
        self._state_lock = threading.Lock()
        self._pending_jobs = 0
        self._idle_event = threading.Event()
        self._idle_event.set()

    def enqueue(self, job: dict[str, Any]) -> None:
        with self._state_lock:
            self._pending_jobs += 1
            self._idle_event.clear()
        self._queue.put(job)

    def wait_until_idle(
        self,
        timeout_s: float = 120.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> bool:
        """Block until all queued export jobs complete, raising InterruptedError if cancelled."""
        import time as _time

        deadline = _time.monotonic() + max(0.0, float(timeout_s))
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("사용자 요청으로 스캔이 중단되었습니다.")
            if self._idle_event.wait(0.1):
                return True
            if _time.monotonic() >= deadline:
                return False

    def stop(self) -> None:
        self._queue.put(None)

    def run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                with self._state_lock:
                    self._pending_jobs = 0
                    self._idle_event.set()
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
                jpeg_quality: int = max(1, min(100, int(job.get("jpeg_quality", 100))))
                prevent_overwrite: bool = bool(job.get("prevent_overwrite", True))
                dump_raw_ir: bool = bool(job.get("dump_raw_ir", False))

                base_stem = f"{prefix}_F{save_num:02d}"
                stem = base_stem
                if prevent_overwrite:
                    suffix_num = 1
                    while True:
                        candidates: list[Path] = []
                        if fmt in ("tif", "both", "linear_both"):
                            candidates.append(out_dir / f"{stem}.tif")
                        if fmt in ("jpg", "both"):
                            candidates.append(out_dir / f"{stem}.jpg")
                        if fmt in ("linear_tif", "linear_both"):
                            candidates.append(out_dir / f"{stem}_linear.tif")
                        if not any(p.exists() for p in candidates):
                            break
                        suffix_num += 1
                        stem = f"{base_stem}_{suffix_num}"

                ir_diag: dict[str, Any] = {}
                mem_note = ""

                def _develop_with_fallback(output_16bit: bool) -> np.ndarray:
                    nonlocal mem_note
                    try:
                        return develop_film_frame(
                            res.rgb,
                            params,
                            raw_ir=res.ir,
                            dpi=res.dpi,
                            output_16bit=output_16bit,
                            ir_diag=ir_diag,
                        )
                    except MemoryError:
                        if params.ir_dust_removal:
                            mem_note = " (메모리 부족으로 IR 생략)"
                            fallback_params = replace(params, ir_dust_removal=False)
                            return develop_film_frame(
                                res.rgb,
                                fallback_params,
                                raw_ir=None,
                                dpi=res.dpi,
                                output_16bit=output_16bit,
                            )
                        raise

                saved_paths: list[str] = []
                if fmt in ("tif", "both"):
                    img16 = _develop_with_fallback(True)
                    p_tif = out_dir / f"{stem}.tif"
                    save_image(img16, str(p_tif), dpi=res.dpi)
                    saved_paths.append(str(p_tif))
                if fmt in ("jpg", "both"):
                    img8 = _develop_with_fallback(False)
                    p_jpg = out_dir / f"{stem}.jpg"
                    save_image(img8, str(p_jpg), dpi=res.dpi, jpeg_quality=jpeg_quality)
                    saved_paths.append(str(p_jpg))
                if fmt in ("linear_tif", "linear_both"):
                    lin16 = prepare_linear_raw_frame(
                        res.rgb,
                        rotation_deg=params.rotation_deg,
                        flip_horizontal=params.flip_horizontal,
                        fine_rotation_deg=params.fine_rotation_deg,
                        border_mode=params.rotation_crop_mode,
                    )
                    p_lin = out_dir / f"{stem}_linear.tif"
                    save_image(lin16, str(p_lin), dpi=res.dpi)
                    saved_paths.append(str(p_lin))
                    if fmt == "linear_both":
                        img16 = _develop_with_fallback(True)
                        p_tif = out_dir / f"{stem}.tif"
                        save_image(img16, str(p_tif), dpi=res.dpi)
                        saved_paths.append(str(p_tif))

                lock_cfg = params.locked_calibration if isinstance(params.locked_calibration, dict) else None
                log_payload: dict[str, Any] = {
                    "frame": frame_idx,
                    "stem": stem,
                    "dpi": res.dpi,
                    "film_type": params.film_type,
                    "rotation_deg": int(params.rotation_deg),
                    "fine_rotation_deg": float(params.fine_rotation_deg),
                    "color_lock": lock_cfg is not None,
                    "ir_dust_removal": params.ir_dust_removal,
                    "raw_ir_stats": compute_raw_ir_stats(res.ir),
                    "ir_diag": ir_diag,
                }
                if lock_cfg is not None:
                    log_payload["lock_cal"] = {
                        k: [round(float(v), 4) for v in lock_cfg[k]]
                        for k in ("base_rgb_norm", "d_low", "d_high")
                        if k in lock_cfg
                    }
                append_scan_debug_log("export_ir_diag", log_payload)
                if dump_raw_ir:
                    dump_dir = out_dir / "ir_raw_dumps"
                    dumped = save_raw_ir_dump(
                        res.rgb,
                        res.ir,
                        params,
                        dump_dir,
                        stem,
                        scan_meta={"dpi": res.dpi, "frame_index": frame_idx, "save_num": save_num},
                        ir_diag=ir_diag,
                    )
                    saved_paths.extend(str(dump_dir / name) for name in dumped)

                self.frameExported.emit(frame_idx, ", ".join(saved_paths) + mem_note)
            except Exception as exc:
                self.exportFailed.emit(frame_idx, str(exc))
            finally:
                with self._state_lock:
                    self._pending_jobs = max(0, self._pending_jobs - 1)
                    if self._pending_jobs == 0:
                        self._idle_event.set()
