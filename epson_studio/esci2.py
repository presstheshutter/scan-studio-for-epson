# SPDX-License-Identifier: GPL-3.0-or-later
"""ESC/I-2 protocol encoding, identity/status parsing, and 16-bit RGB+IR unpacking for Epson scanners."""
from __future__ import annotations

from dataclasses import dataclass
import struct
import sys
import numpy as np

ESC = 0x1B
FS = 0x1C
ACK = 0x06
NAK = 0x15
STX = 0x02
CAN = 0x18

CMD_FS_IDENTITY = b"\x1cI"
CMD_FS_STATUS = b"\x1cF"
CMD_FS_GET_PARAMS = b"\x1cS"
CMD_FS_SET_PARAMS = b"\x1cW"
CMD_FS_SCAN = b"\x1cG"
CMD_ESC_IDENTITY = b"\x1bI"
CMD_ESC_RESET = b"\x1b@"
CMD_ESC_ENABLE_IR = b"\x1b#"

ESCI2_IR_UNLOCK_KEY = bytes((
    0xCA, 0xFB, 0x77, 0x71, 0x20, 0x16, 0xDA, 0x09,
    0x5F, 0x57, 0x09, 0x12, 0x04, 0x83, 0x76, 0x77,
    0x3C, 0x73, 0x9C, 0xBE, 0x7A, 0xE0, 0x52, 0xE2,
    0x90, 0x0D, 0xFF, 0x9A, 0xEF, 0x4C, 0x2C, 0x81,
))

FS_G_HEADER_LEN = 14
MAX_FS_BLOCK_BUFFER_BYTES = 256 * 1024
FS_G_READ_CHUNK_BYTES = 65536

EXT_STATUS_FER = 0x80
EXT_STATUS_NOT_READY = 0x40
EXT_STATUS_WU = 0x02

EXT_STATUS_IST = 0x80
EXT_STATUS_EN = 0x40
EXT_STATUS_ERR = 0x20
EXT_STATUS_OPN = 0x04

SCAN_STATUS_FER = 0x80


@dataclass
class EpsonIdentity:
    """Parsed ESC/I-2 FS I identity reply."""

    raw: bytes
    command_level: str = ""
    optical_dpi: int = 6400
    min_dpi: int = 25
    max_dpi: int = 12800
    max_flatbed_w_px: int = 0
    max_flatbed_h_px: int = 0
    max_tpu_w_px: int = 0
    max_tpu_h_px: int = 0
    max_tpu2_w_px: int = 0
    max_tpu2_h_px: int = 0
    model_name: str = ""
    rom_version: str = ""
    output_depth: int = 16
    input_depth: int = 16
    has_tpu: bool = True
    has_ir: bool = True


@dataclass
class EpsonStatus:
    """Parsed ESC/I-2 FS F extended status reply."""

    raw: bytes
    tpu_installed: bool = True
    tpu2_installed: bool = False
    tpu_enabled: bool = False
    tpu_cover_open: bool = False
    warming_up: bool = False
    fatal_error: bool = False
    adf_installed: bool = False
    option_unit: int = 0


@dataclass
class FsScanBlockHeader:
    """Parsed 14-byte ESC/I-2 FS G scan information header."""

    raw: bytes
    stx: int
    status: int
    block_size: int
    block_count: int
    last_block_size: int

    @property
    def is_valid_stx(self) -> bool:
        return self.stx == STX

    @property
    def fatal_error(self) -> bool:
        return bool(self.status & SCAN_STATUS_FER)

    @property
    def total_blocks(self) -> int:
        return max(0, int(self.block_count)) + (1 if int(self.last_block_size) > 0 else 0)

    @property
    def total_bytes(self) -> int:
        return max(0, int(self.block_size)) * max(0, int(self.block_count)) + max(0, int(self.last_block_size))

    @property
    def is_empty_error(self) -> bool:
        return self.fatal_error and self.total_bytes == 0


