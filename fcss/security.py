"""Token protection using Windows DPAPI with transparent legacy plaintext migration."""

import base64
import ctypes
import sys
from typing import Optional

DPAPI_PREFIX = "dpapi:"
_ENTROPY = b"FortniteCloudSettingsSync-v6"


def is_dpapi_available() -> bool:
    """Return True if Windows DPAPI (crypt32) is available."""
    return sys.platform == "win32"


if sys.platform == "win32":
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _make_blob(data: bytes) -> tuple:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        return blob, buf  # keep buf alive until native call returns

    def _dpapi_protect(raw: bytes) -> bytes:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob, _in_buf = _make_blob(raw)
        ent_blob, _ent_buf = _make_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "FCSS Token",
            ctypes.byref(ent_blob),
            None,
            None,
            0x1,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"CryptProtectData failed (error {ctypes.get_last_error()})")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                kernel32.LocalFree(out_blob.pbData)

    def _dpapi_unprotect(cipher: bytes) -> bytes:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        in_blob, _in_buf = _make_blob(cipher)
        ent_blob, _ent_buf = _make_blob(_ENTROPY)
        out_blob = _DATA_BLOB()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            ctypes.byref(ent_blob),
            None,
            None,
            0x1,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError(f"CryptUnprotectData failed (error {ctypes.get_last_error()})")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                kernel32.LocalFree(out_blob.pbData)


def encrypt_secret(value: Optional[str]) -> Optional[str]:
    """Encrypt a secret string using Windows DPAPI when available.

    Returns a 'dpapi:<base64>' string on Windows. If already encrypted or empty, returns as-is.
    On non-Windows platforms (where DPAPI is unavailable), returns the plaintext value
    (file permissions are restricted to 0600 on save).
    """
    if not value or not isinstance(value, str):
        return value
    if value.startswith(DPAPI_PREFIX):
        return value
    if not is_dpapi_available():
        return value
    try:
        protected = _dpapi_protect(value.encode("utf-8"))
        encoded = base64.b64encode(protected).decode("ascii")
        return f"{DPAPI_PREFIX}{encoded}"
    except Exception:
        return value


def decrypt_secret(value: Optional[str]) -> Optional[str]:
    """Decrypt a 'dpapi:<base64>' secret string. Legacy plaintext values pass through unchanged."""
    if not value or not isinstance(value, str):
        return value
    if not value.startswith(DPAPI_PREFIX):
        return value
    if not is_dpapi_available():
        return None
    try:
        cipher = base64.b64decode(value[len(DPAPI_PREFIX):].encode("ascii"))
        return _dpapi_unprotect(cipher).decode("utf-8")
    except Exception:
        return None
