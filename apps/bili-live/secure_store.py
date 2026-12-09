# -*- coding: utf-8 -*-
"""Small Windows DPAPI-backed JSON secret store."""
import base64
import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path


CRYPTPROTECT_UI_FORBIDDEN = 0x1


class DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


# Private function objects: this helper is also loaded by shared.bili_auth.
# ctypes.windll caches argtypes globally; two module identities have distinct
# DataBlob classes and must not overwrite each other's pointer signatures.
_crypt32 = ctypes.WinDLL("crypt32")
_kernel32 = ctypes.WinDLL("kernel32")
_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.POINTER(DataBlob),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(DataBlob), ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
    wintypes.DWORD, ctypes.POINTER(DataBlob),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p


def _input_blob(data: bytes):
    buffer = (ctypes.c_byte * len(data)).from_buffer_copy(data)
    return DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def protect(data: bytes) -> bytes:
    source, keepalive = _input_blob(data)
    output = DataBlob()
    if not _crypt32.CryptProtectData(
        ctypes.byref(source), "BiliLiveMonitor secrets", None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        _kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))


def unprotect(data: bytes) -> bytes:
    source, keepalive = _input_blob(data)
    output = DataBlob()
    description = wintypes.LPWSTR()
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(source), ctypes.byref(description), None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        if description:
            _kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))
        _kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))


def save_secure_config(path, data: dict) -> None:
    path = Path(path)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    wrapper = {
        "version": 1,
        "ciphertext": base64.b64encode(protect(payload)).decode("ascii"),
    }
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(wrapper, f, ensure_ascii=True, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_secure_config(path) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    wrapper = json.loads(path.read_text(encoding="utf-8"))
    if wrapper.get("version") != 1 or not wrapper.get("ciphertext"):
        raise ValueError("unsupported secure config format")
    plain = unprotect(base64.b64decode(wrapper["ciphertext"]))
    data = json.loads(plain.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("secure config root must be an object")
    return data
