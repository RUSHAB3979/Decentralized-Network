"""What a remote player may press, and pressing it.

Gate is the policy: it accepts only known messages and known keys, refuses the
combinations that leave the game, and remembers what is held down so it can all
be let go. A key stuck down after a disconnect is the classic silent failure
here, and the next customer would inherit it.
"""

from __future__ import annotations

import json
import math
import sys
import time
from collections.abc import Callable
from typing import Protocol

# KeyboardEvent.code -> PC set 1 scan code. 0x100 marks an extended key. Games
# read scan codes, so this also keeps WASD in place on every keyboard layout.
# Windows keys, Print Screen and media keys are absent on purpose.
SCAN_CODES: dict[str, int] = {
    "Escape": 0x01, "Minus": 0x0C, "Equal": 0x0D, "Backspace": 0x0E, "Tab": 0x0F, "BracketLeft": 0x1A,
    "BracketRight": 0x1B, "Enter": 0x1C, "ControlLeft": 0x1D, "Semicolon": 0x27, "Quote": 0x28, "Backquote": 0x29,
    "ShiftLeft": 0x2A, "Backslash": 0x2B, "Comma": 0x33, "Period": 0x34, "Slash": 0x35, "ShiftRight": 0x36,
    "NumpadMultiply": 0x37, "AltLeft": 0x38, "Space": 0x39, "CapsLock": 0x3A, "NumLock": 0x45, "ScrollLock": 0x46,
    "NumpadSubtract": 0x4A, "NumpadAdd": 0x4E, "NumpadDecimal": 0x53, "IntlBackslash": 0x56, "F11": 0x57, "F12": 0x58,
    "NumpadEnter": 0x11C, "ControlRight": 0x11D, "NumpadDivide": 0x135, "AltRight": 0x138, "Home": 0x147,
    "ArrowUp": 0x148, "PageUp": 0x149, "ArrowLeft": 0x14B, "ArrowRight": 0x14D, "End": 0x14F, "ArrowDown": 0x150,
    "PageDown": 0x151, "Insert": 0x152, "Delete": 0x153,
    **{f"Digit{(n + 1) % 10}": 0x02 + n for n in range(10)},
    **{f"Key{c}": 0x10 + n for n, c in enumerate("QWERTYUIOP")},
    **{f"Key{c}": 0x1E + n for n, c in enumerate("ASDFGHJKL")},
    **{f"Key{c}": 0x2C + n for n, c in enumerate("ZXCVBNM")},
    **{f"F{n + 1}": 0x3B + n for n in range(10)},
    **{f"Numpad{c}": code for c, code in zip("7894561230", (0x47, 0x48, 0x49, 0x4B, 0x4C, 0x4D, 0x4F, 0x50, 0x51, 0x52),
                                             strict=True)},
}

_ALT, _CTRL = {"AltLeft", "AltRight"}, {"ControlLeft", "ControlRight"}
MAX_MESSAGE_BYTES = 256
MAX_MESSAGES_PER_S = 1500
# The Guide button (0x0400) is missing on purpose: Windows and Steam open their
# own menus over the game with it.
PAD_BUTTONS = 0xF3FF
PAD_REST = (0, 0, 0, (0, 0, 0, 0))
# The browser repeats a controller that is not at rest several times a second.
# After this long without news it has frozen, with a stick still pushed.
PAD_SILENCE_S = 1.0
# How long the driver may refuse a controller's state before we call it broken.
# Windows needs seconds to set up a controller it has never seen.
PAD_SETUP_S = 15.0
PAD_REFUSED_S = 2.0


class Injector(Protocol):
    def allowed(self) -> bool: ...
    def focus(self) -> None: ...
    def key(self, scan_code: int, down: bool) -> None: ...
    def button(self, index: int, down: bool) -> None: ...
    def move(self, dx: int, dy: int) -> None: ...
    def point(self, x: float, y: float) -> None: ...
    def wheel(self, steps: int) -> None: ...
    def pad(self, buttons: int, left: int, right: int, sticks: tuple[int, int, int, int]) -> bool: ...
    def settle_pad(self) -> None: ...


