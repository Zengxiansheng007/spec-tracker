"""One explicit, local import. Never use a whole-note token search."""
from __future__ import annotations

import ctypes
import os
import re
import tempfile
from pathlib import Path
from typing import BinaryIO

from records import Invalid

_NAME = b"SPEC_TRACKER_GITHUB_TOKEN"
_VALUE = re.compile(rb"(?:github_pat_[A-Za-z0-9_]{20,240}|ghp_[A-Za-z0-9]{20,200})")
_BAD_SOURCE = "未找到唯一有效的 SPEC_TRACKER_GITHUB_TOKEN 条目，请检查指定笔记。"


def read_entry(source: BinaryIO) -> bytes:
    section = False
    selected = None
    pending = False
    count = 0
    for line in source:
        raw = line.removeprefix(b"\xef\xbb\xbf").strip()
        if raw.startswith(b"#"):
            section = bool(re.fullmatch(rb"#{1,6}\s+GitHub\s+token", raw, re.I))
            pending = False
            continue
        if not section:
            continue
        if raw.startswith(_NAME) and not re.match(rb"[A-Za-z0-9_]", raw[len(_NAME):]):
            count += 1
            rest = raw[len(_NAME):].lstrip()
            if not rest.startswith((b":", b"\xef\xbc\x9a")):
                raise Invalid(_BAD_SOURCE)
            raw = rest[1 if rest[:1] == b":" else 3:].strip()
            pending = not raw
            if pending:
                continue
        elif not pending:
            continue
        pending = False
        if not _VALUE.fullmatch(raw):
            raise Invalid(_BAD_SOURCE)
        selected = raw
    if count != 1 or selected is None:
        raise Invalid(_BAD_SOURCE)
    return selected


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(value: bytes, *, encrypt: bool) -> bytes:
    """CurrentUser protection only, no UI and no machine-wide decryption."""
    if os.name != "nt" or not 0 < len(value) <= 16384:
        raise Invalid("无法使用本机加密凭据，请在原 Windows 用户下重新导入。")
    crypt = ctypes.WinDLL("crypt32.dll")
    free = ctypes.WinDLL("kernel32.dll").LocalFree
    free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
    fn = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    pointer = ctypes.POINTER(_Blob)
    fn.argtypes = [pointer, ctypes.c_void_p, pointer, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_uint32, pointer]
    fn.restype = ctypes.c_int
    raw = ctypes.create_string_buffer(value, len(value))
    context = ctypes.create_string_buffer(b"SpecTracker:github:1")
    src = _Blob(len(value), ctypes.addressof(raw))
    entropy = _Blob(len(context), ctypes.addressof(context))
    output = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN = 1. Both optional description pointers are NULL.
        if not fn(ctypes.byref(src), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(output)):
            raise Invalid("本机加密凭据不可用，请用原 Windows 用户重新导入。")
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(src.data, 0, src.size)
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            free(output.data)


def load(db: Path) -> bytes | None:
    path = db.with_suffix(".github.dpapi")
    try:
        with path.open("rb") as src:
            data = src.read(16385)
    except FileNotFoundError:
        return None
    except OSError:
        raise Invalid("无法读取加密凭据，请检查本机权限。") from None
    try:
        value = _dpapi(data, encrypt=False)
    except OSError:
        raise Invalid("无法解密本机加密凭据。") from None
    if not _VALUE.fullmatch(value):
        raise Invalid("加密凭据内容异常，请重新导入。")
    return value


def save(db: Path, value: bytes) -> None:
    if not _VALUE.fullmatch(value):
        raise Invalid(_BAD_SOURCE)
    path = db.with_suffix(".github.dpapi")
    sealed = _dpapi(value, encrypt=True)
    if _dpapi(sealed, encrypt=False) != value:
        raise Invalid("本机加密凭据校验未通过。")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".protected-", delete=False) as out:
            tmp = Path(out.name)
            out.write(sealed)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
