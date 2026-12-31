# SPDX-License-Identifier: GPL-3.0-or-later
"""Background QThread workers for Epson scanning, live Tab 2 preview, and FIFO file export."""
from __future__ import annotations

from collections import OrderedDict
import contextlib
import ctypes
from dataclasses import replace
import gc
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Optional

import numpy as np
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QWidget

from ..esci2 import resolve_option_unit_optics
from ..i18n import LocalizedStr, tr
from ..frame_geometry import (
    DEFAULT_MAX_BATCH_CHUNK_FRAMES,
    DEFAULT_NON_IR_STRIP_BUDGET_BYTES,
    DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM,
    DEFAULT_RGB_BATCH_BUDGET_BYTES,
    DEFAULT_STRIP_ONESHOT_BUDGET_BYTES,
    ScanCoordinateError,
    StripScanGroup,
    extract_rotated_scan_result,
    plan_two_phase_ir_chunks,
    plan_vertical_strip_groups,
    slice_scan_result_from_strip,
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


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


@contextlib.contextmanager
def _keep_windows_system_awake():
    """Prevent Windows system sleep/USB idle during active high-DPI scanning."""
    if sys.platform != "win32":
        yield
        return
    k32 = getattr(getattr(ctypes, "windll", None), "kernel32", None)
    fn = getattr(k32, "SetThreadExecutionState", None) if k32 is not None else None
    if fn is None:
        yield
        return
    try:
        fn(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    except Exception:
        pass
    try:
        yield
    finally:
        try:
            fn(_ES_CONTINUOUS)
        except Exception:
            pass


class FlatbedScanWorker(QThread):
    """Background worker executing Epson flatbed/TPU I/O off the UI thread."""

    INTER_FRAME_EXPORT_SETTLE_S: float = 1.5
    RGB_PHASE_INTER_FRAME_SETTLE_S: float = 0.35
    TWO_PHASE_RGB_BUDGET_BYTES: int = DEFAULT_RGB_BATCH_BUDGET_BYTES
    TWO_PHASE_MAX_CHUNK_FRAMES: int = DEFAULT_MAX_BATCH_CHUNK_FRAMES
    STRIP_ONESHOT_BUDGET_BYTES: int = DEFAULT_STRIP_ONESHOT_BUDGET_BYTES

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
        strip_oneshot: Optional[bool] = None,
        strip_budget_bytes: Optional[int] = None,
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
        self._strip_oneshot = strip_oneshot
        self._strip_budget_bytes = strip_budget_bytes
        self.cancel_event = threading.Event()
        self.last_progress_entry: Optional[str] = None
        self.last_finished_entry: Optional[str] = None

    def cancel(self, force_abort_io: bool = False) -> None:
        self.cancel_event.set()
        if force_abort_io:
            try:
                self.scanner.cancel_pending_io()
            except Exception:
                pass

    def _emit_prog(self, frac: float, msg: str) -> None:
        self.last_progress_entry = msg
        self.progressChanged.emit(max(0, min(100, int(round(frac * 100)))), msg)

    def _emit_finished(self, action: str, ok: bool, msg: str) -> None:
        self.last_finished_entry = msg
        self.finishedTask.emit(action, ok, msg)

    def _wait_export_and_settle(self, prog_frac: float, label: str) -> None:
        self._emit_prog(prog_frac, label)
        if self._export_sync_event is not None:
            for _ in range(60):
                if self.cancel_event.is_set():
                    raise InterruptedError(tr("worker.cancelled"))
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
            raise InterruptedError(tr("worker.cancelled"))

    def _emit_strip_group_results(
        self,
        group: StripScanGroup,
        strip_res: ScanResult,
        validated: list[tuple[FrameBox, tuple[float, float, float, float]]],
        *,
        wait_after_all: bool,
        prog_frac: float,
        prog_label: str,
    ) -> None:
        if len(group.frame_positions) == 1:
            box, _ = validated[group.frame_positions[0]]
            rot_deg = float(getattr(box, "rotation_deg", 0.0) or 0.0)
            res = extract_rotated_scan_result(strip_res, box) if abs(rot_deg) >= 1e-4 else strip_res
            if self._export_sync_event is not None:
                self._export_sync_event.clear()
            self.frameScanned.emit(box.index, res)
        else:
            sliced: list[tuple[int, ScanResult]] = []
            for pos in group.frame_positions:
                box, child_win = validated[pos]
                child_res = slice_scan_result_from_strip(strip_res, child_win)
                rot_deg = float(getattr(box, "rotation_deg", 0.0) or 0.0)
                if abs(rot_deg) >= 1e-4:
                    child_res = extract_rotated_scan_result(child_res, box)
                sliced.append((box.index, child_res))
            del strip_res
            for i_s, (fnum, child_res) in enumerate(sliced):
                if self._export_sync_event is not None:
                    self._export_sync_event.clear()
                self.frameScanned.emit(fnum, child_res)
                if i_s < len(sliced) - 1 and self._export_sync_event is not None:
                    for _ in range(60):
                        if self.cancel_event.is_set():
                            raise InterruptedError(tr("worker.cancelled"))
                        if self._export_sync_event.wait(0.05):
                            break
        if wait_after_all:
            self._wait_export_and_settle(prog_frac, prog_label)

    def run(self) -> None:
        keep_awake = (
            _keep_windows_system_awake()
            if self.action in ("overview", "scan_frames")
            else contextlib.nullcontext()
        )
        with keep_awake:
            if self.usb_lock is not None:
                with self.usb_lock:
                    self._run_locked()
            else:
                self._run_locked()

    def _run_locked(self) -> None:
        try:
            option_unit = str(self.scan_cfg.get("option_unit", "tpu"))
            optics = resolve_option_unit_optics(option_unit)
            lens_hint = tr("worker.lens_hint", lens=optics.active_lens, focus_mm=optics.focus_plane_mm)

            if self.action == "diagnostics":
                self._emit_prog(0.2, tr("worker.diag_connecting"))
                diag = self.scanner.collect_diagnostics()
                self.diagnosticsReady.emit(diag)
                self._emit_prog(1.0, tr("worker.diag_done"))
                self._emit_finished(self.action, True, tr("worker.diag_connected", model=diag.model_name))
            elif self.action == "overview":
                dpi = int(self.scan_cfg.get("overview_dpi", 150))
                film_type = str(self.scan_cfg.get("film_type", "color_negative"))
                res = self.scanner.scan_overview(
                    dpi=dpi,
                    film_type=film_type,
                    cancel_event=self.cancel_event,
                    progress_cb=lambda f, m: self._emit_prog(f, tr("worker.prog_overview", lens_hint=lens_hint, msg=m)),
                    option_unit=optics.option_unit,
                )
                self.overviewReady.emit(res)
                self._emit_prog(1.0, tr("worker.overview_done", lens_hint=lens_hint))
                self._emit_finished(
                    self.action,
                    True,
                    tr(
                        "worker.overview_done_detail",
                        lens_hint=lens_hint,
                        w=res.width_px,
                        h=res.height_px,
                        elapsed=res.elapsed_s,
                    ),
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
                        err_msg = tr("worker.interlock_prefix", err=exc)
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
                        self._emit_finished(self.action, False, err_msg)
                        return
                    validated.append((box, win_mm))

                scan_channels = 1 if str(film_type).strip().lower() == "bw_negative" else 3
                use_strip_oneshot = (
                    bool(self.scan_cfg.get("strip_oneshot", True))
                    if self._strip_oneshot is None
                    else bool(self._strip_oneshot)
                )
                if use_strip_oneshot and total >= 2:
                    if self._strip_budget_bytes is not None:
                        strip_budget = max(1, int(self._strip_budget_bytes))
                        strip_max_h_mm: Optional[float] = None
                    elif not include_ir:
                        strip_budget = min(self.STRIP_ONESHOT_BUDGET_BYTES, DEFAULT_NON_IR_STRIP_BUDGET_BYTES)
                        strip_max_h_mm = DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM
                    else:
                        strip_budget = self.STRIP_ONESHOT_BUDGET_BYTES
                        strip_max_h_mm = None
                    groups = plan_vertical_strip_groups(
                        [win for _, win in validated],
                        dpi,
                        area_w_mm,
                        area_h_mm,
                        option_unit=optics.option_unit,
                        budget_bytes=strip_budget,
                        channels=scan_channels,
                        max_height_mm=strip_max_h_mm,
                    )
                else:
                    groups = [StripScanGroup([i], win) for i, (_, win) in enumerate(validated)]

                def _group_label(grp: StripScanGroup) -> str:
                    if len(grp.frame_positions) == 1:
                        return f"F{validated[grp.frame_positions[0]][0].index}"
                    f_nums = [validated[p][0].index for p in grp.frame_positions]
                    return tr("worker.strip_label", start=f_nums[0], end=f_nums[-1], count=len(f_nums))

                total_groups = len(groups)
                use_two_phase = include_ir and total_groups >= 2 and hasattr(self.scanner, "scan_window_ir_only")
                if not use_two_phase:
                    for g_idx, grp in enumerate(groups):
                        if self.cancel_event.is_set():
                            raise InterruptedError(tr("worker.cancelled"))
                        sx, sy, sw, sh = grp.union_window_mm
                        g_lbl = _group_label(grp)

                        def sub_cb(frac: float, msg: str, i: int = g_idx, lbl: str = g_lbl) -> None:
                            self._emit_prog(
                                (i + frac) / max(1, total_groups),
                                tr("worker.prog_group", label=lbl, idx=i + 1, total=total_groups, lens_hint=lens_hint, msg=msg),
                            )

                        strip_res = self.scanner.scan_window(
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
                        self._emit_strip_group_results(
                            grp,
                            strip_res,
                            validated,
                            wait_after_all=(g_idx < total_groups - 1),
                            prog_frac=(g_idx + 1) / max(1, total_groups),
                            prog_label=tr("worker.wait_export_settle", label=f"{g_lbl} ({g_idx + 1}/{total_groups})"),
                        )
                else:
                    budget = (
                        self.TWO_PHASE_RGB_BUDGET_BYTES
                        if self._rgb_budget_bytes is None
                        else max(1, int(self._rgb_budget_bytes))
                    )
                    chunks = plan_two_phase_ir_chunks(
                        [g.union_window_mm for g in groups],
                        dpi,
                        budget_bytes=budget,
                        max_chunk_frames=self.TWO_PHASE_MAX_CHUNK_FRAMES,
                        channels=scan_channels,
                    )
                    done_before_chunk = 0
                    for chunk_idx, chunk in enumerate(chunks):
                        chunk_tag = tr("worker.chunk_tag", idx=chunk_idx + 1, total=len(chunks)) if len(chunks) > 1 else ""
                        if len(chunk) == 1:
                            grp = groups[chunk[0]]
                            if self.cancel_event.is_set():
                                raise InterruptedError(tr("worker.cancelled"))
                            sx, sy, sw, sh = grp.union_window_mm
                            g_lbl = _group_label(grp)

                            def single_cb(
                                frac: float,
                                msg: str,
                                base: int = done_before_chunk,
                                lbl: str = g_lbl,
                                tag: str = chunk_tag,
                            ) -> None:
                                self._emit_prog(
                                    (base + frac) / max(1, total_groups),
                                    tr("worker.prog_chunk_group", tag=tag, label=lbl, lens_hint=lens_hint, msg=msg),
                                )

                            strip_res = self.scanner.scan_window(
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
                            self._emit_strip_group_results(
                                grp,
                                strip_res,
                                validated,
                                wait_after_all=(chunk_idx < len(chunks) - 1),
                                prog_frac=(done_before_chunk + 1) / max(1, total_groups),
                                prog_label=tr("worker.wait_export_settle", label=f"{chunk_tag}{g_lbl}"),
                            )
                        else:
                            rgb_cache: dict[int, ScanResult] = {}
                            try:
                                # Phase 1: continuous RGB sweep for this chunk (no IR->RGB lamp re-warmup)
                                for local_i, g_pos in enumerate(chunk):
                                    if self.cancel_event.is_set():
                                        raise InterruptedError(tr("worker.cancelled"))
                                    grp = groups[g_pos]
                                    sx, sy, sw, sh = grp.union_window_mm
                                    g_lbl = _group_label(grp)

                                    def rgb_cb(
                                        frac: float,
                                        msg: str,
                                        base: int = done_before_chunk,
                                        li: int = local_i,
                                        clen: int = len(chunk),
                                        lbl: str = g_lbl,
                                        tag: str = chunk_tag,
                                    ) -> None:
                                        self._emit_prog(
                                            (base + (li + frac) * 0.65) / max(1, total_groups),
                                            tr(
                                                "worker.phase1_rgb",
                                                tag=tag,
                                                idx=li + 1,
                                                total=clen,
                                                label=lbl,
                                                lens_hint=lens_hint,
                                                msg=msg,
                                            ),
                                        )

                                    rgb_cache[g_pos] = self.scanner.scan_window(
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
                                            else min(
                                                self.RGB_PHASE_INTER_FRAME_SETTLE_S,
                                                max(0.0, float(self._inter_frame_delay_s)),
                                            )
                                        )
                                        if rgb_settle > 0.0 and self.cancel_event.wait(rgb_settle):
                                            raise InterruptedError(tr("worker.cancelled"))

                                # Phase 2: single switch to IR lamp for this chunk + immediate RGB cache release
                                for local_i, g_pos in enumerate(chunk):
                                    if self.cancel_event.is_set():
                                        raise InterruptedError(tr("worker.cancelled"))
                                    grp = groups[g_pos]
                                    sx, sy, sw, sh = grp.union_window_mm
                                    g_lbl = _group_label(grp)
                                    target_shape = rgb_cache[g_pos].rgb.shape[:2]

                                    def ir_cb(
                                        frac: float,
                                        msg: str,
                                        base: int = done_before_chunk,
                                        li: int = local_i,
                                        clen: int = len(chunk),
                                        lbl: str = g_lbl,
                                        tag: str = chunk_tag,
                                    ) -> None:
                                        self._emit_prog(
                                            (base + clen * 0.65 + (li + frac) * 0.35) / max(1, total_groups),
                                            tr(
                                                "worker.phase2_ir",
                                                tag=tag,
                                                idx=li + 1,
                                                total=clen,
                                                label=lbl,
                                                lens_hint=lens_hint,
                                                msg=msg,
                                            ),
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
                                    rgb_res = rgb_cache.pop(g_pos)
                                    strip_res = replace(
                                        rgb_res,
                                        ir=ir,
                                        elapsed_s=float(rgb_res.elapsed_s) + (time.monotonic() - t_ir0),
                                    )
                                    is_last_overall = (chunk_idx == len(chunks) - 1) and (local_i == len(chunk) - 1)
                                    self._emit_strip_group_results(
                                        grp,
                                        strip_res,
                                        validated,
                                        wait_after_all=(not is_last_overall),
                                        prog_frac=(done_before_chunk + len(chunk) * 0.65 + (local_i + 1) * 0.35) / max(1, total_groups),
                                        prog_label=tr("worker.wait_export_settle", label=f"{chunk_tag}{g_lbl}"),
                                    )
                            finally:
                                rgb_cache.clear()
                        done_before_chunk += len(chunk)

                self._emit_prog(1.0, tr("worker.scan_done", lens_hint=lens_hint))
                self._emit_finished(self.action, True, tr("worker.scan_done_detail", total=total, lens_hint=lens_hint))
        except InterruptedError as exc:
            err_val = exc.args[0] if (exc.args and isinstance(exc.args[0], LocalizedStr)) else str(exc)
            self._emit_finished(self.action, False, err_val)
        except Exception as exc:
            err_val = exc.args[0] if (exc.args and isinstance(exc.args[0], LocalizedStr)) else exc
            self._emit_finished(self.action, False, tr("common.error_prefix", err=err_val))


def _neutral_before_params(params: RenderParams) -> RenderParams:
    """Return neutral base-develop params preserving geometry, IR, film type, and lock."""
    return replace(
        params,
        exposure_ev=0.0,
        contrast=1.0,
        temperature=0.0,
        tint=0.0,
        saturation=1.0,
        sharpness=0.0,
        cmy_c=0,
        cmy_m=0,
        cmy_y=0,
        cmy_d=0,
    )


class DevelopPreviewWorker(QThread):
    """Latest-wins background worker for responsive Tab 2 develop & IR preview."""

    previewReady = pyqtSignal(int, int, object, object, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending: Optional[tuple[int, int, np.ndarray, Optional[np.ndarray], int, RenderParams, str, Any, bool]] = None
        self._stop = False
        self._proxy_cache: dict[int, tuple[Any, tuple[np.ndarray, Optional[np.ndarray], int]]] = {}
        self._ir_cache: OrderedDict[tuple[int, Any, str, int], dict[str, Any]] = OrderedDict()
        self._before_cache: OrderedDict[tuple[Any, ...], np.ndarray] = OrderedDict()

    def _get_before_disp(
        self,
        frame_index: int,
        identity_key: Any,
        p_rgb: np.ndarray,
        p_ir: Optional[np.ndarray],
        p_dpi: int,
        params: RenderParams,
        ir_state: Any,
    ) -> np.ndarray:
        bp = _neutral_before_params(params)
        use_ir = (
            bool(bp.ir_dust_removal)
            and p_ir is not None
            and p_ir.size > 0
            and str(bp.film_type) != "bw_negative"
        )
        key = (
            frame_index,
            identity_key,
            str(bp.film_type),
            use_ir,
            int(round(float(bp.ir_sensitivity) * 100)) if use_ir else 0,
            int(bp.rotation_deg) % 360,
            round(float(bp.fine_rotation_deg), 1),
            bool(bp.flip_horizontal),
            str(bp.rotation_crop_mode),
            bool(bp.slide_auto_levels),
            id(bp.locked_calibration) if bp.locked_calibration is not None else 0,
        )
        if key in self._before_cache:
            self._before_cache.move_to_end(key)
            return self._before_cache[key]
        disp = develop_film_frame(
            p_rgb,
            bp,
            raw_ir=None if ir_state is not None else (p_ir if use_ir else None),
            dpi=p_dpi,
            output_16bit=False,
            ir_state=ir_state if use_ir else None,
        )
        self._before_cache[key] = disp
        while len(self._before_cache) > 4:
            self._before_cache.popitem(last=False)
        return disp

    def _get_proxy(
        self,
        frame_index: int,
        identity_key: Any,
        rgb: np.ndarray,
        ir: Optional[np.ndarray],
        dpi: int,
    ) -> tuple[np.ndarray, Optional[np.ndarray], int]:
        cached = self._proxy_cache.get(frame_index)
        if cached is not None and cached[0] == identity_key:
            return cached[1]
        proxy = build_preview_proxy(rgb, ir, dpi, max_dim=2400)
        self._proxy_cache[frame_index] = (identity_key, proxy)
        return proxy

    def _get_ir_entry(
        self,
        frame_index: int,
        identity_key: Any,
        p_rgb: np.ndarray,
        p_ir: np.ndarray,
        p_dpi: int,
        params: RenderParams,
    ) -> dict[str, Any]:
        key = (frame_index, identity_key, str(params.film_type), int(round(float(params.ir_sensitivity) * 100)))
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
        *,
        cache_key: Optional[Any] = None,
        is_proxy: bool = False,
    ) -> None:
        id_key = cache_key if cache_key is not None else id(rgb)
        with self._lock:
            self._pending = (gen, frame_index, rgb, ir, dpi, replace(params), view_mode, id_key, bool(is_proxy))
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
            gen, frame_index, rgb, ir, dpi, params, view_mode, identity_key, is_proxy = job
            try:
                if is_proxy:
                    p_rgb, p_ir, p_dpi = rgb, ir, max(1, int(dpi))
                else:
                    p_rgb, p_ir, p_dpi = self._get_proxy(frame_index, identity_key, rgb, ir, dpi)
                info: dict[str, Any] = {"proxy_dpi": p_dpi, "ir_label": None}
                if view_mode == "negative":
                    disp = (p_rgb >> 8).astype(np.uint8) if p_rgb.dtype == np.uint16 else p_rgb.astype(np.uint8)
                    if disp.ndim == 2:
                        disp = np.stack([disp, disp, disp], axis=-1)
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
                        info["ir_label"] = tr("ir.mask_no_data")
                    elif not params.ir_dust_removal:
                        ir_u8 = ir_to_u8(p_ir)
                        disp = np.stack([ir_u8, ir_u8, ir_u8], axis=-1)
                        info["ir_label"] = tr("ir.mask_disabled")
                    elif str(params.film_type) == "bw_negative":
                        ir_u8 = ir_to_u8(p_ir)
                        disp = np.stack([ir_u8, ir_u8, ir_u8], axis=-1)
                        info["ir_label"] = tr("ir.mask_bw")
                    else:
                        entry = self._get_ir_entry(frame_index, identity_key, p_rgb, p_ir, p_dpi, params)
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
                elif view_mode == "before":
                    ir_state = None
                    use_ir = (
                        bool(params.ir_dust_removal)
                        and p_ir is not None
                        and p_ir.size > 0
                        and str(params.film_type) != "bw_negative"
                    )
                    if use_ir:
                        entry = self._get_ir_entry(frame_index, identity_key, p_rgb, p_ir, p_dpi, params)
                        ir_state = entry.get("ir_state")
                        info["ir_label"] = format_ir_mask_label(entry.get("defect_mask"), entry.get("diag"))
                    disp = self._get_before_disp(frame_index, identity_key, p_rgb, p_ir, p_dpi, params, ir_state)
                    info["before_disp"] = disp
                else:
                    ir_state = None
                    use_ir = (
                        bool(params.ir_dust_removal)
                        and p_ir is not None
                        and p_ir.size > 0
                        and str(params.film_type) != "bw_negative"
                    )
                    if use_ir:
                        entry = self._get_ir_entry(frame_index, identity_key, p_rgb, p_ir, p_dpi, params)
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
                    info["before_disp"] = self._get_before_disp(
                        frame_index, identity_key, p_rgb, p_ir, p_dpi, params, ir_state
                    )
                self.previewReady.emit(gen, frame_index, disp, None, info)
            except Exception as exc:
                self.previewReady.emit(gen, frame_index, None, str(exc), {})


class ExportWorker(QThread):
    """FIFO background worker exporting 16-bit TIFF, 8-bit JPEG, or 16-bit Linear Raw TIFF."""

    frameExported = pyqtSignal(int, str)
    exportFailed = pyqtSignal(int, str)
    frameStaged = pyqtSignal(int, object)
    stagingFailed = pyqtSignal(int, str)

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
                raise InterruptedError(tr("worker.cancelled"))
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
            mode = str(job.get("mode", "export") or "export")
            large_frame = False
            if mode == "stage_to_queue":
                try:
                    dq = job["disk_queue"]
                    res_in: ScanResult = job["result"]
                    large_frame = True
                    ref = dq.stage_frame(
                        frame_idx,
                        res_in,
                        film_type=str(job.get("film_type", "color_negative")),
                        view_rotation_deg=int(job.get("view_rotation_deg", 270)),
                        view_flip_h=bool(job.get("view_flip_h", False)),
                        locked_calibration=job.get("locked_calibration"),
                    )
                    self.frameStaged.emit(frame_idx, ref)
                except Exception as exc:
                    self.stagingFailed.emit(frame_idx, str(exc))
                finally:
                    job = None
                    if "res_in" in locals():
                        res_in = None  # type: ignore[assignment]
                    if large_frame:
                        gc.collect()
                    with self._state_lock:
                        self._pending_jobs = max(0, self._pending_jobs - 1)
                        if self._pending_jobs == 0:
                            self._idle_event.set()
                continue
            try:
                queued_ref = job.get("queued_ref")
                dq = job.get("disk_queue")
                raw_res = job.get("result")
                if raw_res is None and queued_ref is not None and dq is not None:
                    res: ScanResult = dq.load_full_scan_result(queued_ref)
                    large_frame = True
                else:
                    res = raw_res
                    large_frame = int(getattr(res.rgb, "nbytes", 0) or 0) >= 50 * 1024 * 1024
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
                            mem_note = tr("worker.mem_skip_ir")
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
                    "color_lock_source": ir_diag.get(
                        "exposure_cal_mode",
                        "locked_reused" if lock_cfg is not None else "per_frame_recalculated",
                    ),
                    "border_margin": ir_diag.get("border_margin"),
                    "valid_film_ratio": ir_diag.get("stats_valid_film_ratio", ir_diag.get("valid_film_ratio")),
                    "ir_dust_removal": params.ir_dust_removal,
                    "raw_ir_stats": compute_raw_ir_stats(res.ir),
                    "ir_diag": ir_diag,
                }
                if lock_cfg is not None:
                    lock_cal_log: dict[str, Any] = {
                        k: [round(float(v), 4) for v in lock_cfg[k]]
                        for k in ("base_rgb_norm", "d_low", "d_high", "pos_lo_rgb")
                        if k in lock_cfg
                    }
                    for k in ("pos_lo", "pos_hi"):
                        if k in lock_cfg:
                            lock_cal_log[k] = round(float(lock_cfg[k]), 4)
                    log_payload["lock_cal"] = lock_cal_log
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

                if queued_ref is not None and dq is not None:
                    dq.mark_saved(frame_idx, True)
                self.frameExported.emit(frame_idx, ", ".join(saved_paths) + mem_note)
            except Exception as exc:
                self.exportFailed.emit(frame_idx, str(exc))
            finally:
                job = None
                if "res" in locals():
                    res = None  # type: ignore[assignment]
                if large_frame:
                    gc.collect()
                with self._state_lock:
                    self._pending_jobs = max(0, self._pending_jobs - 1)
                    if self._pending_jobs == 0:
                        self._idle_event.set()
