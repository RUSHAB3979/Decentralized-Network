"""Machine identity and the orchestrator credential, held by Windows DPAPI.

identity.py says WHO this machine claims to be; that id is public. This module
holds the PROOF. Anyone who can read the proof can act as this node, and a
credential stored badly works exactly as well as one stored properly, so nothing
goes red when it is wrong. The rules below are therefore invariants with tests.

1. The secret touches the disk only as DPAPI ciphertext, scoped to the current
   Windows account. Copying the file to another machine or account yields
   nothing. There is NO plaintext fallback, including off Windows: a silent
   fallback is the one bug here nobody would ever notice.
2. "Not enrolled" and "cannot read the credential" are different answers. load()
   returns None only when there is no credential. A file that exists and cannot
   be decrypted raises, so the caller shows an error instead of quietly asking a
   provider to enrol again or, worse, sending an unauthenticated request.
3. store() replaces the file atomically. A crash mid-rotation leaves the old
   credential or the new one, never half of one.
4. The in-memory copy is replaced or dropped before store() or clear() returns,
   so a rotated or revoked credential cannot outlive the call that retired it.
5. The secret never appears in an exception. Errors carry an error code only.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

from agent import identity

_FILENAME = "node_credential.bin"

# Written by builds that predate this module. It is the same secret in plain
# text, so leaving one behind would undo everything above.
_LEGACY_PLAINTEXT = "node_token"

# Identifies the format, so a later change is recognised rather than decrypted
# as garbage. Also mixed into DPAPI as entropy: another program running as the
# same user cannot unwrap this blob by accident. It is not a secret, and it does
# not defend against malware running as the provider.
_MAGIC = b"GPUORBIT-CRED-1\n"

_lock = threading.RLock()
_cached: str | None = None


def _path() -> Path:
    return identity.state_dir() / _FILENAME


def load() -> str | None:
    """This machine's credential, or None if it is not enrolled.

    Raises OSError or RuntimeError when a credential exists and cannot be read.
    Callers must stop and report that. They must never send a request without it.
    """
    global _cached
    with _lock:
        if _cached is not None:
            return _cached
        try:
            blob = _path().read_bytes()
        except FileNotFoundError:
            return None
        if not blob.startswith(_MAGIC):
            raise OSError("the stored node credential is damaged")
        secret = _unprotect(blob[len(_MAGIC) :])
        try:
            _cached = secret.decode("ascii")
        except UnicodeDecodeError:
            # `from None`: the original exception carries the bytes.
            raise OSError("the stored node credential is damaged") from None
        return _cached


def store(credential: str) -> None:
    """Encrypt and save the credential. Also the rotation path."""
    global _cached
    if not credential or not credential.isascii():
        raise ValueError("refusing to store an empty or malformed credential")
    with _lock:
        blob = _MAGIC + _protect(credential.encode("ascii"))
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # Same directory, so os.replace is a rename and not a copy.
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".cred-")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(blob)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        _cached = credential
        _remove_legacy_plaintext()


def clear() -> None:
    """Forget the credential. Safe to call when there is none."""
    global _cached
    with _lock:
        # Memory first. If the delete then fails, this process has still stopped
        # using a credential the server rejected, and the error is reported.
        _cached = None
        _path().unlink(missing_ok=True)
        _remove_legacy_plaintext()


def _remove_legacy_plaintext() -> None:
    (identity.state_dir() / _LEGACY_PLAINTEXT).unlink(missing_ok=True)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    # Never show a prompt: this runs on a background thread with nobody watching.
    _UI_FORBIDDEN = 0x1

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Declared in full. ctypes otherwise assumes 32-bit ints and truncates
    # pointers on 64-bit Windows, which works until the address is high enough.
    for _name in ("CryptProtectData", "CryptUnprotectData"):
        _function = getattr(_crypt32, _name)
        _function.restype = wintypes.BOOL
        _function.argtypes = [
            ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
        ]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _dpapi(name: str, data: bytes) -> bytes:
        def blob(raw: bytes) -> _Blob:
            buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
            return _Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))

        source, entropy, result = blob(data), blob(_MAGIC), _Blob()
        ok = getattr(_crypt32, name)(
            ctypes.byref(source), None, ctypes.byref(entropy), None, None,
            _UI_FORBIDDEN, ctypes.byref(result),
        )
        error = ctypes.get_last_error()
        try:
            ctypes.memset(source.data, 0, source.size)
            if not ok:
                raise OSError(error, f"{name} failed with Windows error {error}")
            return ctypes.string_at(result.data, result.size)
        finally:
            if result.data:
                ctypes.memset(result.data, 0, result.size)
                _kernel32.LocalFree(result.data)

    def _protect(secret: bytes) -> bytes:
        return _dpapi("CryptProtectData", secret)

    def _unprotect(ciphertext: bytes) -> bytes:
        return _dpapi("CryptUnprotectData", ciphertext)

else:

    def _protect(secret: bytes) -> bytes:
        raise RuntimeError("storing a node credential needs Windows DPAPI")

    def _unprotect(ciphertext: bytes) -> bytes:
        raise RuntimeError("reading a node credential needs Windows DPAPI")