@dataclass(frozen=True)
class EpsonOpticsInfo:
    """Active dual-lens optical path & focal plane metadata for Epson V700/V750/V800/V850."""

    option_unit: str
    active_lens: str
    focus_plane_mm: float
    lens_optical_dpi: int
    opt_byte: int
    supports_ir: bool


def resolve_option_unit_optics(option_unit: str = "tpu") -> EpsonOpticsInfo:
    """Return active dual-lens optical metadata for 'tpu' (TPU1), 'tpu2' (8x10), or 'flatbed'."""
    opt = str(option_unit or "tpu").strip().lower()
    if opt == "flatbed":
        return EpsonOpticsInfo(
            option_unit="flatbed",
            active_lens="Wide-Area 4800 DPI (Flatbed Glass)",
            focus_plane_mm=0.0,
            lens_optical_dpi=4800,
            opt_byte=0x00,
            supports_ir=False,
        )
    if opt == "tpu2":
        return EpsonOpticsInfo(
            option_unit="tpu2",
            active_lens="Wide-Area 4800 DPI (TPU2 8x10 Glass)",
            focus_plane_mm=0.0,
            lens_optical_dpi=4800,
            opt_byte=0x05,
            supports_ir=False,
        )
    return EpsonOpticsInfo(
        option_unit="tpu",
        active_lens="High-Res 6400 DPI (TPU1 Film Holder)",
        focus_plane_mm=3.0,
        lens_optical_dpi=6400,
        opt_byte=0x01,
        supports_ir=True,
    )


def mm_to_epson_px(mm: float, dpi: int) -> int:
    """Convert physical millimeters to integer pixel coordinates at the given DPI."""
    return max(1, int(round(max(0.0, float(mm)) * float(max(1, int(dpi))) / 25.4)))


def parse_fs_identity(data: bytes) -> EpsonIdentity:
    """Parse an ESC/I-2 FS I (up to 80-byte) identity block safely."""
    raw = bytes(data or b"")
    if len(raw) < 16:
        ascii_guess = "".join(chr(b) for b in raw if 32 <= b < 127).strip()
        return EpsonIdentity(raw=raw, model_name=ascii_guess)

    cmd_level = "".join(chr(b) for b in raw[0:2] if 32 <= b < 127).strip()
    optical_dpi = int.from_bytes(raw[4:8], "little", signed=False) if len(raw) >= 8 else 6400
    if optical_dpi <= 0 or optical_dpi > 25600:
        optical_dpi = 6400

    min_dpi = int.from_bytes(raw[8:12], "little", signed=False) if len(raw) >= 12 else 25
    max_dpi = int.from_bytes(raw[12:16], "little", signed=False) if len(raw) >= 16 else 12800

    max_fb_w = int.from_bytes(raw[20:24], "little", signed=False) if len(raw) >= 24 else 0
    max_fb_h = int.from_bytes(raw[24:28], "little", signed=False) if len(raw) >= 28 else 0
    max_tpu_w = int.from_bytes(raw[36:40], "little", signed=False) if len(raw) >= 40 else 0
    max_tpu_h = int.from_bytes(raw[40:44], "little", signed=False) if len(raw) >= 44 else 0
    cap1 = raw[44] if len(raw) > 44 else 0

    if len(raw) >= 62:
        model_slice = raw[46:62]
    elif len(raw) > 46:
        model_slice = raw[46:]
    else:
        model_slice = raw[32:]
    model_name = "".join(chr(b) for b in model_slice if 32 <= b < 127).strip()
    if not model_name:
        model_name = "".join(chr(b) for b in raw if 32 <= b < 127).strip()

    rom_version = "".join(chr(b) for b in raw[62:66] if 32 <= b < 127).strip() if len(raw) >= 66 else ""
    output_depth = int(raw[66]) if len(raw) > 66 and raw[66] > 0 else 16
    input_depth = int(raw[67]) if len(raw) > 67 and raw[67] > 0 else 16
    max_tpu2_w = int.from_bytes(raw[68:72], "little", signed=False) if len(raw) >= 72 else 0
    max_tpu2_h = int.from_bytes(raw[72:76], "little", signed=False) if len(raw) >= 76 else 0

    has_tpu = (max_tpu_w > 0 and max_tpu_h > 0) or (max_tpu2_w > 0 and max_tpu2_h > 0) or bool(cap1 & 0x80)
    has_ir = bool(cap1 & 0x04) or any(
        tag in model_name for tag in ("V700", "V750", "V800", "V850", "GT-X9")
    )

    return EpsonIdentity(
        raw=raw,
        command_level=cmd_level,
        optical_dpi=optical_dpi,
        min_dpi=min_dpi,
        max_dpi=max_dpi,
        max_flatbed_w_px=max_fb_w,
        max_flatbed_h_px=max_fb_h,
        max_tpu_w_px=max_tpu_w,
        max_tpu_h_px=max_tpu_h,
        max_tpu2_w_px=max_tpu2_w,
        max_tpu2_h_px=max_tpu2_h,
        model_name=model_name,
        rom_version=rom_version,
        output_depth=output_depth,
        input_depth=input_depth,
        has_tpu=has_tpu,
        has_ir=has_ir,
    )


