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


def run_cycle(store, cycle_id, board, runs, adapter):
    if not isinstance(cycle_id, str) or not cycle_id or adapter is None:
        raise RuntimeError(ERROR)
    plan = {
        "spawn": queued_spawnable(board, runs),
        "review": review_pending(board),
    }
    try:
        with store.transaction() as transaction:
            transaction.put("plan", f"generic/patrol/{cycle_id}", plan)
            transaction.put(
                "heartbeat", f"generic/patrol/{cycle_id}", {"status": "running"}
            )
        result = adapter.run(plan)
        with store.transaction() as transaction:
            transaction.put(
                "heartbeat", f"generic/patrol/{cycle_id}", {"status": "completed"}
            )
        return result
    except Exception as exc:
        raise RuntimeError(ERROR) from exc
