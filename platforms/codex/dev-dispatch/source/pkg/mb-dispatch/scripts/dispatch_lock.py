"""Process locks with stable identities independent of each seat's TEMP."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import time


@contextmanager
def file_lock(path: Path, *, timeout=1800, poll=1, announce=None):
    """Keep the inode: unlinking a stale file can split live lock owners.

    The kernel releases a dead owner's lock immediately (also after 30 minutes).
    A live owner is never evicted on age alone. Metadata is replaced only after
    acquisition, so stale PID records cannot block or steal ownership.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    waited = False
    with path.open("a+b") as handle:
        if path.stat().st_size == 0:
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
