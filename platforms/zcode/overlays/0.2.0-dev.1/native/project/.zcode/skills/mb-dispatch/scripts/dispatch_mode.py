"""Dispatch mode stored in the Issue 005 mode ledger."""

MODE_KEY = "native/dispatch/mode"
MODE_ERROR = "dispatch mode operation failed"
MODES = frozenset({"manual", "patrol"})


def read_mode(store: object) -> str | None:
    try:
        with store.snapshot() as snapshot:
            value = snapshot.get("mode", MODE_KEY)
    except Exception:  # noqa: BLE001 - state details stay behind the fixed boundary
        raise RuntimeError(MODE_ERROR) from None
    if value is not None and value not in MODES:
        raise RuntimeError(MODE_ERROR) from None
    return value


def write_mode(store: object, mode: str) -> None:
    if mode not in MODES:
        raise RuntimeError(MODE_ERROR) from None
    try:
        with store.transaction() as transaction:
            transaction.put("mode", MODE_KEY, mode)
    except Exception:  # noqa: BLE001 - state details stay behind the fixed boundary
        raise RuntimeError(MODE_ERROR) from None
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
