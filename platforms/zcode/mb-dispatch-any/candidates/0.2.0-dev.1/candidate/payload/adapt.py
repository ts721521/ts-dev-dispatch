"""Strict JSON-only adapter validated by the adjacent routing core."""

from __future__ import annotations

import json

from mb_dispatch_core import provider_routing

ERROR = "generic adaptation failed"
MAX_BYTES = 256 * 1024


class AdaptError(ValueError):
    pass


def _fail():
    raise AdaptError(ERROR)


def _plain(config):
    return {
        "schema": config.schema,
        "platform": config.platform,
        "pools": [
            {
                "pool_id": pool.pool_id,
                "lane": pool.lane,
                "quota_bucket_id": pool.quota_bucket_id,
                "provider": pool.provider,
                "model": pool.model,
                "api": pool.api,
                "reasoning_effort": pool.reasoning_effort,
                "service_tier": pool.service_tier,
                "argv": list(pool.argv),
            }
            for pool in config.pools.values()
        ],
        "lanes": {name: list(values) for name, values in config.lanes.items()},
        "transitions": dict(config.transitions),
        "max_attempts": config.max_attempts,
        "cooldown_seconds": config.cooldown_seconds,
        "lease_seconds": config.lease_seconds,
    }


def adapt(raw):
    try:
        encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
        if not isinstance(encoded, bytes) or len(encoded) > MAX_BYTES:
            _fail()
        config = provider_routing.load_config(encoded)
        if not config.transitions:
            _fail()
        result = json.dumps(
            _plain(config), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        provider_routing.load_config(result)
        return result
    except (
        UnicodeError,
        TypeError,
        ValueError,
        RecursionError,
        provider_routing.RoutingError,
    ) as exc:
        if isinstance(exc, AdaptError):
            raise
        raise AdaptError(ERROR) from None