class PadLink:
    """Brings the virtual controller to the newest state, and keeps trying.

    The driver refuses a state, and forgets it, while Windows has not picked up
    the last one or is still setting the controller up. That is normal. But a
    refused "let go" is sent only once, so without this a stick stays pushed.
    """

    def __init__(self, plug_in: Callable[[], object]) -> None:
        self._plug_in, self._device = plug_in, None
        self._wanted: tuple | None = None
        self._refused_at: float | None = None
        self._ready = False
        self.works = True

    def set(self, *state) -> bool:
        """False once this machine turned out to have no working controller."""
        self._wanted = state
        self.settle()
        return self.works

    def settle(self) -> None:
        """Call often. Delivers what was refused before."""
        if not self.works or self._wanted is None:
            return
        try:
            # Plugged in at the first touch: many games switch their button
            # hints to a controller as soon as one appears.
            if self._device is None:
                self._device = self._plug_in()
        except OSError as exc:
            self._give_up(exc)
            return
        try:
            self._device.send(*self._wanted)
        except OSError as exc:
            now = time.monotonic()
            if self._refused_at is None:
                self._refused_at = now
            if now - self._refused_at > (PAD_REFUSED_S if self._ready else PAD_SETUP_S):
                self._give_up(exc)
            return
        # At rest proves nothing: the driver accepts a state that is no change
        # without passing it on.
        self._ready = self._ready or self._wanted != PAD_REST
        self._wanted = self._refused_at = None

    def _give_up(self, reason: OSError) -> None:
        # The page then says that controllers do not work here.
        print(f"[controls] no virtual controller: {reason}", file=sys.stderr)
        self.works = False
        self.close()

    def close(self) -> None:
        """Unplug it. Left plugged in, it would keep the last stick pushed."""
        if self._device is not None:
            self._device.close()
            self._device = None


class Gate:
    """Turns untrusted messages into allowed input, or drops them."""

    def __init__(self, injector: Injector) -> None:
        self._out = injector
        self._keys: set[str] = set()
        self._buttons: set[int] = set()
        self._window, self._count = 0.0, 0
        self._focused_at = -1.0
        self._pad_at: float | None = None  # when a pad that is not at rest was last heard of

    def handle(self, text: str) -> bool:
        """True if something was pressed, moved or released."""
        now = time.monotonic()
        if now - self._window >= 1.0:
            self._window, self._count = now, 0
        self._count += 1
        if self._count > MAX_MESSAGES_PER_S or len(text) > MAX_MESSAGE_BYTES:
            return False
        try:
            message = json.loads(text)
            kind = message["t"]
            if kind == "up":
                self.release_all()
                return True
            if not self._out.allowed():
                # The game is not in front. Whatever is, is not ours to touch.
                # A click brings the game back, at most once a second, and is
                # not itself passed on: it may land before the switch happens.
                self.release_all()
                if kind == "b" and now - self._focused_at >= 1.0:
                    self._focused_at = now
                    self._out.focus()
                return False
            if kind == "k":
                return self._key(message["c"], message["d"] == 1)
            if kind == "b":
                return self._button(message["b"], message["d"] == 1)
            if kind == "m":
                self._out.move(_bounded(message["x"], 4000), _bounded(message["y"], 4000))
            elif kind == "p":
                x, y = float(message["x"]), float(message["y"])
                if not (0 <= x <= 1 and 0 <= y <= 1):
                    return False
                self._out.point(x, y)
            elif kind == "w":
                self._out.wheel(_bounded(message["y"], 10))
            elif kind == "g":
                return self._pad(message, now)
            else:
                return False
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            return False
        return True

    def _key(self, code: str, down: bool) -> bool:
        if code not in SCAN_CODES:
            return False
        if down and self._leaves_the_game(code):
            return False
        if not down and code not in self._keys:
            return False
        self._keys.add(code) if down else self._keys.discard(code)
        self._out.key(SCAN_CODES[code], down)
        return True

    def _leaves_the_game(self, code: str) -> bool:
        alt, ctrl = self._keys & _ALT, self._keys & _CTRL
        return bool(
            (alt and code in ("Tab", "Escape", "F4", "Space"))
            or (ctrl and code == "Escape")
            or (alt and ctrl and code in ("Delete", "NumpadDecimal"))
        )

    def _button(self, index: int, down: bool) -> bool:
        if isinstance(index, bool) or index not in (0, 1, 2):
            return False
        if not down and index not in self._buttons:
            return False
        self._buttons.add(index) if down else self._buttons.discard(index)
        self._out.button(index, down)
        return True

    def _pad(self, message: dict, now: float) -> bool:
        """A controller's whole state, so a lost or late message corrects itself."""
        buttons, left, right = message["b"], message["l"], message["r"]
        sticks = message["s"]
        for value, top in ((buttons, 0xFFFF), (left, 255), (right, 255)):
            if type(value) is not int or not 0 <= value <= top:
                return False
        if not isinstance(sticks, list) or len(sticks) != 4:
            return False
        if any(type(value) is not int or not -32768 <= value <= 32767 for value in sticks):
            return False
        state = (buttons & PAD_BUTTONS, left, right, tuple(sticks))
        self._pad_at = None if state == PAD_REST else now
        return self._out.pad(*state)

    def check_silence(self) -> None:
        """Call often. Lets a controller go that its player's browser forgot."""
        self._out.settle_pad()
        if self._pad_at is not None and time.monotonic() - self._pad_at > PAD_SILENCE_S:
            self._rest_pad()

    def _rest_pad(self) -> None:
        self._pad_at = None
        self._out.pad(*PAD_REST)

    def release_all(self) -> None:
        """Let go of everything. Ignores allowed(): letting go is always safe."""
        for code in list(self._keys):
            self._out.key(SCAN_CODES[code], False)
        for index in list(self._buttons):
            self._out.button(index, False)
        self._keys.clear()
        self._buttons.clear()
        if self._pad_at is not None:
            self._rest_pad()


