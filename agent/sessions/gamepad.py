"""A virtual Xbox 360 controller on Windows, through the ViGEmBus driver.

Windows has no way to press a controller's buttons without a driver. The owner
installs ViGEmBus or does not: this program never installs it, and without it
only the keyboard and mouse work. Its author retired it in 2023. It still works
and is signed, but nobody fixes problems in it any more, which is why it stays
the owner's choice.

The driver unplugs the controller when this process ends, however it ends.

The messages below follow the driver's public header, ViGEm/km/BusShared.h
(MIT licence, Nefarius Software Solutions e.U. and Contributors).
"""

from __future__ import annotations

import ctypes
import sys

_VERSION = 1
_XBOX_360 = 0
_MAX_PADS = 16
_TIMEOUT_MS = 2000
# What the driver says when Windows did not start the controller within a second,
# and what versions before 1.17 say because they cannot wait. In both cases it is
# plugged in and may still start. It must not be asked a second time: a request
# that arrives while the first one is being cleaned up can crash Windows.
_NOT_READY_YET = (483, 87)


def _code(number: int) -> int:
    """CTL_CODE(FILE_DEVICE_BUS_EXTENDER, number, METHOD_BUFFERED, FILE_WRITE_DATA)."""
    return (0x2A << 16) | (0x2 << 14) | (number << 2)


PLUG_IN, CHECK_VERSION, WAIT_READY, SUBMIT = _code(0x801), _code(0x803), _code(0x804), _code(0xA02)


class Request(ctypes.Structure):
    """CHECK_VERSION (value is the version) and WAIT_READY (value is the serial)."""

    _fields_ = [("size", ctypes.c_uint32), ("value", ctypes.c_uint32)]


class PlugIn(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("serial", ctypes.c_uint32), ("kind", ctypes.c_uint32),
                ("vendor", ctypes.c_uint16), ("product", ctypes.c_uint16)]


class Report(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("serial", ctypes.c_uint32), ("buttons", ctypes.c_uint16),
                ("left", ctypes.c_uint8), ("right", ctypes.c_uint8), ("sticks", ctypes.c_int16 * 4)]


if sys.platform == "win32":
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _setup = ctypes.WinDLL("setupapi", use_last_error=True)

    class _Guid(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    class _Interface(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("guid", _Guid), ("flags", wintypes.DWORD), ("reserved", ctypes.c_size_t)]

    class _Overlapped(ctypes.Structure):
        _fields_ = [("internal", ctypes.c_size_t), ("high", ctypes.c_size_t), ("offset", ctypes.c_uint64),
                    ("event", wintypes.HANDLE)]

    _BUS = _Guid(0x96E42B22, 0xF5E9, 0x42F8, (ctypes.c_ubyte * 8)(0xB0, 0x43, 0xED, 0x0F, 0x93, 0x2F, 0x01, 0x4F))
    _INVALID = ctypes.c_void_p(-1).value
    _PRESENT_INTERFACES = 0x02 | 0x10

    _setup.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    _setup.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_Guid), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    _setup.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_Guid), wintypes.DWORD, ctypes.POINTER(_Interface)]
    _setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_Interface), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    _setup.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_Overlapped)]
    _kernel32.GetOverlappedResultEx.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_Overlapped), ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.BOOL]
    _kernel32.GetOverlappedResult.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_Overlapped), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    _kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Overlapped)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ERROR_IO_PENDING = 997

    def driver_path() -> str | None:
        """The driver's address, or None when it is not installed."""
        devices = _setup.SetupDiGetClassDevsW(ctypes.byref(_BUS), None, None, _PRESENT_INTERFACES)
        if devices in (None, _INVALID):
            return None
        try:
            found = _Interface(size=ctypes.sizeof(_Interface))
            if not _setup.SetupDiEnumDeviceInterfaces(devices, None, ctypes.byref(_BUS), 0, ctypes.byref(found)):
                return None
            needed = wintypes.DWORD()
            _setup.SetupDiGetDeviceInterfaceDetailW(devices, ctypes.byref(found), None, 0, ctypes.byref(needed), None)
            detail = ctypes.create_string_buffer(max(needed.value, 8))
            # The size of the fixed part only: a DWORD and one character, padded.
            ctypes.cast(detail, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if not _setup.SetupDiGetDeviceInterfaceDetailW(devices, ctypes.byref(found), detail, len(detail), None, None):
                return None
            return ctypes.wstring_at(ctypes.addressof(detail) + 4)
        finally:
            _setup.SetupDiDestroyDeviceInfoList(devices)

    class VirtualPad:
        """One controller. Raises OSError when the driver refuses or is missing."""

        def __init__(self) -> None:
            self._handle, self._event = None, None
            path = driver_path()
            if path is None:
                raise OSError("the ViGEmBus driver is not installed")
            handle = _kernel32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000 | 0x80, None)
            if handle in (None, _INVALID):
                raise ctypes.WinError(ctypes.get_last_error())
            self._handle = handle
            self._event = _kernel32.CreateEventW(None, True, False, None)
            try:
                self._call(CHECK_VERSION, Request(ctypes.sizeof(Request), _VERSION))
                self._serial = self._plug_in()
                try:
                    self._call(WAIT_READY, Request(ctypes.sizeof(Request), self._serial))
                except OSError as exc:
                    if exc.winerror not in _NOT_READY_YET:
                        raise
            except OSError:
                self.close()
                raise

        def _plug_in(self) -> int:
            problem = OSError("no free controller slot")
            for serial in range(1, _MAX_PADS + 1):
                try:
                    self._call(PLUG_IN, PlugIn(ctypes.sizeof(PlugIn), serial, _XBOX_360, 0x045E, 0x028E))
                    return serial
                except OSError as exc:  # another program has this number
                    problem = exc
            raise problem

        def _call(self, code: int, body: ctypes.Structure) -> None:
            waiting, moved = _Overlapped(event=self._event), wintypes.DWORD()
            if _kernel32.DeviceIoControl(
                self._handle, code, ctypes.byref(body), ctypes.sizeof(body), None, 0, ctypes.byref(moved), ctypes.byref(waiting)
            ):
                return
            error = ctypes.get_last_error()
            if error == _ERROR_IO_PENDING:
                if _kernel32.GetOverlappedResultEx(self._handle, ctypes.byref(waiting), ctypes.byref(moved), _TIMEOUT_MS, False):
                    return
                error = ctypes.get_last_error()
                # Wait for the cancelled call to end: the driver may still write
                # to `waiting`, which is about to go away.
                _kernel32.CancelIoEx(self._handle, ctypes.byref(waiting))
                _kernel32.GetOverlappedResult(self._handle, ctypes.byref(waiting), ctypes.byref(moved), True)
            raise ctypes.WinError(error)

        def send(self, buttons: int, left: int, right: int, sticks: tuple[int, int, int, int]) -> None:
            """Raises OSError when it was refused, which is often only "not now"."""
            self._call(SUBMIT, Report(ctypes.sizeof(Report), self._serial, buttons, left, right, (ctypes.c_int16 * 4)(*sticks)))

        def close(self) -> None:
            """Unplug it. The driver does that when the last handle closes."""
            for handle in (self._handle, self._event):
                if handle:
                    _kernel32.CloseHandle(handle)
            self._handle = self._event = None
