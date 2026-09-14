"""Pure patrol queue analysis with isolated host operations."""

ERROR = "patrol blocked"


def queued_spawnable(board, runs):
    rows = []
    for number, item in board.items():
        dependencies = item.get("depends_on", ())
        if (
            item.get("status") == "queued"
            and all(board.get(dep, {}).get("status") == "done" for dep in dependencies)
            and number not in runs
        ):
            rows.append(number)
    return sorted(rows)


def review_pending(board):
    return sorted(
        number for number, item in board.items() if item.get("status") == "review"
    )


def record_heartbeat(store, key, value):
    _write(store, "heartbeat", key, value)


def record_plan(store, key, value):
    _write(store, "plan", key, value)


def _write(store, domain, key, value):
    if not isinstance(key, str) or not key:
        raise RuntimeError(ERROR)
    try:
        with store.transaction() as transaction:
            transaction.put(domain, key, value)
    except Exception as exc:
        raise RuntimeError(ERROR) from exc


def operate(_action, adapter=None):
    if adapter is None:
        raise RuntimeError(ERROR)
    return adapter.run(_action)