def _bounded(value: object, limit: int) -> int:
    number = float(value)  # type: ignore[arg-type]
    if not math.isfinite(number):
        raise ValueError("not a number")
    return max(-limit, min(limit, round(number)))


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from agent.sessions import gamepad

    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    class _Mouse(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class _Keyboard(ctypes.Structure):
        _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class _Union(ctypes.Union):
        _fields_ = [("mouse", _Mouse), ("keyboard", _Keyboard)]

    class _Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _Union)]

    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

    def use_real_pixels() -> None:
        """Call first, before anything here asks about the screen.

        Windows otherwise gives this process scaled positions, and on a screen
        set to 150% a click can land beside its target.
        """
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per monitor, version 2

    class WindowsInjector:
        """Presses keys through SendInput, only while the session's window is in front."""

        _BUTTONS = {0: (0x0002, 0x0004), 1: (0x0020, 0x0040), 2: (0x0008, 0x0010)}

        def __init__(self, window: int) -> None:
            self._window = window
            self._pad = PadLink(gamepad.VirtualPad)
            self._pad.works = gamepad.driver_path() is not None

        def allowed(self) -> bool:
            return _user32.GetForegroundWindow() == self._window

        def focus(self) -> None:
            """Bring the session's window to the front.

            Windows only lets the process that received the last input do this,
            so a harmless Alt tap comes first. Without it the call returns
            success-shaped and nothing happens.
            """
            if not self.allowed():
                self._send(_Input(1, _Union(keyboard=_Keyboard(0x12, 0, 0, 0, 0))))
                self._send(_Input(1, _Union(keyboard=_Keyboard(0x12, 0, 0x0002, 0, 0))))
                _user32.SetForegroundWindow(self._window)

        def _send(self, item: _Input) -> None:
            _user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(_Input))

        def key(self, scan_code: int, down: bool) -> None:
            flags = 0x0008 | (0 if down else 0x0002) | (0x0001 if scan_code & 0x100 else 0)
            self._send(_Input(1, _Union(keyboard=_Keyboard(0, scan_code & 0xFF, flags, 0, 0))))

        def _mouse(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
            self._send(_Input(0, _Union(mouse=_Mouse(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))))

        def button(self, index: int, down: bool) -> None:
            self._mouse(self._BUTTONS[index][0 if down else 1])

        def move(self, dx: int, dy: int) -> None:
            self._mouse(0x0001, dx, dy)

        def point(self, x: float, y: float) -> None:
            box, corner = wintypes.RECT(), wintypes.POINT(0, 0)
            _user32.GetClientRect(self._window, ctypes.byref(box))
            _user32.ClientToScreen(self._window, ctypes.byref(corner))
            _user32.SetCursorPos(corner.x + int(x * (box.right - 1)), corner.y + int(y * (box.bottom - 1)))

        def wheel(self, steps: int) -> None:
            self._mouse(0x0800, data=steps * 120)

        def pad(self, buttons: int, left: int, right: int, sticks: tuple[int, int, int, int]) -> bool:
            return self._pad.set(buttons, left, right, sticks)

        def settle_pad(self) -> None:
            self._pad.settle()

        @property
        def has_pads(self) -> bool:
            return self._pad.works
