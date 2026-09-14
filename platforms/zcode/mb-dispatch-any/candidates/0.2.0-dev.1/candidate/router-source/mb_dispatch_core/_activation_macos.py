"""macOS filesystem adapter for ZCode activation pointer transactions."""

from __future__ import annotations

import errno
import math
import os
import stat
import time
from collections.abc import Callable
from pathlib import Path
from typing import Self

ERROR = "activation adapter failed"
RETRYABLE_ERRNOS = frozenset({errno.EACCES, errno.EBUSY, errno.ETXTBSY})


class AdapterError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(ERROR)


def directory_identity(path: Path) -> tuple[int, int]:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise AdapterError()
            return info.st_dev, info.st_ino
        finally:
            os.close(descriptor)
    except (OSError, AdapterError) as exc:
        raise AdapterError() from exc


class HeldDirectory:
    def __init__(self, path: Path) -> None:
        flags = (
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            self.descriptor = os.open(path, flags)
            info = os.fstat(self.descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise AdapterError()
            self.identity = (info.st_dev, info.st_ino)
        except Exception:
            if getattr(self, "descriptor", -1) >= 0:
                os.close(self.descriptor)
            raise

    def validate(self) -> None:
        info = os.fstat(self.descriptor)
        if (info.st_dev, info.st_ino) != self.identity:
            raise AdapterError()

    def read_relative(self, parts: tuple[str, ...], maximum: int) -> bytes:
        directory_flags = (
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        descriptor = os.dup(self.descriptor)
        try:
            for component in parts[:-1]:
                child = os.open(component, directory_flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            file_descriptor = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=descriptor,
            )
            with os.fdopen(file_descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise AdapterError()
                raw = stream.read(maximum + 1)
            if len(raw) > maximum:
                raise AdapterError()
            self.validate()
            return raw
        except (OSError, AdapterError) as exc:
            raise AdapterError() from exc
        finally:
            os.close(descriptor)

    def close(self) -> None:
        if self.descriptor >= 0:
            os.close(self.descriptor)
            self.descriptor = -1


def hold_directory(path: Path) -> HeldDirectory:
    return HeldDirectory(path)


def read_bound_file(path: Path, maximum: int) -> tuple[bytes, tuple[int, int]]:
    directory_flags = (
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        parent_fd = os.open(path.parent, directory_flags)
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise AdapterError()
                raw = stream.read(maximum + 1)
            if len(raw) > maximum:
                raise AdapterError()
            return raw, (info.st_dev, info.st_ino)
        finally:
            os.close(parent_fd)
    except (OSError, AdapterError) as exc:
        raise AdapterError() from exc


def delete_bound_file(path: Path, expected_identity: tuple[int, int]) -> None:
    directory_flags = (
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        parent_fd = os.open(path.parent, directory_flags)
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            try:
                info = os.fstat(descriptor)
                if (info.st_dev, info.st_ino) != expected_identity:
                    raise AdapterError()
                os.unlink(path.name, dir_fd=parent_fd)
            finally:
                os.close(descriptor)
        finally:
            os.close(parent_fd)
    except (OSError, AdapterError) as exc:
        raise AdapterError() from exc


class SiteLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._descriptor = -1
        self._parent_identity: tuple[int, int] | None = None

    def __enter__(self) -> Self:
        if os.name != "posix":
            raise AdapterError()
        import fcntl

        self._parent_identity = directory_identity(self.path.parent)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            self._descriptor = os.open(self.path, flags, 0o600)
            info = os.fstat(self._descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise AdapterError()
            fcntl.flock(self._descriptor, fcntl.LOCK_EX)
            if directory_identity(self.path.parent) != self._parent_identity:
                raise AdapterError()
        except Exception:
            if self._descriptor >= 0:
                os.close(self._descriptor)
                self._descriptor = -1
            raise
        return self

    def validate(self) -> None:
        if (
            self._descriptor < 0
            or self._parent_identity is None
            or directory_identity(self.path.parent) != self._parent_identity
        ):
            raise AdapterError()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        del exc_type, exc, traceback
        if self._descriptor >= 0:
            import fcntl

            fcntl.flock(self._descriptor, fcntl.LOCK_UN)
            os.close(self._descriptor)
            self._descriptor = -1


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
    if source.parent != destination.parent:
        raise AdapterError()
    if os.name != "posix":
        for attempt in range(attempts):
            try:
                os.replace(source, destination)
                return
            except OSError as exc:
                if exc.errno not in RETRYABLE_ERRNOS or attempt + 1 == attempts:
                    raise AdapterError() from None
                sleep(float(delay))
        raise AdapterError()
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        parent_fd = os.open(source.parent, flags)
        try:
            for attempt in range(attempts):
                try:
                    os.replace(
                        source.name,
                        destination.name,
                        src_dir_fd=parent_fd,
                        dst_dir_fd=parent_fd,
                    )
                    return
                except OSError as exc:
                    if exc.errno not in RETRYABLE_ERRNOS or attempt + 1 == attempts:
                        raise AdapterError() from None
                    sleep(float(delay))
        finally:
            os.close(parent_fd)
    except (OSError, AdapterError) as exc:
        raise AdapterError() from exc
    raise AdapterError()


def fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise AdapterError() from exc
