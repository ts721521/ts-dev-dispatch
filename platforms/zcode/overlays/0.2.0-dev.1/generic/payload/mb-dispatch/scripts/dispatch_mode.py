"""Pure dispatch-mode policy."""

MODES = ("tier", "flash-all", "flash-everything")
DEFAULT_MODE = "tier"
MODE_KEY = "generic/dispatch-mode"


def normalize(value):
    if value not in MODES:
        raise ValueError("mode failed")
    return value


def mode_at(spawned_at, history):
    eligible = []
    for event in history:
        if not isinstance(event, dict) or set(event) != {"mode", "since"}:
            raise ValueError("mode failed")
        mode = normalize(event["mode"])
        since = event["since"]
        if not isinstance(since, str):
            raise TypeError("mode failed")
        if since <= spawned_at:
            eligible.append((since, mode))
    return max(eligible, default=("", DEFAULT_MODE))[1]


def load(store):
    try:
        with store.snapshot() as snapshot:
            return snapshot.get("mode", MODE_KEY) or DEFAULT_MODE
    except Exception as exc:
        raise RuntimeError("mode failed") from exc


def save(store, value):
    value = normalize(value)
    try:
        with store.transaction() as transaction:
            transaction.put("mode", MODE_KEY, value)
    except Exception as exc:
        raise RuntimeError("mode failed") from exc
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
