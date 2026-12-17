# SPDX-License-Identifier: GPL-3.0-or-later
"""USB transport abstraction and discovery for Epson Perfection V700/V750/V800/V850 flatbed scanners."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
import threading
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
ERROR_OPERATION_ABORTED = 995
ERROR_DEVICE_NOT_CONNECTED = 1167
_DISCONNECT_WIN_ERRORS = {
    ERROR_FILE_NOT_FOUND,
    ERROR_INVALID_HANDLE,
    ERROR_DEVICE_NOT_CONNECTED,
}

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
        disconnected: bool = False,
        aborted: bool = False,
    ) -> None:
        super().__init__(message)
        self.winerror = winerror
        self.is_disconnected = bool(disconnected) or (winerror in _DISCONNECT_WIN_ERRORS)
        self.is_aborted = bool(aborted) or (winerror == ERROR_OPERATION_ABORTED)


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

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        raise NotImplementedError

    def cancel_io(self) -> None:
        return

    def reset_pipe(self) -> bool:
        return False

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

    def __init__(self, device_path: Optional[str] = None, read_timeout_s: int = 30, write_timeout_s: int = 15):
        super().__init__()
        if sys.platform != "win32":
            raise EpsonTransportError(
                "EpsonUsbScanTransport(usbscan.sys)는 Windows 전용입니다. macOS/Linux에서는 EpsonLibUsbTransport를 사용해 주세요."
            )
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateFileW.restype = wintypes.HANDLE
        self._handle: Optional[int] = None
        self._device_path = device_path
        self._read_timeout_s = int(read_timeout_s)
        self._write_timeout_s = int(write_timeout_s)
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

    def open(self) -> EpsonDeviceSummary:
        with self._io_lock:
            if self._handle is not None and self.summary is not None:
                return self.summary
            devices = self.discover(include_all_epson=True)
            if self._device_path:
                matched = [d for d in devices if d.device_path.lower() == self._device_path.lower()]
                if not matched:
                    raise EpsonTransportError(
                        f"지정한 Epson USB 경로를 찾을 수 없습니다: {self._device_path}"
                    )
                target = matched[0]
            else:
                preferred = [d for d in devices if d.product_id in SUPPORTED_EPSON_PIDS]
                if not preferred and not devices:
                    raise EpsonTransportError(
                        "Epson Perfection V700/V750/V800/V850 USB 스캐너를 찾을 수 없습니다. "
                        "전원, USB 케이블 및 Windows Epson 스캐너 드라이버(usbscan.sys)를 확인하세요."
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
            self.set_timeouts(self._read_timeout_s, self._write_timeout_s)
            return target

    def close(self) -> None:
        with self._io_lock:
            if self._handle is not None:
                try:
                    self._k32.CloseHandle(self._handle)
                finally:
                    self._handle = None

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
            self._k32.DeviceIoControl(
                self._handle,
                IOCTL_SET_TIMEOUT,
                ctypes.byref(tmo),
                ctypes.sizeof(tmo),
                None,
                0,
                ctypes.byref(ret),
                None,
            )

    def cancel_io(self) -> None:
        h = self._handle
        if h is None:
            return
        ret = wintypes.DWORD(0)
        self._k32.DeviceIoControl(h, IOCTL_CANCEL_IO, None, 0, None, 0, ctypes.byref(ret), None)

    def reset_pipe(self) -> bool:
        with self._io_lock:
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

    def write(self, data: bytes) -> int:
        with self._io_lock:
            if self._handle is None:
                raise EpsonTransportError("Epson USB 장치가 열려 있지 않습니다.")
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
                raise EpsonTransportError(f"Epson USB 쓰기 실패 (WinError={err})", winerror=err)
            return int(written.value)

    def read(self, size: int, exact: bool = False) -> bytes:
        with self._io_lock:
            if self._handle is None:
                raise EpsonTransportError("Epson USB 장치가 열려 있지 않습니다.")
            if size <= 0:
                return b""
            chunks: list[bytes] = []
            remaining = int(size)
            while remaining > 0:
                req = min(remaining, 65536)
                buf = ctypes.create_string_buffer(req)
                got = wintypes.DWORD(0)
                ok = self._k32.ReadFile(self._handle, buf, req, ctypes.byref(got), None)
                if not ok:
                    err = ctypes.get_last_error()
                    raise EpsonTransportError(f"Epson USB 읽기 실패 (WinError={err})", winerror=err)
                n = int(got.value)
                if n == 0:
                    break
                chunks.append(buf.raw[:n])
                remaining -= n
                if not exact:
                    break
            return b"".join(chunks)


class EpsonLibUsbTransport(EpsonTransport):
    """macOS/Linux libusb bulk transport for Epson Perfection V700/V850."""

    def __init__(self, device_path: Optional[str] = None, read_timeout_s: int = 30, write_timeout_s: int = 15):
        super().__init__()
        self._device_path = device_path
        self._read_timeout_s = int(read_timeout_s)
        self._write_timeout_s = int(write_timeout_s)
        self._dev = None
        self._ep_in = None
        self._ep_out = None
        self._intf_num = 0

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
            devs = usb.core.find(find_all=True, idVendor=EPSON_USB_VID) or []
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
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise EpsonTransportError(
                "pyusb / libusb가 설치되어 있지 않습니다. macOS에서는 'brew install libusb' 및 'pip install pyusb'가 필요합니다."
            ) from exc

        devs = list(usb.core.find(find_all=True, idVendor=EPSON_USB_VID) or [])
        target_dev = None
        for dev in devs:
            pid = int(getattr(dev, "idProduct", 0))
            if pid in SUPPORTED_EPSON_PIDS:
                target_dev = dev
                break
        if target_dev is None and devs:
            target_dev = devs[0]
        if target_dev is None:
            raise EpsonTransportError("Epson Perfection V700/V750/V800/V850 USB 장치를 찾을 수 없습니다.")

        try:
            if sys.platform.startswith("linux") and target_dev.is_kernel_driver_active(0):
                target_dev.detach_kernel_driver(0)
        except Exception:
            pass
        try:
            target_dev.set_configuration()
        except Exception:
            pass
        cfg = target_dev.get_active_configuration()
        intf = cfg[(0, 0)]
        self._intf_num = int(intf.bInterfaceNumber)
        usb.util.claim_interface(target_dev, self._intf_num)
        self._ep_out = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
        )
        self._ep_in = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
        )
        if self._ep_in is None or self._ep_out is None:
            raise EpsonTransportError("Epson USB Bulk IN/OUT 엔드포인트를 찾을 수 없습니다.")
        self._dev = target_dev
        pid = int(target_dev.idProduct)
        code, model_name = SUPPORTED_EPSON_PIDS.get(pid, (f"PID_{pid:04X}", f"Epson USB Scanner (0x{pid:04X})"))
        self.summary = EpsonDeviceSummary(
            device_path=f"libusb:{getattr(target_dev, 'bus', 0)}:{getattr(target_dev, 'address', 0)}",
            bus_type="usb",
            model_name=model_name,
            product_code=code,
            vendor_id=EPSON_USB_VID,
            product_id=pid,
            bcd_device=int(getattr(target_dev, "bcdDevice", 0)),
        )
        return self.summary

    def close(self) -> None:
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

    def set_timeouts(self, read_s: int, write_s: int, event_s: int = 5) -> None:
        self._read_timeout_s = int(read_s)
        self._write_timeout_s = int(write_s)

    def write(self, data: bytes) -> int:
        if self._ep_out is None:
            raise EpsonTransportError("Epson libusb 장치가 열려 있지 않습니다.")
        return int(self._ep_out.write(data, timeout=self._write_timeout_s * 1000))

    def read(self, size: int, exact: bool = False) -> bytes:
        if self._ep_in is None:
            raise EpsonTransportError("Epson libusb 장치가 열려 있지 않습니다.")
        if size <= 0:
            return b""
        if not exact:
            return bytes(self._ep_in.read(size, timeout=self._read_timeout_s * 1000))
        chunks: list[bytes] = []
        remaining = int(size)
        while remaining > 0:
            pkt = bytes(self._ep_in.read(remaining, timeout=self._read_timeout_s * 1000))
            if not pkt:
                break
            chunks.append(pkt)
            remaining -= len(pkt)
        return b"".join(chunks)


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
