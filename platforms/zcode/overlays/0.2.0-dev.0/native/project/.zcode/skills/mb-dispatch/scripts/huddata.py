"""Read-only HUD projection over an Issue 005 StateStore snapshot."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

HUD_DATA_ERROR = "HUD data unavailable"
_DOMAINS = (
    "runs",
    "quota",
    "cursor",
    "mode",
    "metrics",
    "breaker",
    "heartbeat",
    "plan",
)


class HudDataError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(HUD_DATA_ERROR)


def read_snapshot(
    store: object, keys: Mapping[str, tuple[str, ...]]
) -> Mapping[str, object]:
    """Read one consistent snapshot and never write or synthesize state."""
    if not isinstance(keys, Mapping) or any(
        domain not in _DOMAINS
        or not isinstance(names, tuple)
        or any(not isinstance(name, str) for name in names)
        for domain, names in keys.items()
    ):
        raise HudDataError() from None
    try:
        with store.snapshot() as snapshot:
            result = {
                domain: MappingProxyType(
                    {name: snapshot.get(domain, name) for name in names}
                )
                for domain, names in keys.items()
            }
    except Exception as exc:
        if isinstance(exc, HudDataError):
            raise
        raise HudDataError() from None
    return MappingProxyType(result)


def record_metric(store: object, key: str, value: object) -> None:
    """Persist a HUD metric through the same site-scoped StateStore."""
    if not isinstance(key, str) or not key:
        raise HudDataError() from None
    try:
        with store.transaction() as transaction:
            transaction.put("metrics", key, value)
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        raise HudDataError() from None
