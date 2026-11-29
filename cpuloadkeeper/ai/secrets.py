"""API key storage. PROTECTED: the AI agent cannot modify this file.

Windows: encrypted with DPAPI (machine scope, so the service account can read it).
Linux:   file readable by root only (0600).
The key is never returned by the API - only whether one is set and its last 4 characters.
"""
import base64
import ctypes
import os
from pathlib import Path

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _dpapi(data: bytes, protect: bool) -> bytes:
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out = _Blob()
        flags = 0x1 | 0x4  # UI_FORBIDDEN | LOCAL_MACHINE
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        if protect:
            ok = fn(ctypes.byref(inp), "CpuLoadKeeper", None, None, None, flags, ctypes.byref(out))
        else:
            ok = fn(ctypes.byref(inp), None, None, None, None, flags, ctypes.byref(out))
        if not ok:
            raise OSError("DPAPI failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(out.pbData)


def save_key(path: Path, key: str):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not key:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    raw = key.strip().encode("utf-8")
    blob = _dpapi(raw, True) if IS_WINDOWS else base64.b64encode(raw)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    os.replace(tmp, path)
    if not IS_WINDOWS:
        os.chmod(path, 0o600)
    else:
        from ..osinfo import restrict_to_user
        restrict_to_user(path, secret=True)


def load_key(path: Path):
    try:
        blob = Path(path).read_bytes()
    except OSError:
        return None
    try:
        raw = _dpapi(blob, False) if IS_WINDOWS else base64.b64decode(blob)
        return raw.decode("utf-8")
    except Exception:
        return None


def mask(key):
    if not key:
        return None
    return "•••• " + key[-4:] if len(key) >= 12 else "••••"
