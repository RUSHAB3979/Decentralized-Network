"""A plain coloured window that writes down every key and click it gets.

Started as its own program by test_windows.py, the way a game would be.
Arguments: title, colour as RRGGBB, file to write to.
"""

import ctypes
import json
import sys
from ctypes import wintypes


def main(title: str, colour: str, log_path: str) -> None:
    user32, gdi32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32")
    kernel32 = ctypes.WinDLL("kernel32")
    result = ctypes.c_ssize_t
    procedure = ctypes.WINFUNCTYPE(result, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("procedure", procedure), ("class_extra", ctypes.c_int),
            ("window_extra", ctypes.c_int), ("instance", wintypes.HINSTANCE), ("icon", wintypes.HANDLE),
            ("cursor", wintypes.HANDLE), ("brush", wintypes.HANDLE), ("menu", wintypes.LPCWSTR),
            ("name", wintypes.LPCWSTR),
        ]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = result
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    gdi32.CreateSolidBrush.restype = wintypes.HANDLE

    keys = {0x100: True, 0x101: False, 0x104: True, 0x105: False}  # WM_KEYDOWN, KEYUP and their Alt forms
    buttons = {0x201: (0, True), 0x202: (0, False), 0x207: (1, True), 0x208: (1, False), 0x204: (2, True), 0x205: (2, False)}

    with open(log_path, "a", encoding="utf-8", buffering=1) as log:

        @procedure
        def handle(window, message, first, second):
            if message in keys:
                scan = (second >> 16 & 0xFF) | (0x100 if second >> 24 & 1 else 0)
                log.write(json.dumps(["key", scan, keys[message]]) + "\n")
            elif message in buttons:
                index, down = buttons[message]
                log.write(json.dumps(["button", index, down, second & 0xFFFF, second >> 16 & 0xFFFF]) + "\n")
            elif message == 0x0002:  # WM_DESTROY
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(window, message, first, second)

        instance = kernel32.GetModuleHandleW(None)
        red, green, blue = (int(colour[i : i + 2], 16) for i in (0, 2, 4))
        brush = gdi32.CreateSolidBrush(red | green << 8 | blue << 16)
        shape = WindowClass(0, handle, 0, 0, instance, None, None, brush, None, "GPUOrbitTestWindow")
        user32.RegisterClassW(ctypes.byref(shape))
        # An ordinary window with a title bar and borders, already visible.
        window = user32.CreateWindowExW(
            0, shape.name, title, 0x10CF0000, 60, 60, 640, 420, None, None, instance, None
        )
        if not window:
            raise ctypes.WinError(ctypes.get_last_error())
        user32.UpdateWindow(wintypes.HWND(window))
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))


if __name__ == "__main__":
    main(*sys.argv[1:4])
