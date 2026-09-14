"""Canonical quota alias normalization."""

from __future__ import annotations

ERROR = "quota state failed"


def normalize_aliases(values, aliases):
    if not isinstance(values, dict) or not isinstance(aliases, dict):
        raise TypeError(ERROR)
    out = {}
    for name, value in values.items():
        canonical = aliases.get(name, name)
        if not isinstance(name, str) or not isinstance(canonical, str) or not canonical:
            raise ValueError(ERROR)
        if canonical in out and out[canonical] != value:
            raise ValueError(ERROR)
        out[canonical] = value
    return out


def record_quota(store, key, value):
    _record(store, "quota", key, value)


def record_breaker(store, key, value):
    _record(store, "breaker", key, value)


def _record(store, domain, key, value):
    if not isinstance(key, str) or not key:
        raise RuntimeError(ERROR)
    try:
        with store.transaction() as transaction:
            transaction.put(domain, key, value)
    except Exception as exc:
        raise RuntimeError(ERROR) from exc
