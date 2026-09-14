"""Legacy run-file rebuild is replaced by the Issue 005 importer."""

ERROR = "legacy run rebuild blocked"


def persist(store: object, ledger: dict[str, object]) -> None:
    if not isinstance(ledger, dict):
        raise TypeError(ERROR) from None
    try:
        with store.transaction() as transaction:
            for run_id, value in sorted(ledger.items()):
                transaction.put("runs", f"native/rebuilt/{run_id}", value)
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        raise RuntimeError(ERROR) from None


def main() -> None:
    raise SystemExit(ERROR)


if __name__ == "__main__":
    main()
