"""State-backed patrol projections; scheduled host operation remains blocked."""

ERROR = "native task operation blocked"


def record_heartbeat(store: object, key: str, value: object) -> None:
    _write(store, "heartbeat", key, value)


def record_plan(store: object, key: str, value: object) -> None:
    _write(store, "plan", key, value)


def _write(store: object, domain: str, key: str, value: object) -> None:
    if not isinstance(key, str) or not key:
        raise RuntimeError(ERROR) from None
    try:
        with store.transaction() as transaction:
            transaction.put(domain, key, value)
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        raise RuntimeError(ERROR) from None


def main() -> None:
    raise SystemExit(ERROR)


if __name__ == "__main__":
    main()
