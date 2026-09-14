"""State-backed patrol cycle; scheduled task registration remains blocked."""

ERROR = "native task operation blocked"


def run_cycle(
    store: object,
    cycle_id: str,
    plan: dict[str, object],
    action: object,
) -> object:
    if (
        not isinstance(cycle_id, str)
        or not cycle_id
        or not isinstance(plan, dict)
        or not callable(action)
    ):
        raise RuntimeError(ERROR) from None
    try:
        with store.transaction() as transaction:
            transaction.put("plan", f"native/patrol/{cycle_id}", plan)
            transaction.put(
                "heartbeat", f"native/patrol/{cycle_id}", {"status": "running"}
            )
        result = action(plan)
        with store.transaction() as transaction:
            transaction.put(
                "heartbeat", f"native/patrol/{cycle_id}", {"status": "completed"}
            )
        return result
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        raise RuntimeError(ERROR) from None


def main() -> None:
    raise SystemExit(ERROR)


if __name__ == "__main__":
    main()
