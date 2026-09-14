"""Strict app-server evidence adapter for reviewed routing core."""

from __future__ import annotations

import re
from datetime import datetime

from mb_dispatch_core import identity, provider_routing

ERROR = "appserver evidence failed"
FIELDS = ("provider", "model", "api", "reasoning_effort", "service_tier")
_FINISHED = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z\Z")


def actual_report(value):
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise RuntimeError(ERROR)
    try:
        fields = {}
        for name in FIELDS:
            item = value[name]
            if not isinstance(item, dict) or set(item) != {"status", "value"}:
                raise ValueError
            fields[name] = provider_routing.ActualField(
                name, item["status"], item["value"]
            )
        return provider_routing.ActualReport(**fields)
    except (TypeError, ValueError, provider_routing.RoutingError):
        raise RuntimeError(ERROR) from None


def _runner_result(value):
    if not isinstance(value, dict) or set(value) != {
        "success",
        "status_code",
        "error_kind",
        "actual",
        "session_id",
    }:
        raise RuntimeError(ERROR)
    reported = value["actual"]
    if not isinstance(reported, dict) or set(reported) - set(FIELDS):
        raise RuntimeError(ERROR)
    complete = {
        name: reported.get(name, {"status": "not_reported", "value": None})
        for name in FIELDS
    }
    actual = actual_report(complete)
    try:
        return provider_routing.AttemptResult(
            value["success"],
            value["status_code"],
            value["error_kind"],
            actual,
            value["session_id"],
        )
    except provider_routing.RoutingError:
        raise RuntimeError(ERROR) from None


def attempt_callback(
    spec,
    config,
    routing_matrix,
    host_matrix,
    runner,
    *,
    site_key,
    now,
):
    if (
        not isinstance(spec, provider_routing.AttemptSpec)
        or not isinstance(config, provider_routing.RoutingConfig)
        or not isinstance(routing_matrix, provider_routing.RoutingCapabilityMatrix)
        or not isinstance(host_matrix, identity.CapabilityMatrix)
        or routing_matrix.host_capabilities != host_matrix
        or not callable(runner)
    ):
        raise RuntimeError(ERROR)
    pool = config.pools.get(spec.pool_id)
    if pool is None or any(
        getattr(spec, name) != getattr(pool, name)
        for name in (
            "pool_id",
            "lane",
            "quota_bucket_id",
            "provider",
            "model",
            "api",
            "reasoning_effort",
            "service_tier",
            "argv",
        )
    ):
        raise RuntimeError(ERROR)

    def attempt(candidate):
        if candidate != spec:
            raise RuntimeError(ERROR)
        try:
            host_matrix.require_verified(now=now)
            routing_matrix.require(config, site_key=site_key, now=now)
            result = _runner_result(runner(candidate))
            if any(
                getattr(result.actual, name).status == "verified"
                and getattr(result.actual, name).value != getattr(spec, name)
                for name in FIELDS
            ):
                raise RuntimeError(ERROR)
            return result
        except (identity.CapabilityError, provider_routing.RoutingError):
            raise RuntimeError(ERROR) from None
        except RuntimeError:
            raise RuntimeError(ERROR) from None
        except Exception:  # noqa: BLE001 - runner details stay behind fixed error
            raise RuntimeError(ERROR) from None

    return attempt


def classify_turn(value):
    if (
        not isinstance(value, dict)
        or set(value) - {"status", "finishedAt"}
        or "status" not in value
    ):
        raise RuntimeError(ERROR)
    status = value["status"]
    finished = value.get("finishedAt")
    if status == "running" and finished is None:
        return "running"
    if (
        status in {"completed", "failed", "cancelled"}
        and isinstance(finished, str)
        and _FINISHED.fullmatch(finished)
    ):
        try:
            datetime.fromisoformat(finished.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RuntimeError(ERROR) from exc
        return "terminal"
    raise RuntimeError(ERROR)


record_managed_binding = provider_routing.record_managed_binding
resolve_resume = provider_routing.resolve_resume
attach_successor_session = provider_routing.attach_successor_session
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
