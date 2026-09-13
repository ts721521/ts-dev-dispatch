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
