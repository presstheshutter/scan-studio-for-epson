# SPDX-License-Identifier: GPL-3.0-or-later
"""Safe hardware probe for Epson Perfection V700/V750/V800/V850 USB & ESC/I-2 connectivity."""
from __future__ import annotations

import argparse
import ctypes
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from epson_studio.esci2 import (  # noqa: E402
    CMD_ESC_IDENTITY,
    CMD_FS_IDENTITY,
    CMD_FS_STATUS,
    parse_fs_identity,
    parse_fs_status,
)
from epson_studio.transport import (  # noqa: E402
    EPSON_USB_VID,
    IOCTL_GET_DEVICE_DESCRIPTOR,
    _DEVICE_DESCRIPTOR,
    create_epson_transport,
    discover_epson_scanners,
)


def _scan_all_usbscan_handles() -> None:
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    invalid = wintypes.HANDLE(-1).value
    print("=== Windows \\\\.\\usbscan0..15 Enumeration ===")
    any_found = False
    for idx in range(16):
        path = rf"\\.\usbscan{idx}"
        h = k32.CreateFileW(path, 0x80000000 | 0x40000000, 0x00000001 | 0x00000002, None, 3, 0, None)
        if h == invalid or not h:
            err = ctypes.get_last_error()
            if err not in (2, 3):
                print(f"  {path}: open failed WinError={err}")
            continue
        any_found = True
        try:
            desc = _DEVICE_DESCRIPTOR()
            ret = wintypes.DWORD(0)
            ok = k32.DeviceIoControl(
                h,
                IOCTL_GET_DEVICE_DESCRIPTOR,
                None,
                0,
                ctypes.byref(desc),
                ctypes.sizeof(desc),
                ctypes.byref(ret),
                None,
            )
            if ok:
                tag = " [EPSON]" if desc.usVendorId == EPSON_USB_VID else ""
                print(
                    f"  {path}: VID=0x{desc.usVendorId:04X} PID=0x{desc.usProductId:04X} "
                    f"bcdDevice=0x{desc.usBcdDevice:04X}{tag}"
                )
            else:
                print(f"  {path}: IOCTL_GET_DEVICE_DESCRIPTOR failed WinError={ctypes.get_last_error()}")
        finally:
            k32.CloseHandle(h)
    if not any_found:
        print("  (No active \\\\.\\usbscanN handles found)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe Epson Perfection V700/V850 USB & ESC/I-2 status.")
    parser.add_argument("--test-preview", action="store_true", help="Run a tiny 300 DPI TPU test crop (moves carriage)")
    parser.add_argument("--option-unit", choices=("tpu", "flatbed", "tpu2"), default="tpu", help="Option unit for --test-preview")
    parser.add_argument("--dpi", type=int, default=300, help="DPI for --test-preview")
    parser.add_argument("--ir", action="store_true", help="Include IR pass in --test-preview")
    parser.add_argument("--x", type=float, default=10.0, help="X offset (mm) for --test-preview")
    parser.add_argument("--y", type=float, default=10.0, help="Y offset (mm) for --test-preview")
    parser.add_argument("--w", type=float, default=10.0, help="Width (mm) for --test-preview")
    parser.add_argument("--h", type=float, default=10.0, help="Height (mm) for --test-preview")
    parser.add_argument("--save-npy", type=str, default="", help="Directory to save raw rgb.npy and ir.npy")
    parser.add_argument("--ir-analyze", action="store_true", help="Run IR dust density analysis & RGB correlation on captured crop")
    args = parser.parse_args()

    _scan_all_usbscan_handles()
    devices = discover_epson_scanners(include_all_epson=True)
    print(f"\nDiscovered Epson scanners: {len(devices)}")
    for d in devices:
        print(f"  - {d.display_label()} VID=0x{d.vendor_id:04X} PID=0x{d.product_id:04X}")

    if not devices:
        print("\n[INFO] No Epson (VID=0x04B8) usbscan/libusb device found.")
        return 1

    tr = create_epson_transport(devices[0])
    with tr:
        print("\n--- Querying FS I (Extended Identity) ---")
        raw_id = tr.exchange(CMD_FS_IDENTITY, 80, exact=False)
        print(f"FS I len={len(raw_id)} hex={raw_id.hex(' ')}")
        ident = parse_fs_identity(raw_id)
        print(
            f"  Parsed: level='{ident.command_level}', model='{ident.model_name}', rom='{ident.rom_version}', "
            f"optical_dpi={ident.optical_dpi}, dpi_range=({ident.min_dpi}..{ident.max_dpi}), "
            f"max_fb=({ident.max_flatbed_w_px}x{ident.max_flatbed_h_px}), "
            f"max_tpu=({ident.max_tpu_w_px}x{ident.max_tpu_h_px}), "
            f"max_tpu2=({ident.max_tpu2_w_px}x{ident.max_tpu2_h_px}), "
            f"depth={ident.output_depth}bit, has_tpu={ident.has_tpu}, has_ir={ident.has_ir}"
        )
        if len(raw_id) == 0:
            print("--- Fallback ESC I ---")
            raw_esc = tr.exchange(CMD_ESC_IDENTITY, 64, exact=False)
            print(f"ESC I len={len(raw_esc)} hex={raw_esc[:32].hex(' ')}")

        print("\n--- Querying FS F (Extended Status) ---")
        raw_st = tr.exchange(CMD_FS_STATUS, 32, exact=False)
        print(f"FS F len={len(raw_st)} hex={raw_st.hex(' ')}")
        st = parse_fs_status(raw_st)
        print(
            f"  Parsed: tpu_installed={st.tpu_installed}, tpu2_installed={st.tpu2_installed}, "
            f"cover_open={st.tpu_cover_open}, warming_up={st.warming_up}, fatal_error={st.fatal_error}"
        )

        if len(raw_id) < 16 or len(raw_st) < 16:
            from epson_studio.scanner import EpsonScanner

            print("\n--- Stuck session detected (NAK / short reply); running CAN (0x18) recovery ---")
            sc = EpsonScanner(tr)
            ok = sc.recover_stuck_session()
            print(f"  recover_stuck_session() -> {ok}")
            diag = sc.collect_diagnostics()
            print(
                f"  Post-recovery diag: model='{diag.model_name}', optical_dpi={diag.optical_dpi}, "
                f"tpu_installed={diag.tpu_installed}, tpu2_installed={diag.tpu2_installed}, "
                f"active_lens='{diag.active_lens}', focus_plane_mm={diag.focus_plane_mm}, "
                f"status='{diag.status_text}'"
            )

    if args.test_preview:
        from epson_studio.scanner import EpsonScanner

        scanner = EpsonScanner(create_epson_transport(devices[0]))
        with scanner.transport:
            res = scanner.scan_window(
                x_mm=args.x,
                y_mm=args.y,
                w_mm=args.w,
                h_mm=args.h,
                dpi=args.dpi,
                include_ir=args.ir,
                option_unit=args.option_unit,
            )
            ch_means = [round(float(res.rgb[:, :, c].mean()), 1) for c in range(3)]
            print(
                f"\n[TEST PREVIEW OK] shape={res.rgb.shape} dtype={res.rgb.dtype} "
                f"min={int(res.rgb.min())} max={int(res.rgb.max())} "
                f"mean={float(res.rgb.mean()):.1f} ch_means={ch_means} elapsed={res.elapsed_s:.2f}s"
            )
            if args.save_npy:
                import numpy as np

                out_dir = Path(args.save_npy)
                out_dir.mkdir(parents=True, exist_ok=True)
                np.save(out_dir / "rgb.npy", res.rgb)
                if res.ir is not None:
                    np.save(out_dir / "ir.npy", res.ir)
                print(f"  [SAVED NPY] {out_dir}")
            if res.ir is not None:
                from epson_studio.processing import compute_raw_ir_stats, remove_dust_ir_density

                ir_stats = compute_raw_ir_stats(res.ir)
                print(f"  [IR OK] stats={ir_stats}")
                if args.ir_analyze:
                    import numpy as np

                    diag_ir: dict = {}
                    _, mask, _ = remove_dust_ir_density(
                        res.rgb, res.ir, dpi=args.dpi, sensitivity=0.55, film_type="color_negative", diag=diag_ir
                    )
                    ir_f = res.ir.astype(np.float32).ravel()
                    corrs = [
                        round(float(np.corrcoef(ir_f[::4], res.rgb[:, :, c].astype(np.float32).ravel()[::4])[0, 1]), 4)
                        for c in range(3)
                    ]
                    det_px = int(np.count_nonzero(mask)) if mask is not None else 0
                    print(f"  [IR ANALYZE] corr(IR, R/G/B)={corrs}, defect_px={det_px}, diag={diag_ir}")
            post_st = scanner.query_status()
            print(
                f"  Post-scan FS F len={len(post_st.raw)} hex={post_st.raw.hex(' ')} "
                f"(fatal_error={post_st.fatal_error}, tpu_installed={post_st.tpu_installed})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
