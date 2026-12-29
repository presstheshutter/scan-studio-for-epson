# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests verifying 512B-aligned ReadFile requests and buffering in EpsonUsbScanTransport."""
from __future__ import annotations

import ctypes
import sys
import unittest

from epson_studio.transport import EpsonUsbScanTransport


class _FakeKernel32:
    """Minimal mock of kernel32.ReadFile recording requested buffer lengths."""

    def __init__(self, responses: list[bytes]) -> None:
        self._responses = list(responses)
        self.req_sizes: list[int] = []

    def ReadFile(self, _handle, buf, n_to_read: int, lp_got, _overlapped) -> int:
        req = int(n_to_read)
        self.req_sizes.append(req)
        payload = self._responses.pop(0) if self._responses else b""
        if len(payload) > req:
            payload = payload[:req]
        ctypes.memmove(buf, payload, len(payload))
        ctypes.cast(lp_got, ctypes.POINTER(ctypes.c_ulong))[0] = len(payload)
        return 1

    def WriteFile(self, _handle, _buf, n_to_write: int, lp_written, _overlapped) -> int:
        ctypes.cast(lp_written, ctypes.POINTER(ctypes.c_ulong))[0] = int(n_to_write)
        return 1

    def CloseHandle(self, _handle) -> int:
        return 1


@unittest.skipUnless(sys.platform == "win32", "EpsonUsbScanTransport is Windows-only")
class TestUsbScanAlignedRead(unittest.TestCase):
    def _make_transport(self, responses: list[bytes]) -> tuple[EpsonUsbScanTransport, _FakeKernel32]:
        tr = EpsonUsbScanTransport()
        fake = _FakeKernel32(responses)
        tr._k32 = fake
        tr._handle = 1234
        tr._max_packet_size = 512
        return tr, fake

    def test_unaligned_exact_tail_read_is_512b_aligned(self) -> None:
        # Mirrors the FS G block tail read: 37,889 bytes (74 * 512 + 1).
        tail_data = b"A" * 37888 + b"\x00"
        tr, fake = self._make_transport([tail_data])
        got = tr.read(37889, exact=True)
        self.assertEqual(got, tail_data)
        self.assertEqual(fake.req_sizes, [38400])
        self.assertEqual(fake.req_sizes[0] % 512, 0)

    def test_single_byte_ack_read_requests_512b(self) -> None:
        tr, fake = self._make_transport([b"\x06"])
        got = tr.read(1, exact=True)
        self.assertEqual(got, b"\x06")
        self.assertEqual(fake.req_sizes, [512])

    def test_trailing_bytes_buffered_and_flushed(self) -> None:
        # status=146 14B header + stray 0x06 ACK in one 15B USB packet.
        pkt = b"\x02\x92" + b"\x00" * 12 + b"\x06"
        tr, fake = self._make_transport([pkt])
        hdr = tr.read(14, exact=False)
        self.assertEqual(len(hdr), 14)
        self.assertEqual(fake.req_sizes, [512])
        self.assertEqual(tr.flush_rx_buffer(), b"\x06")
        self.assertEqual(tr.flush_rx_buffer(), b"")

    def test_write_clears_stale_rx_buf(self) -> None:
        pkt = b"\x02\x92" + b"\x00" * 12 + b"\x06"
        tr, _fake = self._make_transport([pkt])
        tr.read(14, exact=False)
        tr.write(b"\x1cF")
        self.assertEqual(tr.flush_rx_buffer(), b"")

    def test_usbscan_read_error_records_rx_buf_len_and_req_size(self) -> None:
        from unittest.mock import patch
        from epson_studio.transport import EpsonTransportError

        class _PartialThenFailKernel32(_FakeKernel32):
            def __init__(self) -> None:
                super().__init__([b"B" * 65536])
                self.calls = 0

            def ReadFile(self, handle, buf, n_to_read: int, lp_got, overlapped) -> int:
                self.calls += 1
                if self.calls == 1:
                    return super().ReadFile(handle, buf, n_to_read, lp_got, overlapped)
                self.req_sizes.append(int(n_to_read))
                return 0

            def DeviceIoControl(self, *_args) -> int:
                return 1

            def CancelIoEx(self, *_args) -> int:
                return 1

        tr = EpsonUsbScanTransport()
        fake = _PartialThenFailKernel32()
        tr._k32 = fake
        tr._handle = 1234
        tr._max_packet_size = 512
        with patch("epson_studio.transport.ctypes.get_last_error", return_value=121):
            with self.assertRaises(EpsonTransportError) as ctx:
                tr.read(100000, exact=True)
        self.assertEqual(ctx.exception.winerror, 121)
        self.assertEqual(ctx.exception.rx_buf_len, 65536)
        self.assertEqual(ctx.exception.req_size, 34816)  # ceil(34464 / 512) * 512

    def test_large_read_caps_each_request_at_65536(self) -> None:
        chunk1 = b"1" * 65536
        chunk2 = b"2" * 65536
        chunk3 = b"3" * 37888 + b"\x00"
        tr, fake = self._make_transport([chunk1, chunk2, chunk3])
        got = tr.read(168961, exact=True)
        self.assertEqual(len(got), 168961)
        self.assertEqual(fake.req_sizes, [65536, 65536, 38400])
        self.assertTrue(all(sz % 512 == 0 for sz in fake.req_sizes))


if __name__ == "__main__":
    unittest.main()
