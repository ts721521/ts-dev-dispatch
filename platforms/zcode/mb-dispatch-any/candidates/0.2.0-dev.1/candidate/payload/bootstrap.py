"""Offline bootstrap plan generator; performs no installation."""

from __future__ import annotations

import json

from adapt import AdaptError, adapt


def build_plan(raw):
    try:
        config = json.loads(adapt(raw))
    except (AdaptError, json.JSONDecodeError) as exc:
        raise RuntimeError("generic bootstrap blocked") from exc
    return {
        "schema": 1,
        "platform": "zcode",
        "status": "review-required",
        "config": config,
    }


def execute_plan(plan, *, installer=None, execute=False):
    """Execute only through an explicitly supplied ZCode installer."""

    if (
        not execute
        or installer is None
        or not callable(getattr(installer, "install", None))
        or not isinstance(plan, dict)
        or plan.get("platform") != "zcode"
    ):
        raise RuntimeError("generic bootstrap blocked")
    try:
        return installer.install(plan, execute=True)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise RuntimeError("generic bootstrap blocked") from exc
