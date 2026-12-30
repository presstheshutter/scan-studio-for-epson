# SPDX-License-Identifier: GPL-3.0-or-later
"""USB transport abstraction and discovery for Epson Perfection V700/V750/V800/V850 flatbed scanners."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
import threading
import time
from typing import Optional

if sys.platform == "win32":
    from ctypes import wintypes
else:
    wintypes = None  # type: ignore[assignment]

EPSON_USB_VID = 0x04B8

SUPPORTED_EPSON_PIDS: dict[int, tuple[str, str]] = {
    0x012C: ("V700", "Epson Perfection V700 / V750 (GT-X900 / GT-X970)"),
    0x0151: ("V850", "Epson Perfection V800 / V850 (GT-X980)"),
}

FILE_DEVICE_USB_SCAN = 0x8000
IOCTL_INDEX = 0x0800


def _ctl_code(device_type: int, function: int, method: int = 0, access: int = 0) -> int:
    return (device_type << 16) | (access << 14) | (function << 2) | method


IOCTL_CANCEL_IO = _ctl_code(FILE_DEVICE_USB_SCAN, IOCTL_INDEX + 1)
IOCTL_GET_DEVICE_DESCRIPTOR = _ctl_code(FILE_DEVICE_USB_SCAN, IOCTL_INDEX + 6)
IOCTL_RESET_PIPE = _ctl_code(FILE_DEVICE_USB_SCAN, IOCTL_INDEX + 7)
IOCTL_GET_PIPE_CONFIGURATION = _ctl_code(FILE_DEVICE_USB_SCAN, IOCTL_INDEX + 10)
IOCTL_SET_TIMEOUT = _ctl_code(FILE_DEVICE_USB_SCAN, IOCTL_INDEX + 11)

PIPE_RESET_ALL = 3  # usbscan.h: EVENT=0, READ=1, WRITE=2, ALL=3
ERROR_FILE_NOT_FOUND = 2
ERROR_INVALID_HANDLE = 6
ERROR_BAD_COMMAND = 22
ERROR_GEN_FAILURE = 31
ERROR_SEM_TIMEOUT = 121
ERROR_OPERATION_ABORTED = 995
ERROR_IO_DEVICE = 1117
ERROR_DEVICE_NOT_CONNECTED = 1167
_DISCONNECT_WIN_ERRORS = {
    ERROR_FILE_NOT_FOUND,
    ERROR_INVALID_HANDLE,
    ERROR_BAD_COMMAND,
    ERROR_GEN_FAILURE,
    ERROR_IO_DEVICE,
    ERROR_DEVICE_NOT_CONNECTED,
}
_TIMEOUT_WIN_ERRORS = {
    ERROR_SEM_TIMEOUT,
}
_RECOVERABLE_STALE_HANDLE_ERRORS = _DISCONNECT_WIN_ERRORS | _TIMEOUT_WIN_ERRORS | {ERROR_OPERATION_ABORTED}

_LIBUSB_TIMEOUT_ERRNOS = {60, 110}       # macOS ETIMEDOUT=60, Linux ETIMEDOUT=110
_LIBUSB_OVERFLOW_ERRNOS = {75, 84}       # Linux EOVERFLOW=75, macOS EOVERFLOW=84
_LIBUSB_PIPE_ERRNOS = {32}               # EPIPE=32 (stalled endpoint)
_LIBUSB_DISCONNECT_ERRNOS = {5, 6, 19}   # EIO=5, ENXIO=6, ENODEV=19

if sys.platform == "win32":
    class _DEVICE_DESCRIPTOR(ctypes.Structure):
        _fields_ = [
            ("usVendorId", wintypes.USHORT),
            ("usProductId", wintypes.USHORT),
            ("usBcdDevice", wintypes.USHORT),
            ("usLanguageId", wintypes.USHORT),
        ]

    class _USBSCAN_PIPE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("MaximumPacketSize", wintypes.USHORT),
            ("EndpointAddress", ctypes.c_ubyte),
            ("Interval", ctypes.c_ubyte),
            ("PipeType", ctypes.c_int),
        ]

    class _USBSCAN_PIPE_CONFIGURATION(ctypes.Structure):
        _fields_ = [
            ("NumberOfPipes", wintypes.ULONG),
            ("PipeInfo", _USBSCAN_PIPE_INFORMATION * 8),
        ]

    class _USBSCAN_TIMEOUT(ctypes.Structure):
        _fields_ = [
            ("TimeoutRead", wintypes.ULONG),
            ("TimeoutWrite", wintypes.ULONG),
            ("TimeoutEvent", wintypes.ULONG),
        ]


class EpsonTransportError(RuntimeError):
    """Low-level USB transport failure for Epson flatbed scanners."""

    def __init__(
        self,
        message: str,
        *,
        winerror: Optional[int] = None,
        errno: Optional[int] = None,
        disconnected: bool = False,
        aborted: bool = False,
        timeout: bool = False,
        rx_buf_len: Optional[int] = None,
        req_size: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.winerror = winerror
        self.errno = errno
        self.rx_buf_len = rx_buf_len
        self.req_size = req_size
        self.is_disconnected = (
            bool(disconnected)
            or (winerror in _DISCONNECT_WIN_ERRORS)
            or (errno in _LIBUSB_DISCONNECT_ERRNOS)
        )
        self.is_aborted = (
            bool(aborted)
            or (winerror == ERROR_OPERATION_ABORTED)
            or (errno in (_LIBUSB_OVERFLOW_ERRNOS | _LIBUSB_PIPE_ERRNOS))
        )
        self.is_timeout = (
            bool(timeout)
            or (winerror in _TIMEOUT_WIN_ERRORS)
            or (errno in _LIBUSB_TIMEOUT_ERRNOS)
        )

    @property
    def needs_reopen(self) -> bool:
        return (
            self.is_disconnected
            or self.is_aborted
            or self.is_timeout
            or (self.winerror in _RECOVERABLE_STALE_HANDLE_ERRORS)
        )


@dataclass
class EpsonDeviceSummary:
    """Normalized summary for a discovered Epson USB flatbed scanner."""

    device_path: str
    bus_type: str = "usb"
    model_name: str = ""
    product_code: str = ""
    vendor_id: int = EPSON_USB_VID
    product_id: int = 0
    bcd_device: int = 0
    max_packet_size: int = 512

    def display_label(self) -> str:
        bus_tag = "SIM" if self.bus_type == "sim" else "USB"
        name = self.model_name or self.product_code or f"Epson Scanner (PID 0x{self.product_id:04X})"
        return f"[{bus_tag}] {name} ({self.device_path})"


class EpsonTransport:
    """Abstract bidirectional byte transport for Epson ESC/I-2 scanners."""

    def __init__(self) -> None:
        self.summary: Optional[EpsonDeviceSummary] = None

    @property
    def is_open(self) -> bool:
        return False

    def open(self) -> EpsonDeviceSummary:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def reopen(
        self,
        delay_s: float = 1.5,
        cancel_event: Optional[threading.Event] = None,
    ) -> EpsonDeviceSummary:
        """Close the current handle, wait for USB/firmware settle, and reopen the scanner."""
        try:
            self.cancel_io()
        except Exception:
            pass
        self.close()
        wait_s = max(0.0, float(delay_s))
        if wait_s > 0.0:
            if cancel_event is not None:
                if cancel_event.wait(wait_s):
                    raise InterruptedError("사용자 요청으로 Epson 스캔이 중단되었습니다.")
            else:
                time.sleep(wait_s)
        return self.open()

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        raise NotImplementedError

    def cancel_io(self) -> None:
        return

    def reset_pipe(self) -> bool:
        return False

    def flush_rx_buffer(self) -> bytes:
        """Discard and return any software-buffered unread Bulk-IN bytes."""
        return b""

    def reset_device(self) -> bool:
        """Optional low-level USB bus device reset (implemented by libusb backend only)."""
        return False

    def probe(self) -> bool:
        """Return True if the open transport handle is still alive."""
        return self.is_open

    def write(self, data: bytes) -> int:
        raise NotImplementedError

    def read(self, size: int, exact: bool = False) -> bytes:
        raise NotImplementedError

    def exchange(self, cmd: bytes, read_len: int, exact: bool = False) -> bytes:
        self.write(cmd)
        if read_len <= 0:
            return b""
        return self.read(read_len, exact=exact)

    def __enter__(self) -> "EpsonTransport":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class EpsonUsbScanTransport(EpsonTransport):
    """Windows usbscan.sys transport for Epson Perfection V700/V750/V800/V850."""

    def __init__(self, device_path: Optional[str] = None, read_timeout_s: int = 120, write_timeout_s: int = 15):
        super().__init__()
        if sys.platform != "win32":
            raise EpsonTransportError(
                "EpsonUsbScanTransport(usbscan.sys)는 Windows 전용입니다. macOS/Linux에서는 EpsonLibUsbTransport를 사용해 주세요."
            )
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateFileW.restype = wintypes.HANDLE
        self._handle: Optional[int] = None
        self._device_path = device_path
        self._last_product_id: Optional[int] = None
        self._read_timeout_s = int(read_timeout_s)
        self._write_timeout_s = int(write_timeout_s)
        self._max_packet_size: int = 512
        self._rx_buf = bytearray()
        self._io_lock = threading.RLock()

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    @classmethod
    def discover(cls, include_all_epson: bool = False) -> list[EpsonDeviceSummary]:
        """Discover Epson scanners bound to Windows usbscan.sys (\\\\.\\usbscan0..15)."""
        if sys.platform != "win32":
            return []
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        invalid = wintypes.HANDLE(-1).value
        found: list[EpsonDeviceSummary] = []

        for idx in range(16):
            path = rf"\\.\usbscan{idx}"
            h = k32.CreateFileW(
                path,
                0x80000000 | 0x40000000,
                0x00000001 | 0x00000002,
                None,
                3,
                0,
                None,
            )
            if h == invalid or not h:
                continue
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
                if not ok or desc.usVendorId != EPSON_USB_VID:
                    continue
                if not include_all_epson and desc.usProductId not in SUPPORTED_EPSON_PIDS:
                    continue
                code, model_name = SUPPORTED_EPSON_PIDS.get(
                    int(desc.usProductId),
                    (f"PID_{desc.usProductId:04X}", f"Epson USB Scanner (0x{desc.usProductId:04X})"),
                )
                max_pkt = 512
                pipes = _USBSCAN_PIPE_CONFIGURATION()
                if k32.DeviceIoControl(
                    h,
                    IOCTL_GET_PIPE_CONFIGURATION,
                    None,
                    0,
                    ctypes.byref(pipes),
                    ctypes.sizeof(pipes),
                    ctypes.byref(ret),
                    None,
                ):
                    for pi in range(min(int(pipes.NumberOfPipes), 8)):
                        if pipes.PipeInfo[pi].MaximumPacketSize > 0:
                            max_pkt = int(pipes.PipeInfo[pi].MaximumPacketSize)
                            break
                found.append(
                    EpsonDeviceSummary(
                        device_path=path,
                        bus_type="usb",
                        model_name=model_name,
                        product_code=code,
                        vendor_id=int(desc.usVendorId),
                        product_id=int(desc.usProductId),
                        bcd_device=int(desc.usBcdDevice),
                        max_packet_size=max_pkt,
                    )
                )
            finally:
                k32.CloseHandle(h)
        return found

    def probe(self) -> bool:
        """Verify the open usbscan.sys handle is still valid; auto-close if stale."""
        with self._io_lock:
            if self._handle is None:
                return False
            desc = _DEVICE_DESCRIPTOR()
            ret = wintypes.DWORD(0)
            ok = self._k32.DeviceIoControl(
                self._handle,
                IOCTL_GET_DEVICE_DESCRIPTOR,
                None,
                0,
                ctypes.byref(desc),
                ctypes.sizeof(desc),
                ctypes.byref(ret),
                None,
            )
            if not ok or int(desc.usVendorId) != EPSON_USB_VID:
                self.close()
                return False
            return True

    def open(self) -> EpsonDeviceSummary:
        with self._io_lock:
            if self._handle is not None and self.summary is not None:
                if self.probe():
                    return self.summary
            devices = self.discover(include_all_epson=True)
            if self._device_path:
                matched = [d for d in devices if d.device_path.lower() == self._device_path.lower()]
                if matched:
                    target = matched[0]
                elif devices:
                    # Windows usbscan.sys often renumbers \\.\usbscanN after power-cycle/replug.
                    pid_matched = [
                        d for d in devices if self._last_product_id is not None and d.product_id == self._last_product_id
                    ]
                    preferred = [d for d in devices if d.product_id in SUPPORTED_EPSON_PIDS]
                    target = pid_matched[0] if pid_matched else (preferred[0] if preferred else devices[0])
                    self._device_path = target.device_path
                else:
                    raise EpsonTransportError(
                        f"지정한 Epson USB 경로를 찾을 수 없습니다: {self._device_path}",
                        disconnected=True,
                    )
            else:
                preferred = [d for d in devices if d.product_id in SUPPORTED_EPSON_PIDS]
                if not preferred and not devices:
                    raise EpsonTransportError(
                        "Epson Perfection V700/V750/V800/V850 USB 스캐너를 찾을 수 없습니다. "
                        "전원, USB 케이블 및 Windows Epson 스캐너 드라이버(usbscan.sys)를 확인하세요.",
                        disconnected=True,
                    )
                target = preferred[0] if preferred else devices[0]

            invalid = wintypes.HANDLE(-1).value
            h = self._k32.CreateFileW(
                target.device_path,
                0x80000000 | 0x40000000,
                0x00000001 | 0x00000002,
                None,
                3,
                0,
                None,
            )
            if h == invalid or not h:
                err = ctypes.get_last_error()
                raise EpsonTransportError(
                    f"Epson USB 장치 열기 실패 ({target.device_path}, WinError={err})",
                    winerror=err,
                )
            self._handle = h
            self.summary = target
            self._last_product_id = int(target.product_id)
            self._max_packet_size = max(64, int(target.max_packet_size or 512))
            self._rx_buf.clear()
            self.set_timeouts(self._read_timeout_s, self._write_timeout_s)
            return target

    def close(self) -> None:
        with self._io_lock:
            self._rx_buf.clear()
            if self._handle is not None:
                try:
                    self._k32.CloseHandle(self._handle)
                finally:
                    self._handle = None
                    self.summary = None
            else:
                self.summary = None

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        with self._io_lock:
            self._read_timeout_s = int(read_s)
            self._write_timeout_s = int(write_s)
            if self._handle is None:
                return
            tmo = _USBSCAN_TIMEOUT(
                TimeoutRead=max(1, int(read_s)),
                TimeoutWrite=max(1, int(write_s)),
                TimeoutEvent=max(1, int(event_s)),
            )
            ret = wintypes.DWORD(0)
            ok = self._k32.DeviceIoControl(
                self._handle,
                IOCTL_SET_TIMEOUT,
                ctypes.byref(tmo),
                ctypes.sizeof(tmo),
                None,
                0,
                ctypes.byref(ret),
                None,
            )
            if not ok:
                err = ctypes.get_last_error()
                if err in _DISCONNECT_WIN_ERRORS:
                    self.close()
                    raise EpsonTransportError(
                        f"Epson USB 타임아웃 설정 실패 (WinError={err})",
                        winerror=err,
                    )

    def cancel_io(self) -> None:
        h = self._handle
        if h is None:
            return
        try:
            ret = wintypes.DWORD(0)
            self._k32.DeviceIoControl(h, IOCTL_CANCEL_IO, None, 0, None, 0, ctypes.byref(ret), None)
        except Exception:
            pass
        try:
            cancel_ex = getattr(self._k32, "CancelIoEx", None)
            if cancel_ex is not None:
                cancel_ex(h, None)
        except Exception:
            pass

    def _reset_pipe_unlocked(self) -> bool:
        if self._handle is None:
            return False
        pt = wintypes.DWORD(PIPE_RESET_ALL)
        ret = wintypes.DWORD(0)
        ok = self._k32.DeviceIoControl(
            self._handle,
            IOCTL_RESET_PIPE,
            ctypes.byref(pt),
            ctypes.sizeof(pt),
            None,
            0,
            ctypes.byref(ret),
            None,
        )
        return bool(ok)

    def reset_pipe(self) -> bool:
        with self._io_lock:
            self._rx_buf.clear()
            if self._handle is None:
                return False
            ok = self._reset_pipe_unlocked()
            if not ok:
                err = ctypes.get_last_error()
                if err in _DISCONNECT_WIN_ERRORS:
                    self.close()
            return ok

    def _invalidate_on_io_error(self, winerror: int) -> None:
        """Cancel pending IRP (if still attached) and release stale usbscan.sys handle.

        Avoids blind IOCTL_RESET_PIPE on normal read/write timeouts because CLEAR_FEATURE(HALT)
        mid-transfer can desync DATA0/DATA1 toggles on Epson V700 USB firmware; pipe reset is
        performed explicitly as a last resort during session recovery.
        """
        if self._handle is None:
            return
        if winerror not in _DISCONNECT_WIN_ERRORS:
            try:
                self.cancel_io()
            except Exception:
                pass
        self.close()

    def flush_rx_buffer(self) -> bytes:
        with self._io_lock:
            if not self._rx_buf:
                return b""
            data = bytes(self._rx_buf)
            self._rx_buf.clear()
            return data

    def _aligned_req_size(self, needed: int) -> int:
        max_pkt = max(64, int(self._max_packet_size or 512))
        req = ((max(1, int(needed)) + max_pkt - 1) // max_pkt) * max_pkt
        return min(65536, max(max_pkt, req))

    def write(self, data: bytes) -> int:
        with self._io_lock:
            if self._handle is None:
                raise EpsonTransportError("Epson USB 장치가 열려 있지 않습니다.", disconnected=True)
            # Clear stale unread tail bytes before starting a new half-duplex command.
            self._rx_buf.clear()
            buf = ctypes.create_string_buffer(data, len(data))
            written = wintypes.DWORD(0)
            ok = self._k32.WriteFile(
                self._handle,
                buf,
                len(data),
                ctypes.byref(written),
                None,
            )
            if not ok:
                err = ctypes.get_last_error()
                self._invalidate_on_io_error(err)
                raise EpsonTransportError(f"Epson USB 쓰기 실패 (WinError={err})", winerror=err)
            return int(written.value)

    def read(self, size: int, exact: bool = False) -> bytes:
        with self._io_lock:
            if self._handle is None:
                raise EpsonTransportError("Epson USB 장치가 열려 있지 않습니다.", disconnected=True)
            if size <= 0:
                return b""
            want = int(size)
            if not exact:
                if not self._rx_buf:
                    req = self._aligned_req_size(want)
                    buf = ctypes.create_string_buffer(req)
                    got = wintypes.DWORD(0)
                    ok = self._k32.ReadFile(self._handle, buf, req, ctypes.byref(got), None)
                    if not ok:
                        err = ctypes.get_last_error()
                        buffered_len = len(self._rx_buf)
                        self._invalidate_on_io_error(err)
                        raise EpsonTransportError(
                            f"Epson USB 읽기 실패 (WinError={err})",
                            winerror=err,
                            rx_buf_len=buffered_len,
                            req_size=req,
                        )
                    n = int(got.value)
                    if n > 0:
                        self._rx_buf.extend(buf.raw[:n])
                take = min(want, len(self._rx_buf))
                out = bytes(self._rx_buf[:take])
                del self._rx_buf[:take]
                return out
            while len(self._rx_buf) < want:
                needed = want - len(self._rx_buf)
                req = self._aligned_req_size(needed)
                buf = ctypes.create_string_buffer(req)
                got = wintypes.DWORD(0)
                ok = self._k32.ReadFile(self._handle, buf, req, ctypes.byref(got), None)
                if not ok:
                    err = ctypes.get_last_error()
                    buffered_len = len(self._rx_buf)
                    self._invalidate_on_io_error(err)
                    raise EpsonTransportError(
                        f"Epson USB 읽기 실패 (WinError={err})",
                        winerror=err,
                        rx_buf_len=buffered_len,
                        req_size=req,
                    )
                n = int(got.value)
                if n == 0:
                    break
                self._rx_buf.extend(buf.raw[:n])
            take = min(want, len(self._rx_buf))
            out = bytes(self._rx_buf[:take])
            del self._rx_buf[:take]
            return out


def _find_bundled_libusb() -> Optional[str]:
    """Locate a bundled libusb library inside a PyInstaller frozen app if present."""
    from pathlib import Path

    if not getattr(sys, "frozen", False):
        return None
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    candidates = [
        base / "libusb-1.0.dylib",
        base.parent / "Frameworks" / "libusb-1.0.dylib",
        base / "libusb-1.0.so.0",
        base / "libusb-1.0.so",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def _get_libusb_backend():
    bundled = _find_bundled_libusb()
    if not bundled:
        return None
    try:
        import usb.backend.libusb1

        return usb.backend.libusb1.get_backend(find_library=lambda _name: bundled)
    except Exception:
        return None


class EpsonLibUsbTransport(EpsonTransport):
    """macOS/Linux libusb bulk transport for Epson Perfection V700/V850."""

    def __init__(self, device_path: Optional[str] = None, read_timeout_s: int = 120, write_timeout_s: int = 15):
        super().__init__()
        self._device_path = device_path
        self._read_timeout_s = int(read_timeout_s)
        self._write_timeout_s = int(write_timeout_s)
        self._dev = None
        self._ep_in = None
        self._ep_out = None
        self._intf_num = 0
        self._max_packet_size: int = 512
        self._rx_buf = bytearray()
        self._last_product_id: Optional[int] = None
        self._io_lock = threading.RLock()

    @property
    def is_open(self) -> bool:
        return self._dev is not None

    @classmethod
    def discover(cls, include_all_epson: bool = False) -> list[EpsonDeviceSummary]:
        try:
            import usb.core
        except ImportError:
            return []
        found: list[EpsonDeviceSummary] = []
        try:
            devs = usb.core.find(find_all=True, idVendor=EPSON_USB_VID, backend=_get_libusb_backend()) or []
            for dev in devs:
                pid = int(getattr(dev, "idProduct", 0))
                if not include_all_epson and pid not in SUPPORTED_EPSON_PIDS:
                    continue
                code, model_name = SUPPORTED_EPSON_PIDS.get(
                    pid,
                    (f"PID_{pid:04X}", f"Epson USB Scanner (0x{pid:04X})"),
                )
                bus = getattr(dev, "bus", 0)
                addr = getattr(dev, "address", 0)
                found.append(
                    EpsonDeviceSummary(
                        device_path=f"libusb:{bus}:{addr}",
                        bus_type="usb",
                        model_name=model_name,
                        product_code=code,
                        vendor_id=EPSON_USB_VID,
                        product_id=pid,
                        bcd_device=int(getattr(dev, "bcdDevice", 0)),
                    )
                )
        except Exception:
            return []
        return found

    def open(self) -> EpsonDeviceSummary:
        with self._io_lock:
            if self._dev is not None and self.summary is not None:
                return self.summary
            try:
                import usb.core
                import usb.util
            except ImportError as exc:
                raise EpsonTransportError(
                    "pyusb / libusb가 설치되어 있지 않습니다. macOS에서는 'brew install libusb' 및 'pip install pyusb'가 필요합니다."
                ) from exc

            devs = list(usb.core.find(find_all=True, idVendor=EPSON_USB_VID, backend=_get_libusb_backend()) or [])
            target_dev = None
            if self._device_path:
                for dev in devs:
                    path = f"libusb:{getattr(dev, 'bus', 0)}:{getattr(dev, 'address', 0)}"
                    if path == self._device_path:
                        target_dev = dev
                        break
            if target_dev is None and self._last_product_id is not None:
                for dev in devs:
                    if int(getattr(dev, "idProduct", 0)) == self._last_product_id:
                        target_dev = dev
                        break
            if target_dev is None:
                for dev in devs:
                    pid = int(getattr(dev, "idProduct", 0))
                    if pid in SUPPORTED_EPSON_PIDS:
                        target_dev = dev
                        break
            if target_dev is None and devs:
                target_dev = devs[0]
            if target_dev is None:
                raise EpsonTransportError(
                    "Epson Perfection V700/V750/V800/V850 USB 장치를 찾을 수 없습니다.",
                    disconnected=True,
                )

            try:
                if sys.platform.startswith("linux") and target_dev.is_kernel_driver_active(0):
                    target_dev.detach_kernel_driver(0)
            except Exception:
                pass
            try:
                cfg = target_dev.get_active_configuration()
            except Exception:
                cfg = None
            if cfg is None:
                try:
                    target_dev.set_configuration()
                    cfg = target_dev.get_active_configuration()
                except Exception as exc:
                    self._raise_libusb_open_error("장치 구성(set_configuration)", exc, dev=target_dev)
            try:
                intf = cfg[(0, 0)]
                self._intf_num = int(intf.bInterfaceNumber)
                usb.util.claim_interface(target_dev, self._intf_num)
            except Exception as exc:
                self._raise_libusb_open_error("인터페이스 점유(claim_interface)", exc, dev=target_dev)
            self._ep_out = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: (
                    usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
                    and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK
                ),
            )
            self._ep_in = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: (
                    usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
                    and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK
                ),
            )
            if self._ep_in is None or self._ep_out is None:
                raise EpsonTransportError("Epson USB Bulk IN/OUT 엔드포인트를 찾을 수 없습니다.", disconnected=True)
            max_pkt = max(64, int(getattr(self._ep_in, "wMaxPacketSize", 512) or 512))
            self._max_packet_size = max_pkt
            self._rx_buf.clear()
            self._dev = target_dev
            pid = int(target_dev.idProduct)
            self._last_product_id = pid
            code, model_name = SUPPORTED_EPSON_PIDS.get(pid, (f"PID_{pid:04X}", f"Epson USB Scanner (0x{pid:04X})"))
            self.summary = EpsonDeviceSummary(
                device_path=f"libusb:{getattr(target_dev, 'bus', 0)}:{getattr(target_dev, 'address', 0)}",
                bus_type="usb",
                model_name=model_name,
                product_code=code,
                vendor_id=EPSON_USB_VID,
                product_id=pid,
                bcd_device=int(getattr(target_dev, "bcdDevice", 0)),
                max_packet_size=max_pkt,
            )
            self._device_path = self.summary.device_path
            return self.summary

    def close(self) -> None:
        with self._io_lock:
            self._rx_buf.clear()
            if self._dev is not None:
                try:
                    import usb.util

                    usb.util.release_interface(self._dev, self._intf_num)
                    usb.util.dispose_resources(self._dev)
                except Exception:
                    pass
                finally:
                    self._dev = None
                    self._ep_in = None
                    self._ep_out = None
                    self.summary = None
            else:
                self.summary = None

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        self._read_timeout_s = int(read_s)
        self._write_timeout_s = int(write_s)

    def flush_rx_buffer(self) -> bytes:
        with self._io_lock:
            if not self._rx_buf:
                return b""
            out = bytes(self._rx_buf)
            self._rx_buf.clear()
            return out

    def reset_pipe(self) -> bool:
        with self._io_lock:
            self._rx_buf.clear()
            if self._dev is None:
                return False
            cleared_any = False
            disconnected = False
            for ep in (self._ep_in, self._ep_out):
                if ep is None:
                    continue
                addr = getattr(ep, "bEndpointAddress", None)
                if addr is None:
                    continue
                try:
                    self._dev.clear_halt(addr)
                    cleared_any = True
                except Exception as exc:
                    err_no = getattr(exc, "errno", None)
                    if err_no in _LIBUSB_DISCONNECT_ERRNOS:
                        disconnected = True
            if disconnected:
                self.close()
                return False
            return cleared_any

    def reset_device(self) -> bool:
        with self._io_lock:
            self._rx_buf.clear()
            if self._dev is None:
                return False
            ok = False
            try:
                self._dev.reset()
                ok = True
            except Exception:
                ok = False
            finally:
                self.close()
            return ok

    def _raise_libusb_open_error(self, op_label: str, exc: Exception, dev=None) -> None:
        if dev is not None:
            try:
                import usb.util

                usb.util.dispose_resources(dev)
            except Exception:
                pass
        err_no = getattr(exc, "errno", None)
        backend_code = getattr(exc, "backend_error_code", None)
        msg_low = str(exc).lower()
        if (
            err_no in (13, 16)
            or backend_code in (-3, -6)
            or "busy" in msg_low
            or "access" in msg_low
        ):
            raise EpsonTransportError(
                f"Epson libusb {op_label} 실패: {exc}\n"
                "다른 프로그램이 스캐너를 점유 중입니다. macOS의 이미지 캡처(Image Capture), "
                "미리보기(Preview), Epson Scan, Epson Scanner Monitor 등을 완전히 종료한 뒤 다시 시도하세요.",
                errno=err_no,
                disconnected=True,
            ) from exc
        raise EpsonTransportError(
            f"Epson libusb {op_label} 실패: {exc}",
            errno=err_no,
            disconnected=True,
        ) from exc

    def _raise_libusb_error(self, op_label: str, exc: Exception) -> None:
        err_no = getattr(exc, "errno", None)
        backend_code = getattr(exc, "backend_error_code", None)
        exc_name = type(exc).__name__
        msg_low = str(exc).lower()
        if (
            err_no in _LIBUSB_TIMEOUT_ERRNOS
            or backend_code == -7
            or exc_name == "USBTimeoutError"
            or "timed out" in msg_low
        ):
            # Keep handle open on timeout so _drain_short_reply() and wait_until_warm() continue cleanly.
            raise EpsonTransportError(
                f"Epson libusb {op_label} 실패: {exc}",
                errno=err_no,
                timeout=True,
            ) from exc
        if err_no in _LIBUSB_OVERFLOW_ERRNOS or backend_code == -8 or "overflow" in msg_low:
            # Overflow is a host buffer-size error, not an endpoint STALL; avoid clear_halt() here
            # to prevent DATA0/DATA1 toggle desync. clear_halt() is reserved for Stage 3 reset_pipe().
            self._rx_buf.clear()
            raise EpsonTransportError(
                f"Epson libusb {op_label} 실패: {exc}",
                errno=err_no,
                aborted=True,
            ) from exc
        if err_no in _LIBUSB_PIPE_ERRNOS or backend_code == -9 or "pipe" in msg_low:
            self._rx_buf.clear()
            raise EpsonTransportError(
                f"Epson libusb {op_label} 실패: {exc}",
                errno=err_no,
                aborted=True,
            ) from exc
        self.close()
        raise EpsonTransportError(
            f"Epson libusb {op_label} 실패: {exc}",
            errno=err_no,
            disconnected=True,
        ) from exc

    def _aligned_req_size(self, needed: int) -> int:
        max_pkt = max(64, int(self._max_packet_size or 512))
        req = ((max(1, int(needed)) + max_pkt - 1) // max_pkt) * max_pkt
        return min(65536, max(max_pkt, req))

    def write(self, data: bytes) -> int:
        with self._io_lock:
            if self._ep_out is None:
                raise EpsonTransportError("Epson libusb 장치가 열려 있지 않습니다.", disconnected=True)
            # Clear stale unread tail bytes before starting a new half-duplex command.
            self._rx_buf.clear()
            try:
                return int(self._ep_out.write(data, timeout=max(1, self._write_timeout_s) * 1000))
            except Exception as exc:
                self._raise_libusb_error("쓰기", exc)
                raise  # unreachable

    def read(self, size: int, exact: bool = False) -> bytes:
        with self._io_lock:
            if self._ep_in is None:
                raise EpsonTransportError("Epson libusb 장치가 열려 있지 않습니다.", disconnected=True)
            if size <= 0:
                return b""
            want = int(size)
            timeout_ms = max(1, self._read_timeout_s) * 1000
            try:
                if not exact:
                    if not self._rx_buf:
                        pkt = bytes(self._ep_in.read(self._aligned_req_size(want), timeout=timeout_ms))
                        self._rx_buf.extend(pkt)
                    take = min(want, len(self._rx_buf))
                    out = bytes(self._rx_buf[:take])
                    del self._rx_buf[:take]
                    return out
                while len(self._rx_buf) < want:
                    needed = want - len(self._rx_buf)
                    pkt = bytes(self._ep_in.read(self._aligned_req_size(needed), timeout=timeout_ms))
                    if not pkt:
                        break
                    self._rx_buf.extend(pkt)
                take = min(want, len(self._rx_buf))
                out = bytes(self._rx_buf[:take])
                del self._rx_buf[:take]
                return out
            except Exception as exc:
                self._raise_libusb_error("읽기", exc)
                raise  # unreachable


def discover_epson_scanners(include_all_epson: bool = False) -> list[EpsonDeviceSummary]:
    """Discover connected Epson Perfection V700/V850 USB scanners."""
    if sys.platform == "win32":
        return EpsonUsbScanTransport.discover(include_all_epson=include_all_epson)
    return EpsonLibUsbTransport.discover(include_all_epson=include_all_epson)


def create_epson_transport(summary: Optional[EpsonDeviceSummary] = None) -> EpsonTransport:
    """Create platform-appropriate EpsonTransport for an optional discovered device."""
    path = summary.device_path if summary is not None else None
    if sys.platform == "win32":
        return EpsonUsbScanTransport(device_path=path)
    return EpsonLibUsbTransport(device_path=path)
