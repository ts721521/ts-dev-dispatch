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


def reject_reparse_chain(path: Path) -> None:
    """Reject symlinks or Windows reparse points on `path` and all existing ancestors."""
    cur = path
    chain: list[Path] = []
    while True:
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


def open_verified_local_fd(path: Path, flags: int, mode: int = 0o600, *, check_ancestors: bool = True) -> int:
    """Open `path` and verify the opened handle is a regular, single-link, non-reparse file."""
    if check_ancestors:
        reject_reparse_chain(path)
    else:
        try:
            st_leaf = path.lstat()
        except FileNotFoundError:
            st_leaf = None
        if st_leaf is not None and _is_link_or_reparse_stat(st_leaf):
            raise ValueError(f"unsafe link or reparse path: {path}")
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
