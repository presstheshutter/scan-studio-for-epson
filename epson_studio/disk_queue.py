# SPDX-License-Identifier: GPL-3.0-or-later
"""Disk-backed scan queue for memory-safe Tab 2 develop-first workflows."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from typing import Any, Optional, Sequence
import uuid

import cv2
import numpy as np

from .frame_geometry import estimate_rgb_frame_bytes
from .ir_preview import build_preview_proxy
from .models import FrameBox, ScanResult


def default_queue_root() -> Path:
    """Return the base temp directory used for disk-backed scan queue sessions."""
    return Path(tempfile.gettempdir()) / "epson_studio_queue"


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, Path):
        return str(obj)
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    return str(obj)


def _is_pid_alive(pid: int) -> bool:
    """Best-effort cross-platform PID liveness check without elevated privileges."""
    p = int(pid)
    if p <= 0:
        return False
    if p == os.getpid():
        return True
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = getattr(getattr(ctypes, "windll", None), "kernel32", None)
        if k32 is None:
            return False
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, p)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == STILL_ACTIVE
            return True
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(p, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def cleanup_stale_queue_sessions(
    base_dir: Optional[Path] = None,
    *,
    current_session_dir: Optional[Path] = None,
    max_age_hours: float = 24.0,
) -> int:
    """Remove abandoned or expired session_* directories safely."""
    root = Path(base_dir) if base_dir is not None else default_queue_root()
    if not root.exists():
        return 0
    cur_resolved = Path(current_session_dir).resolve() if current_session_dir is not None else None
    now = time.time()
    max_age_s = max(0.0, float(max_age_hours) * 3600.0)
    removed = 0
    for child in root.iterdir():
        try:
            if not child.is_dir() or not child.name.startswith("session_"):
                continue
            if cur_resolved is not None and child.resolve() == cur_resolved:
                continue
            pid = 0
            created_ts = child.stat().st_mtime
            meta_file = child / "session.json"
            if meta_file.exists():
                try:
                    data = json.loads(meta_file.read_text(encoding="utf-8"))
                    pid = int(data.get("pid", 0) or 0)
                    created_ts = float(data.get("created_ts", created_ts) or created_ts)
                except Exception:
                    pass
            expired = max_age_s > 0.0 and (now - created_ts) >= max_age_s
            dead_pid = pid > 0 and not _is_pid_alive(pid)
            if expired or dead_pid or (pid <= 0 and (now - created_ts) >= 60.0):
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except Exception:
            continue
    return removed


def estimate_queue_batch_bytes(
    frames: Sequence[FrameBox],
    dpi: int,
    *,
    include_ir: bool,
    film_type: str = "color_negative",
) -> int:
    """Estimate disk bytes required for raw 16-bit frames + optional IR + proxy overhead."""
    ch = 1 if str(film_type).strip().lower() == "bw_negative" else 3
    total = 0
    for b in frames:
        rgb_b = estimate_rgb_frame_bytes(b.w_mm, b.h_mm, dpi, channels=ch)
        ir_b = estimate_rgb_frame_bytes(b.w_mm, b.h_mm, dpi, channels=1) if (include_ir and ch == 3) else 0
        total += rgb_b + ir_b
    return int(round(total * 1.3))


def check_queue_disk_space(target_dir: Path, required_bytes: int) -> tuple[bool, int, int]:
    """Return (has_enough_space, free_bytes, required_bytes) for target_dir."""
    probe = Path(target_dir)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
        free_bytes = int(usage.free)
    except OSError:
        return True, 0, int(required_bytes)
    req = max(0, int(required_bytes))
    return free_bytes >= req, free_bytes, req


@dataclass
class QueuedFrameRef:
    """Lightweight metadata handle referencing a disk-staged raw scan frame."""

    frame_index: int
    entry_dir: Path
    rgb_path: Path
    ir_path: Optional[Path]
    proxy_rgb_path: Path
    proxy_ir_path: Optional[Path]
    thumb_path: Optional[Path]
    meta_path: Path
    dpi: int
    proxy_dpi: int
    bit_depth: int
    width_px: int
    height_px: int
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    film_type: str = "color_negative"
    option_unit: str = "tpu"
    active_lens: str = "High-Res 6400 DPI (TPU1 Film Holder)"
    focus_plane_mm: float = 3.0
    view_rotation_deg: int = 270
    view_flip_h: bool = False
    locked_calibration: Optional[dict[str, Any]] = None
    stitch_info: Optional[dict[str, Any]] = None
    cache_key: str = ""
    saved: bool = False


class DiskBackedScanQueue:
    """Thread-safe temporary disk queue storing uncompressed 16-bit raw frames + preview proxies."""

    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self._root = Path(base_dir) if base_dir is not None else default_queue_root()
        self.session_id = f"session_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self.session_dir = self._root / self.session_id
        self.session_dir.mkdir(parents=True, exist_ok=True)
        (self.session_dir / "session.json").write_text(
            json.dumps({"pid": os.getpid(), "created_ts": time.time()}, ensure_ascii=False),
            encoding="utf-8",
        )
        self._lock = threading.Lock()
        self._refs: dict[int, QueuedFrameRef] = {}
        self._seq = 0

    def _write_meta(self, ref: QueuedFrameRef) -> None:
        payload = {
            "frame_index": int(ref.frame_index),
            "dpi": int(ref.dpi),
            "proxy_dpi": int(ref.proxy_dpi),
            "bit_depth": int(ref.bit_depth),
            "width_px": int(ref.width_px),
            "height_px": int(ref.height_px),
            "x_mm": float(ref.x_mm),
            "y_mm": float(ref.y_mm),
            "w_mm": float(ref.w_mm),
            "h_mm": float(ref.h_mm),
            "film_type": str(ref.film_type),
            "option_unit": str(ref.option_unit),
            "active_lens": str(ref.active_lens),
            "focus_plane_mm": float(ref.focus_plane_mm),
            "view_rotation_deg": int(ref.view_rotation_deg),
            "view_flip_h": bool(ref.view_flip_h),
            "locked_calibration": _json_safe(ref.locked_calibration),
            "stitch_info": _json_safe(ref.stitch_info),
            "cache_key": str(ref.cache_key),
            "saved": bool(ref.saved),
        }
        ref.meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _save_thumbnail(p_rgb: np.ndarray, thumb_path: Path) -> Optional[Path]:
        try:
            arr = p_rgb
            if arr.dtype == np.uint16:
                u8 = (arr >> 8).astype(np.uint8)
            else:
                u8 = np.clip(arr, 0, 255).astype(np.uint8)
            h, w = u8.shape[:2]
            scale = min(144.0 / max(1.0, float(w)), 92.0 / max(1.0, float(h)), 1.0)
            tw = max(1, int(round(w * scale)))
            th = max(1, int(round(h * scale)))
            small = cv2.resize(u8, (tw, th), interpolation=cv2.INTER_AREA)
            if small.ndim == 2:
                bgr = small
            else:
                bgr = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)
            if cv2.imwrite(str(thumb_path), bgr):
                return thumb_path
        except Exception:
            pass
        return None

    def stage_frame(
        self,
        frame_index: int,
        res: ScanResult,
        *,
        film_type: str = "color_negative",
        view_rotation_deg: int = 270,
        view_flip_h: bool = False,
        locked_calibration: Optional[dict[str, Any]] = None,
        proxy_max_dim: int = 2400,
    ) -> QueuedFrameRef:
        """Persist raw 16-bit RGB/IR, a <=2400px preview proxy, thumbnail, and metadata to disk."""
        fidx = int(frame_index)
        with self._lock:
            self._seq += 1
            seq = self._seq
            entry_dir = self.session_dir / f"F{fidx:03d}_{seq:04d}"
            entry_dir.mkdir(parents=True, exist_ok=True)
            prev = self._refs.get(fidx)

        rgb_path = entry_dir / "rgb.npy"
        np.save(str(rgb_path), np.ascontiguousarray(res.rgb), allow_pickle=False)

        ir_path: Optional[Path] = None
        if res.ir is not None and res.ir.size > 0:
            ir_path = entry_dir / "ir.npy"
            np.save(str(ir_path), np.ascontiguousarray(res.ir), allow_pickle=False)

        p_rgb, p_ir, p_dpi = build_preview_proxy(res.rgb, res.ir, int(res.dpi), max_dim=int(proxy_max_dim))
        proxy_rgb_path = entry_dir / "proxy_rgb.npy"
        np.save(str(proxy_rgb_path), np.ascontiguousarray(p_rgb), allow_pickle=False)

        proxy_ir_path: Optional[Path] = None
        if p_ir is not None and p_ir.size > 0:
            proxy_ir_path = entry_dir / "proxy_ir.npy"
            np.save(str(proxy_ir_path), np.ascontiguousarray(p_ir), allow_pickle=False)

        thumb_path = self._save_thumbnail(p_rgb, entry_dir / "thumb.png")
        meta_path = entry_dir / "meta.json"
        ref = QueuedFrameRef(
            frame_index=fidx,
            entry_dir=entry_dir,
            rgb_path=rgb_path,
            ir_path=ir_path,
            proxy_rgb_path=proxy_rgb_path,
            proxy_ir_path=proxy_ir_path,
            thumb_path=thumb_path,
            meta_path=meta_path,
            dpi=int(res.dpi),
            proxy_dpi=int(p_dpi),
            bit_depth=int(res.bit_depth),
            width_px=int(res.width_px),
            height_px=int(res.height_px),
            x_mm=float(res.x_mm),
            y_mm=float(res.y_mm),
            w_mm=float(res.w_mm),
            h_mm=float(res.h_mm),
            film_type=str(film_type),
            option_unit=str(getattr(res, "option_unit", "tpu") or "tpu"),
            active_lens=str(getattr(res, "active_lens", "") or ""),
            focus_plane_mm=float(getattr(res, "focus_plane_mm", 3.0)),
            view_rotation_deg=int(view_rotation_deg),
            view_flip_h=bool(view_flip_h),
            locked_calibration=_json_safe(locked_calibration) if locked_calibration is not None else None,
            stitch_info=_json_safe(res.stitch_info) if res.stitch_info is not None else None,
            cache_key=f"{self.session_id}:{fidx}:{seq}",
            saved=False,
        )
        self._write_meta(ref)

        with self._lock:
            self._refs[fidx] = ref
        if prev is not None and prev.entry_dir != entry_dir and prev.entry_dir.exists():
            shutil.rmtree(prev.entry_dir, ignore_errors=True)
        return ref

    def load_proxy(self, ref: QueuedFrameRef) -> tuple[np.ndarray, Optional[np.ndarray], int]:
        """Load the downscaled preview proxy arrays for interactive Tab 2 editing."""
        p_rgb = np.load(str(ref.proxy_rgb_path), allow_pickle=False)
        p_ir: Optional[np.ndarray] = None
        if ref.proxy_ir_path is not None and ref.proxy_ir_path.exists():
            p_ir = np.load(str(ref.proxy_ir_path), allow_pickle=False)
        return p_rgb, p_ir, int(ref.proxy_dpi)

    def load_full_scan_result(self, ref: QueuedFrameRef) -> ScanResult:
        """Load full-resolution 16-bit RGB (+ optional IR) from disk for final streaming export."""
        rgb = np.load(str(ref.rgb_path), allow_pickle=False)
        ir: Optional[np.ndarray] = None
        if ref.ir_path is not None and ref.ir_path.exists():
            ir = np.load(str(ref.ir_path), allow_pickle=False)
        return ScanResult(
            rgb=rgb,
            ir=ir,
            dpi=int(ref.dpi),
            bit_depth=int(ref.bit_depth),
            width_px=int(ref.width_px),
            height_px=int(ref.height_px),
            x_mm=float(ref.x_mm),
            y_mm=float(ref.y_mm),
            w_mm=float(ref.w_mm),
            h_mm=float(ref.h_mm),
            tpu_mode=(ref.option_unit != "flatbed"),
            stitch_info=dict(ref.stitch_info) if isinstance(ref.stitch_info, dict) else {"upright": True},
            option_unit=str(ref.option_unit),
            active_lens=str(ref.active_lens),
            focus_plane_mm=float(ref.focus_plane_mm),
        )

    def mark_saved(self, frame_index: int, saved: bool = True) -> None:
        with self._lock:
            ref = self._refs.get(int(frame_index))
            if ref is None:
                return
            ref.saved = bool(saved)
            self._write_meta(ref)

    def get(self, frame_index: int) -> Optional[QueuedFrameRef]:
        with self._lock:
            return self._refs.get(int(frame_index))

    def all_refs(self) -> dict[int, QueuedFrameRef]:
        with self._lock:
            return dict(self._refs)

    def has_unsaved(self) -> bool:
        with self._lock:
            return any(not r.saved for r in self._refs.values())

    def unsaved_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._refs.values() if not r.saved)

    def remap_indices(self, old_to_new: dict[int, int]) -> None:
        if not old_to_new:
            return
        with self._lock:
            remapped: dict[int, QueuedFrameRef] = {}
            for k, ref in self._refs.items():
                nk = int(old_to_new.get(k, k))
                ref.frame_index = nk
                self._write_meta(ref)
                remapped[nk] = ref
            self._refs = remapped

    def clear(self) -> None:
        with self._lock:
            dirs = [r.entry_dir for r in self._refs.values()]
            self._refs.clear()
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)

    def cleanup_session(self) -> None:
        with self._lock:
            self._refs.clear()
        shutil.rmtree(self.session_dir, ignore_errors=True)
