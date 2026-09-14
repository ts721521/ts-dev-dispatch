"""Fail-closed native quota alias resolution."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

QUOTA_ERROR = "quota configuration invalid"


class QuotaConfigError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(QUOTA_ERROR)


def _fail() -> None:
    raise QuotaConfigError() from None


_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def _name(value: object) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        _fail()
    return value


def resolve_aliases(
    values: Mapping[str, object], canonical: str, aliases: tuple[str, ...]
) -> object | None:
    """Accept equivalent duplicate aliases and reject conflicting definitions."""
    if (
        not isinstance(values, Mapping)
        or _name(canonical) != canonical
        or not isinstance(aliases, tuple)
        or any(_name(alias) != alias for alias in aliases)
        or len(set(aliases)) != len(aliases)
        or canonical in aliases
    ):
        _fail()
    present = [values[name] for name in (canonical, *aliases) if name in values]
    if not present:
        return None
    first = present[0]
    if any(type(value) is not type(first) or value != first for value in present[1:]):
        _fail()
    return first


def normalized_pool_options(
    values: Mapping[str, object], aliases: Mapping[str, tuple[str, ...]]
) -> Mapping[str, object]:
    if not isinstance(aliases, Mapping):
        _fail()
    ownership: dict[str, str] = {}
    for canonical, names in aliases.items():
        canonical = _name(canonical)
        if not isinstance(names, tuple):
            _fail()
        for name in (canonical, *names):
            name = _name(name)
            if name in ownership:
                _fail()
            ownership[name] = canonical
    result = {}
    for canonical, names in aliases.items():
        value = resolve_aliases(values, canonical, names)
        if value is not None:
            result[canonical] = value
    return MappingProxyType(result)


def record_quota(store: object, key: str, value: object) -> None:
    _record(store, "quota", key, value)


def record_breaker(store: object, key: str, value: object) -> None:
    _record(store, "breaker", key, value)


def _record(store: object, domain: str, key: str, value: object) -> None:
    if not isinstance(key, str) or not key:
        _fail()
    try:
        with store.transaction() as transaction:
            transaction.put(domain, key, value)
    except Exception:  # noqa: BLE001 - state details stay behind fixed error
        _fail()
