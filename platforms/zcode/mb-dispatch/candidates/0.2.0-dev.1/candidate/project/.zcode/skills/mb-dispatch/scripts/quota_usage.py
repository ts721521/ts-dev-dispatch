"""Read-only quota projection from the Issue 005 snapshot."""


def read_bucket(store: object, key: str) -> object | None:
    if not isinstance(key, str) or not key:
        raise RuntimeError("quota usage unavailable") from None
    try:
        with store.snapshot() as snapshot:
            return snapshot.get("quota", key)
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        raise RuntimeError("quota usage unavailable") from None

if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
