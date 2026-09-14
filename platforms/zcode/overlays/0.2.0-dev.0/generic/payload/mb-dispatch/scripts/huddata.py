"""Read-only HUD projection over Issue 005 StateStore snapshots."""

from mb_dispatch_core import state

ERROR = "hud data failed"


def read_metrics(store, key):
    if not isinstance(store, state.StateStore):
        raise TypeError(ERROR)
    try:
        with store.snapshot() as snapshot:
            return snapshot.get("metrics", key)
    except state.StateError as exc:
        raise RuntimeError(ERROR) from exc


def record_metric(store, key, value):
    if not isinstance(store, state.StateStore) or not isinstance(key, str) or not key:
        raise TypeError(ERROR)
    try:
        with store.transaction() as transaction:
            transaction.put("metrics", key, value)
    except state.StateError as exc:
        raise RuntimeError(ERROR) from exc
