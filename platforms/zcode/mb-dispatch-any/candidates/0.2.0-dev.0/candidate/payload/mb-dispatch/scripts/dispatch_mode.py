"""Pure dispatch-mode policy."""

MODES = ("tier", "flash-all", "flash-everything")
DEFAULT_MODE = "tier"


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
