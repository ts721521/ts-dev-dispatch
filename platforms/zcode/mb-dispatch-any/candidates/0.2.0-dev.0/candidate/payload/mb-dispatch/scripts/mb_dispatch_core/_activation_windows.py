"""Windows filesystem adapter for ZCode activation pointer transactions."""

from __future__ import annotations

import ctypes
import math
import os
import stat
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Self

ERROR = "activation adapter failed"
REPARSE_POINT = 0x400
RETRYABLE_WINERRORS = frozenset({5, 32, 33})


class AdapterError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(ERROR)


class _FileInformation(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("creation_time", wintypes.FILETIME),
        ("access_time", wintypes.FILETIME),
        ("write_time", wintypes.FILETIME),
        ("volume_serial", wintypes.DWORD),
        ("file_size_high", wintypes.DWORD),
        ("file_size_low", wintypes.DWORD),
        ("number_of_links", wintypes.DWORD),
        ("file_index_high", wintypes.DWORD),
        ("file_index_low", wintypes.DWORD),
    ]


def _kernel() -> ctypes.WinDLL:
    if os.name != "nt":
        raise AdapterError()
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _create_file(
    path: Path, *, access: int, share: int, disposition: int, flags: int
) -> int:
    kernel = _kernel()
    function = kernel.CreateFileW
    function.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    function.restype = wintypes.HANDLE
    handle = function(str(path), access, share, None, disposition, flags, None)
    if handle == wintypes.HANDLE(-1).value:
        raise AdapterError()
    return handle


def _close(handle: int) -> None:
    if handle != wintypes.HANDLE(-1).value:
        _kernel().CloseHandle(handle)


def directory_identity(path: Path) -> tuple[int, int]:
    handle = _create_file(
        path,
        access=0x80,
        share=0x1 | 0x2 | 0x4,
        disposition=3,
        flags=0x02000000 | 0x00200000,
    )
    try:
        information = _FileInformation()
        function = _kernel().GetFileInformationByHandle
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInformation)]
        function.restype = wintypes.BOOL
        if not function(handle, ctypes.byref(information)):
            raise AdapterError()
        if information.attributes & REPARSE_POINT:
            raise AdapterError()
        index = (information.file_index_high << 32) | information.file_index_low
        return information.volume_serial, index
    finally:
        _close(handle)


def _handle_identity(handle: int) -> tuple[int, int]:
    information = _FileInformation()
    function = _kernel().GetFileInformationByHandle
    function.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInformation)]
    function.restype = wintypes.BOOL
    if not function(handle, ctypes.byref(information)):
        raise AdapterError()
    if information.attributes & REPARSE_POINT:
        raise AdapterError()
    index = (information.file_index_high << 32) | information.file_index_low
    return information.volume_serial, index


class HeldDirectory:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle = _create_file(
            path,
            access=0x80,
            share=0x1 | 0x2,
            disposition=3,
            flags=0x02000000 | 0x00200000,
        )
        try:
            self.identity = _handle_identity(self.handle)
        except Exception:
            _close(self.handle)
            raise

    def validate(self) -> None:
        if (
            _handle_identity(self.handle) != self.identity
            or directory_identity(self.path) != self.identity
        ):
            raise AdapterError()

    def read_relative(self, parts: tuple[str, ...], maximum: int) -> bytes:
        self.validate()
        target = self.path.joinpath(*parts)
        current = self.path
        try:
            for component in parts[:-1]:
                current /= component
                info = current.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
                ):
                    raise AdapterError()
            before = target.lstat()
            if not stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode):
                raise AdapterError()
            descriptor = os.open(target, os.O_RDONLY | os.O_BINARY)
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                    raise AdapterError()
                raw = stream.read(maximum + 1)
            self.validate()
            if len(raw) > maximum:
                raise AdapterError()
            return raw
        except (OSError, AdapterError) as exc:
            raise AdapterError() from exc

    def close(self) -> None:
        _close(self.handle)
        self.handle = wintypes.HANDLE(-1).value


def hold_directory(path: Path) -> HeldDirectory:
    return HeldDirectory(path)


def read_bound_file(path: Path, maximum: int) -> tuple[bytes, tuple[int, int]]:
    import msvcrt

    handle = _create_file(
        path,
        access=0x80000000 | 0x80,
        share=0x1,
        disposition=3,
        flags=0x80 | 0x00200000,
    )
    try:
        identity = _handle_identity(handle)
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = wintypes.HANDLE(-1).value
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise AdapterError()
            raw = stream.read(maximum + 1)
        if len(raw) > maximum:
            raise AdapterError()
        return raw, identity
    except (OSError, ValueError, AdapterError) as exc:
        raise AdapterError() from exc
    finally:
        _close(handle)


def delete_bound_file(path: Path, expected_identity: tuple[int, int]) -> None:
    handle = _create_file(
        path,
        access=0x00010000 | 0x80,
        share=0x1 | 0x2 | 0x4,
        disposition=3,
        flags=0x80 | 0x00200000,
    )
    try:
        if _handle_identity(handle) != expected_identity:
            raise AdapterError()

        class Disposition(ctypes.Structure):
            _fields_ = [("delete_file", wintypes.BOOL)]

        function = _kernel().SetFileInformationByHandle
        function.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        function.restype = wintypes.BOOL
        disposition = Disposition(True)
        if not function(
            handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)
        ):
            raise AdapterError()
    finally:
        _close(handle)


class SiteLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = wintypes.HANDLE(-1).value
        self._parent_identity: tuple[int, int] | None = None

    def __enter__(self) -> Self:
        self._parent_identity = directory_identity(self.path.parent)
        self._handle = _create_file(
            self.path,
            access=0x80000000 | 0x40000000,
            share=0,
            disposition=4,
            flags=0x80 | 0x00200000,
        )
        try:
            info = self.path.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
                or directory_identity(self.path.parent) != self._parent_identity
            ):
                raise AdapterError()
        except Exception:
            _close(self._handle)
            self._handle = wintypes.HANDLE(-1).value
            raise
        return self

    def validate(self) -> None:
        if (
            self._handle == wintypes.HANDLE(-1).value
            or self._parent_identity is None
            or directory_identity(self.path.parent) != self._parent_identity
        ):
            raise AdapterError()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        del exc_type, exc, traceback
        _close(self._handle)
        self._handle = wintypes.HANDLE(-1).value


def replace_with_retry(
    source: Path,
    destination: Path,
    *,
    attempts: int,
    delay: float,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    if (
        type(attempts) is not int
        or attempts < 1
        or type(delay) not in {int, float}
        or not math.isfinite(delay)
        or delay < 0
    ):
        raise AdapterError()
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            if exc.winerror not in RETRYABLE_WINERRORS or attempt + 1 == attempts:
                raise AdapterError() from None
            sleep(float(delay))
    raise AdapterError()


def fsync_directory(path: Path) -> None:
    # ReplaceFile/MoveFileEx durability across power loss is not claimed. The
    # portable layer still fsyncs file contents before replacement.
    directory_identity(path)
