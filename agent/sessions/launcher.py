"""Starting a session's application, and proving it is gone.

"Proving" is the point. A game left running holds the GPU and shows the next
customer the last customer's screen, and nothing raises. So every process the
application starts lives in one container the operating system enforces:

- Windows: a Job Object with KILL_ON_JOB_CLOSE. Windows itself kills the whole
  tree when the last handle closes, including when this app crashes.
- Elsewhere (development only): a process session, checked through /proc.

This contains processes. It is NOT a sandbox: the application runs as the
provider's own Windows account and can read what that account can read. Until a
separate account or a virtual machine exists, sessions belong only on a
dedicated machine with nothing personal on it. See docs/adr/0007.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from agent.sessions.profiles import Profile
from agent.winproc import CREATE_NO_WINDOW

STOP_WAIT_S = 10.0


class LaunchError(RuntimeError):
    """The application could not be started."""


class _PosixTree:
    def __init__(self, command: list[str], cwd: Path, **pipes: object) -> None:
        self.process = subprocess.Popen(command, cwd=cwd, start_new_session=True, **pipes)

    def pids(self) -> set[int]:
        self.process.poll()  # reaps the leader, which would otherwise look alive
        found = set()
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                fields = (entry / "stat").read_text().rpartition(")")[2].split()
            except OSError:
                continue
            # state, ppid, pgrp, session
            if fields[0] != "Z" and int(fields[3]) == self.process.pid:
                found.add(int(entry.name))
        return found

    def kill(self) -> None:
        for pid in self.pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def close(self) -> None:
        pass


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _CREATE_SUSPENDED = 0x4
    _KILL_ON_JOB_CLOSE = 0x2000
    _EXTENDED_LIMITS, _PROCESS_LIST = 9, 3

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("Basic", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _ProcessList(ctypes.Structure):
        _fields_ = [("Assigned", wintypes.DWORD), ("InList", wintypes.DWORD), ("Ids", ctypes.c_size_t * 512)]

    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _WindowCallback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_WindowCallback, wintypes.LPARAM]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

    class _WindowsTree:
        def __init__(self, command: list[str], cwd: Path, **pipes: object) -> None:
            self._job = _kernel32.CreateJobObjectW(None, None)
            if not self._job:
                raise LaunchError(f"no job object (Windows error {ctypes.get_last_error()})")
            limits = _ExtendedLimits()
            limits.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
            if not _kernel32.SetInformationJobObject(
                self._job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                self._fail(None, "job limits")
            # Started frozen, so it cannot create a child process before it is
            # inside the job. A child born outside it would survive clean-up.
            # agent/winproc.py asks everything to go through it; it has no way
            # to start a process frozen, so the no-console flag is set here.
            process = subprocess.Popen(
                command, cwd=cwd, creationflags=_CREATE_SUSPENDED | CREATE_NO_WINDOW, **pipes
            )
            handle = int(process._handle)  # noqa: SLF001 -- the only access Popen gives
            if not _kernel32.AssignProcessToJobObject(self._job, handle):
                self._fail(process, "job assignment")
            if _ntdll.NtResumeProcess(handle) != 0:
                self._fail(process, "resume")
            self.process = process

        def _fail(self, process: subprocess.Popen | None, step: str) -> None:
            error = ctypes.get_last_error()
            if process:
                process.kill()
            self.close()
            raise LaunchError(f"could not contain the application: {step} (Windows error {error})")

        def pids(self) -> set[int]:
            if self._job is None:
                # Closing the container ended everything in it. Asked about no
                # container, Windows answers with the one this app runs in.
                return set()
            listing = _ProcessList()
            if not _kernel32.QueryInformationJobObject(
                self._job, _PROCESS_LIST, ctypes.byref(listing), ctypes.sizeof(listing), None
            ):
                # Unknown is not the same as empty.
                raise OSError(ctypes.get_last_error(), "cannot list the application's processes")
            return set(listing.Ids[: listing.InList])

        def kill(self) -> None:
            if self._job is not None:
                _kernel32.TerminateJobObject(self._job, 1)

        def close(self) -> None:
            if self._job:
                _kernel32.CloseHandle(self._job)
                self._job = None

    def _windows_of(pids: set[int]) -> list[tuple[int, int]]:
        found: list[tuple[int, int, int]] = []

        def visit(window: int, _extra: int) -> bool:
            owner = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
            if owner.value in pids and _user32.IsWindowVisible(window):
                box = wintypes.RECT()
                _user32.GetClientRect(window, ctypes.byref(box))
                if box.right > 200 and box.bottom > 200:
                    found.append((box.right * box.bottom, window, owner.value))
            return True

        _user32.EnumWindows(_WindowCallback(visit), 0)
        return [(window, pid) for _area, window, pid in sorted(found, reverse=True)]

    _Tree = _WindowsTree
else:
    _Tree = _PosixTree

    def _windows_of(pids: set[int]) -> list[tuple[int, int]]:
        return []


class Contained:
    """A program and everything it starts. Use stop() and believe its answer."""

    def __init__(self, command: list[str], cwd: Path, **pipes: object) -> None:
        quiet = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
        try:
            self._tree = _Tree(command, cwd, **{**quiet, **pipes})
        except OSError as exc:
            raise LaunchError(f"the program did not start: {exc.strerror or type(exc).__name__}") from exc
        self.process = self._tree.process

    def running(self) -> bool:
        return bool(self._tree.pids())

    def pids(self) -> set[int]:
        return self._tree.pids()

    def windows(self) -> list[tuple[int, int]]:
        """Its visible windows as (window, process id), largest first."""
        return _windows_of(self._tree.pids())

    def stop(self) -> bool:
        """Kill the whole tree. True only once nothing of it is left."""
        deadline = time.monotonic() + STOP_WAIT_S
        try:
            while self._tree.pids():
                if time.monotonic() > deadline:
                    return False
                self._tree.kill()
                time.sleep(0.1)
        except OSError:
            return False
        self._tree.close()
        return True


def launch(profile: Profile) -> Contained:
    if profile.executable is None:
        raise LaunchError("this title has no program")
    return Contained([str(profile.executable), *profile.arguments], profile.executable.parent)
