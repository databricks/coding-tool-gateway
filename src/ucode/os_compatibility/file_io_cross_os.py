"""Readers that do not prevent atomic file replacement on Windows."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TextIO


def _open_shared_read(path: str, flags: int) -> int:
    if sys.platform != "win32":
        return os.open(path, flags)

    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    generic_read = 0x80000000
    share_read_write_delete = 0x00000007
    open_existing = 3
    file_attribute_normal = 0x80
    # Python's ordinary open() omits FILE_SHARE_DELETE, blocking os.replace while reading.
    handle = create_file(
        path,
        generic_read,
        share_read_write_delete,
        None,
        open_existing,
        file_attribute_normal,
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError()
    try:
        return msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
    except OSError:
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle(handle)
        raise


def open_text_read_shared(path: Path) -> TextIO:
    """Read a UTF-8 snapshot while allowing writers to replace the path."""
    return open(path, encoding="utf-8", opener=_open_shared_read)
