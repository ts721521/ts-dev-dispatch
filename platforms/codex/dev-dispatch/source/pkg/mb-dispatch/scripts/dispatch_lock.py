"""Process locks with stable identities independent of each seat's TEMP."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import time

REPARSE_POINT = 0x400


def _is_link_or_reparse_stat(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def reject_reparse_chain(path: Path, *, stop_at: Path | None = None) -> None:
    """Reject symlinks or Windows reparse points on `path` and existing ancestors up to `stop_at`."""
    stop_keys: set[str] = set()
    if stop_at is not None:
        stop_keys.add(os.path.normcase(str(stop_at)))
        try:
            stop_keys.add(os.path.normcase(str(stop_at.resolve())))
        except OSError:
            pass
    cur = path
    chain: list[Path] = []
    while True:
        cur_keys = {os.path.normcase(str(cur))}
        try:
            cur_keys.add(os.path.normcase(str(cur.resolve())))
        except OSError:
            pass
        if stop_keys and (cur_keys & stop_keys):
            chain.append(cur)  # still inspect the trusted boundary itself
            break
        chain.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    for node in reversed(chain):
        try:
            st = node.lstat()
        except FileNotFoundError:
            continue
        if _is_link_or_reparse_stat(st):
            raise ValueError(f"unsafe link or reparse path: {node}")


_WIN_BY_HANDLE_INFO_CLS = None
_WIN_K32 = None
_WIN_INVALID_HANDLE = None


def _get_windows_kernel32():
    """Initialize Win32 BY_HANDLE_FILE_INFORMATION Structure and kernel32 prototypes once per process."""
    global _WIN_BY_HANDLE_INFO_CLS, _WIN_K32, _WIN_INVALID_HANDLE
    if _WIN_K32 is not None:
        return _WIN_K32, _WIN_BY_HANDLE_INFO_CLS, _WIN_INVALID_HANDLE
    import ctypes
    import ctypes.wintypes as wt

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wt.DWORD),
            ("ftCreationTime", wt.FILETIME),
            ("ftLastAccessTime", wt.FILETIME),
            ("ftLastWriteTime", wt.FILETIME),
            ("dwVolumeSerialNumber", wt.DWORD),
            ("nFileSizeHigh", wt.DWORD),
            ("nFileSizeLow", wt.DWORD),
            ("nNumberOfLinks", wt.DWORD),
            ("nFileIndexHigh", wt.DWORD),
            ("nFileIndexLow", wt.DWORD),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wt.HANDLE
    k32.CreateFileW.argtypes = [
        wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE,
    ]
    k32.GetFileInformationByHandle.restype = wt.BOOL
    k32.GetFileInformationByHandle.argtypes = [wt.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)]
    k32.CloseHandle.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]

    _WIN_BY_HANDLE_INFO_CLS = _BY_HANDLE_FILE_INFORMATION
    _WIN_K32 = k32
    _WIN_INVALID_HANDLE = ctypes.c_void_p(-1).value
    return _WIN_K32, _WIN_BY_HANDLE_INFO_CLS, _WIN_INVALID_HANDLE


def _open_verified_windows_fd(path: Path, flags: int) -> int:
    """Open `path` on Windows with `FILE_FLAG_OPEN_REPARSE_POINT` so links are never followed."""
    import ctypes
    import msvcrt

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_APPEND_DATA = 0x00000004
    FILE_READ_ATTRIBUTES = 0x00000080
    SYNCHRONIZE = 0x00100000
    SHARE_ALL = 0x00000007
    FILE_ATTRIBUTE_DIRECTORY = 0x00000010
    FILE_ATTRIBUTE_NORMAL = 0x00000080
    FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

    acc_mode = flags & (os.O_RDONLY | os.O_WRONLY | os.O_RDWR)
    is_append = bool(flags & os.O_APPEND)
    if acc_mode == os.O_RDWR:
        access = GENERIC_READ | GENERIC_WRITE
    elif acc_mode == os.O_WRONLY:
        access = (FILE_APPEND_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE) if is_append else (GENERIC_WRITE | FILE_READ_ATTRIBUTES)
    else:
        access = GENERIC_READ

    if (flags & os.O_CREAT) and (flags & os.O_EXCL):
        creation = 1  # CREATE_NEW
    elif (flags & os.O_CREAT) and (flags & os.O_TRUNC):
        creation = 2  # CREATE_ALWAYS
    elif flags & os.O_CREAT:
        creation = 4  # OPEN_ALWAYS
    elif flags & os.O_TRUNC:
        creation = 5  # TRUNCATE_EXISTING
    else:
        creation = 3  # OPEN_EXISTING

    k32, info_cls, invalid_handle = _get_windows_kernel32()
    handle = k32.CreateFileW(
        str(path), access, SHARE_ALL, None, creation,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    info = info_cls()
    try:
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (
            (info.dwFileAttributes & (REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))
            or info.nNumberOfLinks > 1
        ):
            raise ValueError(f"unsafe file target (link, hardlink, or non-regular): {path}")
        crt_flags = os.O_BINARY
        if acc_mode == os.O_RDONLY:
            crt_flags |= os.O_RDONLY
        if is_append:
            crt_flags |= os.O_APPEND
        return msvcrt.open_osfhandle(handle, crt_flags)
    except BaseException:
        k32.CloseHandle(handle)
        raise


def open_verified_local_fd(
    path: Path,
    flags: int,
    mode: int = 0o600,
    *,
    check_ancestors: bool = True,
    stop_at: Path | None = None,
) -> int:
    """Open `path` and verify the opened handle is a regular, single-link, non-reparse file."""
    if check_ancestors:
        reject_reparse_chain(path, stop_at=stop_at)
    else:
        try:
            st_leaf = path.lstat()
        except FileNotFoundError:
            st_leaf = None
        if st_leaf is not None and _is_link_or_reparse_stat(st_leaf):
            raise ValueError(f"unsafe link or reparse path: {path}")
    if os.name == "nt":
        return _open_verified_windows_fd(path, flags)
    full_flags = flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(path), full_flags, mode)
    try:
        fst = os.fstat(fd)
        lst = path.lstat()
        if (
            not stat.S_ISREG(fst.st_mode)
            or not stat.S_ISREG(lst.st_mode)
            or _is_link_or_reparse_stat(fst)
            or _is_link_or_reparse_stat(lst)
            or fst.st_nlink > 1
            or (fst.st_ino and lst.st_ino and (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino))
        ):
            raise ValueError(f"unsafe file target (link, hardlink, or non-regular): {path}")
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def file_lock(path: Path, *, timeout=1800, poll=1, announce=None):
    """Keep the inode: unlinking a stale file can split live lock owners.

    The kernel releases a dead owner's lock immediately (also after 30 minutes).
    A live owner is never evicted on age alone. Metadata is replaced only after
    acquisition, so stale PID records cannot block or steal ownership.
    """
    # Resolve the configured root parent once so valid Windows junctions on CODEX_HOME or
    # WORKERS_ROOT keep working, while still enforcing link/reparse rejection on the lock file itself.
    parent = path.parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    lock_target = parent / path.name
    fd = open_verified_local_fd(lock_target, os.O_CREAT | os.O_RDWR | os.O_APPEND, check_ancestors=False)
    started = time.monotonic()
    waited = False
    with os.fdopen(fd, "a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"\0")
            handle.flush()
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (11, 13, 35, 36):
                    raise
                elapsed = time.monotonic() - started
                if not waited and announce:
                    announce(f"wait: {path} (limit={timeout}s)")
                waited = True
                if elapsed >= timeout:
                    raise TimeoutError(f"wait timeout: {path} after {elapsed:.1f}s") from None
                time.sleep(min(poll, timeout - elapsed))
        try:
            # Append mode is intentional; truncate inside the lock before write.
            handle.truncate(1)
            handle.write(json.dumps({"pid": os.getpid(), "acquired_at": time.time()}).encode())
            handle.flush()
            yield time.monotonic() - started if waited else 0.0
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
