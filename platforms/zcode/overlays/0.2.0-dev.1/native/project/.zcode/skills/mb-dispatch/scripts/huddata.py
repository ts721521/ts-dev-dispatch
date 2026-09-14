"""Read-only HUD projection over an Issue 005 StateStore snapshot."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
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


@dataclass(slots=True)
class SnapshotCache:
    """Serve one StateStore read per display refresh generation."""

    _generation: object = field(default=None, init=False, repr=False)
    _keys: tuple[tuple[str, tuple[str, ...]], ...] = field(
        default=(), init=False, repr=False
    )
    _value: Mapping[str, object] | None = field(default=None, init=False, repr=False)
    _lock: object = field(default_factory=threading.Lock, init=False, repr=False)

    def read(
        self,
        store: object,
        keys: Mapping[str, tuple[str, ...]],
        generation: object,
    ) -> Mapping[str, object]:
        fingerprint = (
            generation.fingerprint()
            if callable(getattr(generation, "fingerprint", None))
            else None
        )
        if fingerprint is None:
            raise HudDataError() from None
        key = tuple(sorted(keys.items())) if isinstance(keys, Mapping) else ()
        with self._lock:
            if (
                self._value is None
                or fingerprint != self._generation
                or key != self._keys
            ):
                self._value = read_snapshot(store, keys)
                self._generation = fingerprint
                self._keys = key
            return self._value
