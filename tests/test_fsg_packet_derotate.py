# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for automatic 512B USB packet de-rotation in ESC/I-2 FS G block reception."""
from __future__ import annotations

import struct
import unittest
from unittest.mock import patch

import numpy as np

from epson_studio.esci2 import (
    ACK,
    FS_G_READ_CHUNK_BYTES,
    parse_fs_identity,
    repair_esci2_block_packet_rotation,
    unpack_epson_16bit_rgb,
)
from epson_studio.scanner import EpsonScanner
from epson_studio.transport import EpsonDeviceSummary, EpsonTransport


def _make_smooth_rgb_block(rows: int, width: int, y_offset: int = 0) -> bytes:
    """Create a realistic 16-bit RGB image block with strong horizontal structure and smooth vertical continuity."""
    xs = np.arange(width, dtype=np.float32)
    ys = np.arange(y_offset, y_offset + rows, dtype=np.float32)[:, None]
    r = 30000.0 + 18000.0 * np.sin(xs * 0.03) + 25.0 * ys
    g = 25000.0 + 16000.0 * np.cos(xs * 0.025 + 0.5) + 20.0 * ys
    b = 20000.0 + 14000.0 * np.sin(xs * 0.04 + 1.2) + 15.0 * ys
    arr = np.stack([r, g, b], axis=2)
    return np.clip(arr, 0, 65535).astype("<u2").tobytes()


def _rotate_subcase_a(true_data: bytes, chunk_size: int = FS_G_READ_CHUNK_BYTES, pkt: int = 512) -> bytes:
    """Simulate GT-X900 / usbscan.sys Subcase A: b_real[0:pkt] moves to [chunk_size:chunk_size+pkt]."""
    pkt0 = true_data[:pkt]
    body = true_data[pkt : chunk_size + pkt]
    tail = true_data[chunk_size + pkt :]
    return body + pkt0 + tail + b"\x00"


def _rotate_subcase_b(true_data: bytes, err: int = 0, pkt: int = 512) -> bytes:
    """Simulate GT-X900 / usbscan.sys Subcase B (short block): b_real[0:pkt] moves to the very end."""
    return true_data[pkt:] + bytes([err]) + true_data[:pkt]


class _MockRotatedFsGTransport(EpsonTransport):
    """Minimal mock transport serving a 2-block FS G RGB scan with 512B rotation on block 1."""

    def __init__(self, header: bytes, blocks: list[bytes]) -> None:
        super().__init__()
        self._open = True
        self._header = header
        self._blocks = blocks
        self._rx = bytearray()
        self._blk_idx = 0
        self._max_packet_size = 512
        self.summary = EpsonDeviceSummary(device_path="mock://usbscan0", model_name="GT-X900", product_code="V700")

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> EpsonDeviceSummary:
        self._open = True
        return self.summary

    def close(self) -> None:
        self._open = False

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        pass

    def write(self, data: bytes) -> int:
        if data == b"\x1cW":
            self._rx.extend(bytes([ACK]))
        elif len(data) == 64:
            self._rx.extend(bytes([ACK]))
        elif data == b"\x1cG":
            self._rx.extend(self._header)
            if self._blk_idx < len(self._blocks):
                self._rx.extend(self._blocks[self._blk_idx])
                self._blk_idx += 1
        elif data == bytes([ACK]):
            if self._blk_idx < len(self._blocks):
                self._rx.extend(self._blocks[self._blk_idx])
                self._blk_idx += 1
        return len(data)

    def read(self, size: int, exact: bool = False) -> bytes:
        take = min(int(size), len(self._rx))
        out = bytes(self._rx[:take])
        del self._rx[:take]
        return out


