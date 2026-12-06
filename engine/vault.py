"""Machine-bound protection for secrets at rest.

Windows: DPAPI (CryptProtectData) ties the blob to the current user profile, so a
copied database or a version archive cannot reveal the TOTP secret without that
profile. Other platforms fall back to an explicitly marked plaintext envelope so
the code keeps working and the weakness stays visible in the stored value.
"""
from __future__ import annotations

import base64
import ctypes
import sys

DPAPI_PREFIX = "dpapi:v1:"
PLAIN_PREFIX = "plain:v1:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _to_blob(data: bytes) -> _Blob:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))


def _from_blob(blob: _Blob) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    source = _to_blob(data)
    target = _Blob()
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 0,
                                      ctypes.byref(target))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0,
                                       ctypes.byref(target))
    if not ok:
        raise OSError("DPAPI 调用失败")
    try:
        return _from_blob(target)
    finally:
        kernel32.LocalFree(target.pbData)


def supported() -> bool:
    return sys.platform == "win32"


def protect(secret: str) -> str:
    raw = secret.encode("utf-8")
    if supported():
        return DPAPI_PREFIX + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(stored: str) -> str:
    if not isinstance(stored, str):
        raise ValueError("密文格式不正确")
    if stored.startswith(DPAPI_PREFIX):
        if not supported():
            raise ValueError("该密钥由 Windows DPAPI 保护，只能在原用户配置下读取")
        blob = base64.b64decode(stored[len(DPAPI_PREFIX):])
        return _dpapi(blob, False).decode("utf-8")
    if stored.startswith(PLAIN_PREFIX):
        return base64.b64decode(stored[len(PLAIN_PREFIX):]).decode("utf-8")
    # 兼容第一版明文存的 base32 密钥，读出来立刻重新加密。
    return stored