def parse_fs_status(data: bytes) -> EpsonStatus:
    """Parse an ESC/I-2 FS F extended status reply safely."""
    raw = bytes(data or b"")
    if not raw:
        return EpsonStatus(raw=raw, tpu_installed=False)
    main_flags = raw[0]
    adf_flags = raw[1] if len(raw) > 1 else 0
    tpu_flags = raw[2] if len(raw) > 2 else 0
    tpu2_flags = raw[9] if len(raw) > 9 else 0

    tpu1_inst = bool(tpu_flags & EXT_STATUS_IST)
    tpu2_inst = bool(tpu2_flags & EXT_STATUS_IST)
    return EpsonStatus(
        raw=raw,
        tpu_installed=tpu1_inst or tpu2_inst,
        tpu2_installed=tpu2_inst,
        tpu_enabled=bool((tpu_flags & EXT_STATUS_EN) or (tpu2_flags & EXT_STATUS_EN)),
        tpu_cover_open=bool((tpu_flags & EXT_STATUS_OPN) or (tpu2_flags & EXT_STATUS_OPN)),
        warming_up=bool(main_flags & EXT_STATUS_WU),
        fatal_error=bool(main_flags & EXT_STATUS_FER),
        adf_installed=bool(adf_flags & EXT_STATUS_IST),
        option_unit=int(tpu_flags),
    )


def parse_fs_scan_header(header: bytes) -> FsScanBlockHeader:
    """Parse a 14-byte ESC/I-2 FS G scan information header."""
    raw = bytes(header or b"")
    if len(raw) < FS_G_HEADER_LEN:
        raise ValueError(f"FS G block header too short: {len(raw)} < {FS_G_HEADER_LEN}")
    stx, status, block_size, block_count, last_block_size = struct.unpack_from("<BBIII", raw, 0)
    return FsScanBlockHeader(
        raw=raw[:FS_G_HEADER_LEN],
        stx=stx,
        status=status,
        block_size=block_size,
        block_count=block_count,
        last_block_size=last_block_size,
    )


