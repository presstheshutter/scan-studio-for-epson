# SPDX-License-Identifier: GPL-3.0-or-later
"""ESC/I-2 protocol encoding, identity/status parsing, and 16-bit RGB+IR unpacking for Epson scanners."""
from __future__ import annotations

from dataclasses import dataclass
import struct
import numpy as np

ESC = 0x1B
FS = 0x1C
ACK = 0x06
NAK = 0x15
STX = 0x02
CAN = 0x18

CMD_FS_IDENTITY = b"\x1cI"
CMD_FS_STATUS = b"\x1cF"
CMD_FS_SET_PARAMS = b"\x1cW"
CMD_FS_SCAN = b"\x1cG"
CMD_ESC_IDENTITY = b"\x1bI"


@dataclass
class EpsonIdentity:
    """Parsed ESC/I-2 FS I identity reply."""

    raw: bytes
    command_level: str = ""
    optical_dpi: int = 6400
    max_flatbed_w_px: int = 0
    max_flatbed_h_px: int = 0
    max_tpu_w_px: int = 0
    max_tpu_h_px: int = 0
    model_name: str = ""
    has_tpu: bool = True
    has_ir: bool = True


@dataclass
class EpsonStatus:
    """Parsed ESC/I-2 FS F extended status reply."""

    raw: bytes
    tpu_installed: bool = True
    tpu_cover_open: bool = False
    warming_up: bool = False
    fatal_error: bool = False
    option_unit: int = 0


def mm_to_epson_px(mm: float, dpi: int) -> int:
    """Convert physical millimeters to integer pixel coordinates at the given DPI."""
    return max(1, int(round(max(0.0, float(mm)) * float(max(1, int(dpi))) / 25.4)))


def parse_fs_identity(data: bytes) -> EpsonIdentity:
    """Parse an ESC/I-2 FS I (up to 80-byte) identity block safely."""
    raw = bytes(data or b"")
    if len(raw) < 16:
        ascii_guess = "".join(chr(b) for b in raw if 32 <= b < 127).strip()
        return EpsonIdentity(raw=raw, model_name=ascii_guess)

    cmd_level = raw[0:2].decode("ascii", errors="ignore").strip()
    optical_dpi = int.from_bytes(raw[4:8], "little", signed=False) if len(raw) >= 8 else 6400
    if optical_dpi <= 0 or optical_dpi > 25600:
        optical_dpi = 6400

    max_fb_w = int.from_bytes(raw[12:16], "little", signed=False) if len(raw) >= 16 else 0
    max_fb_h = int.from_bytes(raw[16:20], "little", signed=False) if len(raw) >= 20 else 0
    max_tpu_w = int.from_bytes(raw[24:28], "little", signed=False) if len(raw) >= 28 else 0
    max_tpu_h = int.from_bytes(raw[28:32], "little", signed=False) if len(raw) >= 32 else 0

    model_slice = raw[46:78] if len(raw) >= 78 else raw[32:]
    model_name = "".join(chr(b) for b in model_slice if 32 <= b < 127).strip()
    if not model_name:
        model_name = "".join(chr(b) for b in raw if 32 <= b < 127).strip()

    flags = raw[3] if len(raw) > 3 else 0x03
    has_tpu = bool(flags & 0x01) or (max_tpu_w > 0)
    has_ir = bool(flags & 0x02) or any(
        tag in model_name for tag in ("V700", "V750", "V800", "V850", "GT-X9")
    )

    return EpsonIdentity(
        raw=raw,
        command_level=cmd_level,
        optical_dpi=optical_dpi,
        max_flatbed_w_px=max_fb_w,
        max_flatbed_h_px=max_fb_h,
        max_tpu_w_px=max_tpu_w,
        max_tpu_h_px=max_tpu_h,
        model_name=model_name,
        has_tpu=has_tpu,
        has_ir=has_ir,
    )


def parse_fs_status(data: bytes) -> EpsonStatus:
    """Parse an ESC/I-2 FS F extended status reply safely."""
    raw = bytes(data or b"")
    if not raw:
        return EpsonStatus(raw=raw, tpu_installed=False)
    main_flags = raw[0]
    option_unit = raw[1] if len(raw) > 1 else 0
    tpu_flags = raw[2] if len(raw) > 2 else 0
    return EpsonStatus(
        raw=raw,
        tpu_installed=bool(tpu_flags & 0x01) or (option_unit in (0x01, 0x02)),
        tpu_cover_open=bool(tpu_flags & 0x02),
        warming_up=bool(main_flags & 0x02),
        fatal_error=bool(main_flags & 0x80),
        option_unit=int(option_unit),
    )


def build_fs_scan_params(
    x_px: int,
    y_px: int,
    w_px: int,
    h_px: int,
    dpi: int,
    *,
    bit_depth: int = 16,
    color_mode: str = "rgb",
    option_unit: str = "tpu",
    film_type: str = "color_negative",
    linear_gamma: bool = True,
) -> bytes:
    """Build a 64-byte ESC/I-2 FS W parameter block (little-endian) for linear 16-bit RGB/IR capture."""
    dpi_i = max(50, int(dpi))
    x0 = max(0, int(x_px))
    y0 = max(0, int(y_px))
    w = max(1, int(w_px))
    h = max(1, int(h_px))
    depth = 16 if int(bit_depth) >= 16 else 8

    cm = str(color_mode).strip().lower()
    if cm == "ir":
        color_byte = 0x10
        opt_byte = 0x03
    else:
        color_byte = 0x13 if cm == "rgb" else 0x10
        if str(option_unit).strip().lower() == "flatbed":
            opt_byte = 0x00
        elif str(film_type).strip().lower() in ("positive", "slide_positive"):
            opt_byte = 0x01
        else:
            opt_byte = 0x02

    gamma_byte = 0x03 if linear_gamma else 0x01

    buf = bytearray(64)
    struct.pack_into("<II", buf, 0, dpi_i, dpi_i)
    struct.pack_into("<IIII", buf, 8, x0, y0, w, h)
    buf[24] = color_byte
    buf[25] = depth
    buf[26] = opt_byte
    buf[27] = 0x00
    buf[28] = gamma_byte
    buf[29] = 0x00
    buf[30] = 0x00
    return bytes(buf)


def unpack_epson_16bit_rgb(raw_bytes: bytes, width: int, height: int) -> np.ndarray:
    """Unpack little-endian uint16 interleaved RGB bytes into (height, width, 3) uint16 array."""
    w = max(1, int(width))
    h = max(1, int(height))
    needed = w * h * 3 * 2
    buf = memoryview(raw_bytes)
    if len(buf) < needed:
        padded = bytearray(needed)
        padded[: len(buf)] = buf
        arr = np.frombuffer(padded, dtype="<u2", count=w * h * 3)
    else:
        arr = np.frombuffer(buf[:needed], dtype="<u2", count=w * h * 3)
    return arr.reshape((h, w, 3)).astype(np.uint16, copy=True)


def unpack_epson_16bit_ir(raw_bytes: bytes, width: int, height: int) -> np.ndarray:
    """Unpack little-endian uint16 single-channel IR bytes into (height, width) uint16 array."""
    w = max(1, int(width))
    h = max(1, int(height))
    needed = w * h * 2
    buf = memoryview(raw_bytes)
    if len(buf) < needed:
        padded = bytearray(needed)
        padded[: len(buf)] = buf
        arr = np.frombuffer(padded, dtype="<u2", count=w * h)
    else:
        arr = np.frombuffer(buf[:needed], dtype="<u2", count=w * h)
    return arr.reshape((h, w)).astype(np.uint16, copy=True)
