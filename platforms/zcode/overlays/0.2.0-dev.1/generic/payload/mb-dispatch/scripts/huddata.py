"""Read-only HUD projection with one StateStore read per display generation."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from mb_dispatch_core import state

ERROR = "hud data failed"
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


def read_snapshot(store, keys):
    if not isinstance(store, state.StateStore) or not isinstance(keys, Mapping):
        raise TypeError(ERROR)
    if any(
        domain not in _DOMAINS
        or not isinstance(names, tuple)
        or any(not isinstance(name, str) for name in names)
        for domain, names in keys.items()
    ):
        raise ValueError(ERROR)
    try:
        with store.snapshot() as snapshot:
            value = {
                domain: MappingProxyType(
                    {name: snapshot.get(domain, name) for name in names}
                )
                for domain, names in keys.items()
            }
    except state.StateError as exc:
        raise RuntimeError(ERROR) from exc
    return MappingProxyType(value)


def read_metrics(store, key):
    if not isinstance(store, state.StateStore):
        raise TypeError(ERROR)
    return read_snapshot(store, {"metrics": (key,)})["metrics"][key]


@dataclass(slots=True)
class SnapshotCache:
    """Cache a projection until the caller advances its source generation."""

    _generation: object = field(default=None, init=False, repr=False)
    _keys: tuple[tuple[str, tuple[str, ...]], ...] = field(
        default=(), init=False, repr=False
    )
    _value: Mapping[str, object] | None = field(default=None, init=False, repr=False)
    _lock: object = field(default_factory=threading.Lock, init=False, repr=False)

    def read(self, store, keys, generation):
        fingerprint = (
            generation.fingerprint()
            if callable(getattr(generation, "fingerprint", None))
            else None
        )
        if fingerprint is None:
            raise ValueError(ERROR)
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