def build_ir_unlock_payload(current_params: bytes) -> bytes:
    """XOR the first 32 bytes of FS S parameters with ESCI2_IR_UNLOCK_KEY for ESC #."""
    raw = bytes(current_params or b"")
    if len(raw) < 32:
        raise ValueError(f"FS S parameter block too short for IR unlock: {len(raw)} < 32")
    return bytes(k ^ b for k, b in zip(ESCI2_IR_UNLOCK_KEY, raw[:32]))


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
    block_lines: int = 16,
) -> bytes:
    """Build a 64-byte ESC/I-2 FS W parameter block (little-endian) for linear 16-bit RGB/Gray/IR capture.

    color_mode:
      - "rgb": 3-channel RGB (buf[24]=0x13, buf[32]=0x00, buf[33]=0x80)
      - "gray": 1-channel monochrome/grayscale (buf[24]=0x00, buf[32]=0x00, buf[33]=0x80)
      - "ir": 1-channel hardware infrared dust pass (buf[24]=0x00, opt=0x03/0x06, buf[32]=0x01, buf[33]=0x00)
    """
    dpi_i = max(50, int(dpi))
    x0 = max(0, int(x_px))
    y0 = max(0, int(y_px))
    w = max(1, int(w_px))
    h = max(1, int(h_px))
    depth = 16 if int(bit_depth) >= 16 else 8

    cm = str(color_mode).strip().lower()
    opt_str = str(option_unit).strip().lower()
    ft_str = str(film_type).strip().lower()

    if cm == "ir":
        color_byte = 0x00
        opt_byte = 0x06 if opt_str == "tpu2" else 0x03
    else:
        color_byte = 0x13 if cm == "rgb" else 0x00
        if opt_str == "flatbed":
            opt_byte = 0x00
        elif opt_str == "tpu2":
            opt_byte = 0x05
        else:
            opt_byte = 0x01

    channels = 3 if cm == "rgb" else 1
    bytes_per_line_est = max(1, w * channels * (2 if depth >= 16 else 1))
    if int(block_lines) <= 0:
        blk_lines = 0
    else:
        max_by_buf = max(1, MAX_FS_BLOCK_BUFFER_BYTES // bytes_per_line_est)
        blk_lines = max(1, min(254, int(block_lines), h, max_by_buf))

    gamma_byte = 0x00 if linear_gamma else 0x01
    color_corr_byte = 0x00 if linear_gamma else 0x80
    # Keep firmware film mode linear/positive (0x00) when linear_gamma=True so V700
    # returns pure 16-bit transmittance without firmware inversion or USB hangs.
    film_byte = 0x00 if (linear_gamma or opt_byte == 0x00 or cm == "ir" or ft_str in ("positive", "slide_positive")) else 0x01

    buf = bytearray(64)
    struct.pack_into("<II", buf, 0, dpi_i, dpi_i)
    struct.pack_into("<IIII", buf, 8, x0, y0, w, h)
    buf[24] = color_byte
    buf[25] = depth
    buf[26] = opt_byte
    buf[27] = 0x00
    buf[28] = blk_lines
    buf[29] = gamma_byte
    buf[30] = 0x00
    buf[31] = color_corr_byte
    buf[32] = 0x01 if cm == "ir" else 0x00
    buf[33] = 0x00 if cm == "ir" else 0x80
    buf[34] = 0x00
    buf[35] = 0x00
    buf[36] = 0x00
    buf[37] = film_byte
    return bytes(buf)


def unpack_epson_16bit_rgb(raw_bytes: bytes | bytearray, width: int, height: int) -> np.ndarray:
    """Unpack little-endian uint16 interleaved RGB bytes into (height, width, 3) uint16 array."""
    w = max(1, int(width))
    h = max(1, int(height))
    needed = w * h * 3 * 2
    if isinstance(raw_bytes, bytearray) and len(raw_bytes) >= needed and sys.byteorder == "little":
        return np.frombuffer(raw_bytes, dtype=np.uint16, count=w * h * 3).reshape((h, w, 3))
    buf = memoryview(raw_bytes)
    if len(buf) < needed:
        padded = bytearray(needed)
        padded[: len(buf)] = buf
        arr = np.frombuffer(padded, dtype="<u2", count=w * h * 3)
    else:
        arr = np.frombuffer(buf[:needed], dtype="<u2", count=w * h * 3)
    return arr.reshape((h, w, 3)).astype(np.uint16, copy=True)


def unpack_epson_16bit_ir(raw_bytes: bytes | bytearray, width: int, height: int) -> np.ndarray:
    """Unpack little-endian uint16 single-channel IR bytes into (height, width) uint16 array."""
    w = max(1, int(width))
    h = max(1, int(height))
    needed = w * h * 2
    if isinstance(raw_bytes, bytearray) and len(raw_bytes) >= needed and sys.byteorder == "little":
        return np.frombuffer(raw_bytes, dtype=np.uint16, count=w * h).reshape((h, w))
    buf = memoryview(raw_bytes)
    if len(buf) < needed:
        padded = bytearray(needed)
        padded[: len(buf)] = buf
        arr = np.frombuffer(padded, dtype="<u2", count=w * h)
    else:
        arr = np.frombuffer(buf[:needed], dtype="<u2", count=w * h)
    return arr.reshape((h, w)).astype(np.uint16, copy=True)


def unpack_epson_16bit_gray(raw_bytes: bytes | bytearray, width: int, height: int) -> np.ndarray:
    """Unpack little-endian uint16 single-channel grayscale bytes into (height, width) uint16 array."""
    return unpack_epson_16bit_ir(raw_bytes, width, height)


def repair_esci2_block_packet_rotation(
    block_raw: bytes | bytearray | memoryview,
    cur_data_len: int,
    prev_line_bytes: bytes | bytearray | memoryview,
    bytes_per_line: int,
    *,
    chunk_size: int = FS_G_READ_CHUNK_BYTES,
    packet_size: int = 512,
) -> tuple[bytes, int, bool, bool]:
    """Detect and bit-exactly repair GT-X900 / usbscan.sys 512B USB packet rotation in an FS G block.

    On Windows usbscan.sys with GT-X900 (ROM 1.06), after a ~1s pause following an ACK:
      - Subcase A (cur_data_len >= chunk_size + packet_size):
        b_real[0:packet_size] arrives at [chunk_size:chunk_size+packet_size], shifting
        b_real[packet_size:chunk_size+packet_size] to [0:chunk_size]. block_err remains intact.
      - Subcase B (packet_size <= cur_data_len < chunk_size + packet_size):
        b_real[0:packet_size] arrives last at [-packet_size:], placing block_err at
        block_raw[cur_data_len - packet_size].

    Returns (block_data, block_err, repaired, is_short_block).
    """
    mv = memoryview(block_raw)
    if (
        cur_data_len < packet_size
        or packet_size < 2
        or bytes_per_line < 2
        or len(prev_line_bytes) != bytes_per_line
        or len(mv) < cur_data_len + 1
    ):
        err = int(mv[cur_data_len]) if len(mv) > cur_data_len else 0
        return bytes(mv[:cur_data_len]), err, False, False

    raw_data = mv[:cur_data_len]
    raw_err = int(mv[cur_data_len])
    prev_u16 = np.frombuffer(prev_line_bytes, dtype="<u2").astype(np.float32)

    if cur_data_len >= chunk_size + packet_size:
        if raw_err != 0:
            return bytes(raw_data), raw_err, False, False

        sigs: list[tuple[float, float]] = []

        # Signal 1: top boundary (row 0 vs previous block's last row)
        if cur_data_len >= bytes_per_line:
            r0_h0 = np.frombuffer(raw_data[:bytes_per_line], dtype="<u2").astype(np.float32)
            if bytes_per_line >= packet_size:
                r0_h1_buf = bytes(raw_data[chunk_size : chunk_size + packet_size]) + bytes(
                    raw_data[: bytes_per_line - packet_size]
                )
            else:
                r0_h1_buf = bytes(raw_data[chunk_size : chunk_size + bytes_per_line])
            r0_h1 = np.frombuffer(r0_h1_buf, dtype="<u2").astype(np.float32)
            sigs.append((float(np.mean(np.abs(r0_h0 - prev_u16))), float(np.mean(np.abs(r0_h1 - prev_u16)))))

        # Signal 2: displaced 512B packet at chunk_size seam
        if chunk_size + bytes_per_line + packet_size <= cur_data_len and bytes_per_line >= packet_size:
            pkt_c = np.frombuffer(raw_data[chunk_size : chunk_size + packet_size], dtype="<u2").astype(np.float32)
            nxt_c = np.frombuffer(
                raw_data[chunk_size + bytes_per_line : chunk_size + bytes_per_line + packet_size], dtype="<u2"
            ).astype(np.float32)
            prv_0 = np.frombuffer(prev_line_bytes[:packet_size], dtype="<u2").astype(np.float32)
            shf_c = np.frombuffer(raw_data[chunk_size - packet_size : chunk_size], dtype="<u2").astype(np.float32)
            e_pkt_0 = float(np.mean(np.abs(pkt_c - nxt_c)))
            e_pkt_1 = 0.5 * (float(np.mean(np.abs(pkt_c - prv_0))) + float(np.mean(np.abs(shf_c - nxt_c))))
            sigs.append((e_pkt_0, e_pkt_1))

        # Signal 3: full-row crossing across chunk_size seam
        start_x = chunk_size + packet_size - bytes_per_line
        if start_x >= 0 and bytes_per_line > packet_size and chunk_size + packet_size + bytes_per_line <= cur_data_len:
            above = np.frombuffer(raw_data[start_x:chunk_size], dtype="<u2").astype(np.float32)
            below_0 = np.frombuffer(raw_data[chunk_size + packet_size : chunk_size + bytes_per_line], dtype="<u2").astype(
                np.float32
            )
            below_1 = np.frombuffer(
                raw_data[chunk_size + 2 * packet_size : chunk_size + packet_size + bytes_per_line], dtype="<u2"
            ).astype(np.float32)
            sigs.append((float(np.mean(np.abs(above - below_0))), float(np.mean(np.abs(above - below_1)))))

        c0 = sum(s0 for s0, _ in sigs)
        c1 = sum(s1 for _, s1 in sigs)
        contradict = any(s0 > 120.0 and s1 >= s0 * 0.90 for s0, s1 in sigs)
        if sigs and not contradict and c1 < c0 * 0.65 and (c0 - c1) > 80.0:
            out = bytearray(cur_data_len)
            out[:packet_size] = raw_data[chunk_size : chunk_size + packet_size]
            out[packet_size : chunk_size + packet_size] = raw_data[:chunk_size]
            out[chunk_size + packet_size :] = raw_data[chunk_size + packet_size :]
            return bytes(out), 0, True, False
        return bytes(raw_data), raw_err, False, False

    # Subcase B: short block (packet_size <= cur_data_len < chunk_size + packet_size)
    cand_err = int(mv[cur_data_len - packet_size])
    if cand_err != 0 or cur_data_len < bytes_per_line:
        return bytes(raw_data), raw_err, False, False

    cand_data = bytes(mv[cur_data_len + 1 - packet_size : cur_data_len + 1]) + bytes(mv[: cur_data_len - packet_size])
    r0_h0 = np.frombuffer(raw_data[:bytes_per_line], dtype="<u2").astype(np.float32)
    r0_h1 = np.frombuffer(cand_data[:bytes_per_line], dtype="<u2").astype(np.float32)
    e0 = float(np.mean(np.abs(r0_h0 - prev_u16)))
    e1 = float(np.mean(np.abs(r0_h1 - prev_u16)))
    thresh = 0.70 if raw_err != 0 else 0.55
    if e1 < e0 * thresh and (e0 - e1) > 80.0:
        return cand_data, 0, True, True
    return bytes(raw_data), raw_err, False, False