class TestFsGPacketDerotate(unittest.TestCase):
    def test_subcase_a_150dpi_168960_bit_exact_recovery(self) -> None:
        w, rows = 880, 32
        bpl = w * 3 * 2  # 5280 B -> 32 * 5280 = 168960 B
        full = _make_smooth_rgb_block(rows * 2, w)
        prev_line = full[(rows - 1) * bpl : rows * bpl]
        true_blk = full[rows * bpl :]
        self.assertEqual(len(true_blk), 168960)

        rotated_raw = _rotate_subcase_a(true_blk)
        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            rotated_raw, len(true_blk), prev_line, bpl
        )
        self.assertTrue(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_a_2400dpi_240384_bit_exact_recovery(self) -> None:
        w, rows = 5008, 8
        bpl = w * 3 * 2  # 30048 B -> 8 * 30048 = 240384 B
        full = _make_smooth_rgb_block(rows * 2, w)
        prev_line = full[(rows - 1) * bpl : rows * bpl]
        true_blk = full[rows * bpl :]
        self.assertEqual(len(true_blk), 240384)

        rotated_raw = _rotate_subcase_a(true_blk)
        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            rotated_raw, len(true_blk), prev_line, bpl
        )
        self.assertTrue(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_a_clean_block_untouched(self) -> None:
        w, rows = 880, 32
        bpl = w * 3 * 2
        full = _make_smooth_rgb_block(rows * 2, w)
        prev_line = full[(rows - 1) * bpl : rows * bpl]
        true_blk = full[rows * bpl :]

        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            true_blk + b"\x00", len(true_blk), prev_line, bpl
        )
        self.assertFalse(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_a_flat_white_row0_rescued_by_seam_signals(self) -> None:
        w, rows = 880, 32
        bpl = w * 3 * 2
        full = _make_smooth_rgb_block(rows * 2, w)
        arr = np.frombuffer(full, dtype="<u2").reshape(rows * 2, w, 3).copy()
        # Make block boundary rows (31 and 32) completely flat white glass (0xFFFF).
        arr[rows - 1, :, :] = 65535
        arr[rows, :, :] = 65535
        full_flat = arr.tobytes()
        prev_line = full_flat[(rows - 1) * bpl : rows * bpl]
        true_blk = full_flat[rows * bpl :]

        rotated_raw = _rotate_subcase_a(true_blk)
        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            rotated_raw, len(true_blk), prev_line, bpl
        )
        self.assertTrue(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_a_1ch_ir_block_bit_exact_recovery(self) -> None:
        w, rows = 2000, 32
        bpl = w * 2  # 4000 B -> 32 * 4000 = 128000 B
        xs = np.arange(w, dtype=np.float32)
        ys = np.arange(rows * 2, dtype=np.float32)[:, None]
        ir = np.clip(40000.0 + 18000.0 * np.sin(xs * 0.02) + 15.0 * ys, 0, 65535).astype("<u2").tobytes()
        prev_line = ir[(rows - 1) * bpl : rows * bpl]
        true_blk = ir[rows * bpl :]

        rotated_raw = _rotate_subcase_a(true_blk)
        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            rotated_raw, len(true_blk), prev_line, bpl
        )
        self.assertTrue(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_b_short_block_recovers_false_0xff_err(self) -> None:
        w, rows = 880, 8
        bpl = w * 3 * 2  # 5280 B -> 8 * 5280 = 42240 B (< 66048 B)
        full = _make_smooth_rgb_block(rows * 2, w)
        # Put 0xFFFF in first 512 bytes of row 0 so the last byte becomes 0xFF when rotated.
        arr = np.frombuffer(full, dtype="<u2").reshape(rows * 2, w, 3).copy()
        arr[rows, :86, :] = 65535
        arr[rows - 1, :86, :] = 65535
        full_mod = arr.tobytes()
        prev_line = full_mod[(rows - 1) * bpl : rows * bpl]
        true_blk = full_mod[rows * bpl :]
        self.assertEqual(len(true_blk), 42240)

        rotated_raw = _rotate_subcase_b(true_blk, err=0)
        self.assertEqual(rotated_raw[-1], 0xFF)
        self.assertEqual(rotated_raw[len(true_blk) - 512], 0x00)

        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            rotated_raw, len(true_blk), prev_line, bpl
        )
        self.assertTrue(repaired)
        self.assertTrue(is_short)
        self.assertEqual(err, 0)
        self.assertEqual(data, true_blk)

    def test_subcase_b_genuine_hardware_error_not_suppressed(self) -> None:
        w, rows = 880, 8
        bpl = w * 3 * 2
        full = _make_smooth_rgb_block(rows * 2, w)
        prev_line = full[(rows - 1) * bpl : rows * bpl]
        true_blk = full[rows * bpl :]
        # Genuine hardware error: err byte at (cur_data_len - 512) is non-zero.
        bad = bytearray(true_blk + b"\x02")
        bad[len(true_blk) - 512] = 0x05

        data, err, repaired, is_short = repair_esci2_block_packet_rotation(
            bytes(bad), len(true_blk), prev_line, bpl
        )
        self.assertFalse(repaired)
        self.assertFalse(is_short)
        self.assertEqual(err, 0x02)
        self.assertEqual(data, bytes(bad[: len(true_blk)]))

    def test_scanner_pass_derotates_rotated_block_end_to_end(self) -> None:
        w, rows = 880, 32
        bpl = w * 3 * 2
        full = _make_smooth_rgb_block(rows * 2, w)
        blk0 = full[: rows * bpl]
        blk1 = full[rows * bpl :]
        hdr = struct.pack("<BBIII", 0x02, 0x12, len(blk0), 2, 0)

        tr = _MockRotatedFsGTransport(hdr, [blk0 + b"\x00", _rotate_subcase_a(blk1)])
        scanner = EpsonScanner(transport=tr)
        scanner._identity = parse_fs_identity(b"\x42\x38" + b"\x00" * 78)

        with patch("epson_studio.scanner.append_scan_debug_log") as mock_log:
            raw_out = scanner._run_esci2_pass_once(
                x_px=0,
                y_px=0,
                w_px=w,
                h_px=rows * 2,
                dpi=150,
                color_mode="rgb",
                film_type="color_negative",
                cancel_event=None,
                progress_cb=None,
                label="mock-derotate",
            )
        img_out = unpack_epson_16bit_rgb(raw_out, w, rows * 2)
        img_gt = unpack_epson_16bit_rgb(full, w, rows * 2)
        np.testing.assert_array_equal(img_out, img_gt)

        derotate_calls = [c for c in mock_log.call_args_list if c.args and c.args[0] == "epson_fsg_packet_derotate"]
        self.assertEqual(len(derotate_calls), 1)
        payload = derotate_calls[0].args[1]
        self.assertEqual(payload["derotated_count"], 1)
        self.assertEqual(payload["short_block_count"], 0)
        self.assertEqual(payload["sample_blocks"], [1])


if __name__ == "__main__":
    unittest.main()
