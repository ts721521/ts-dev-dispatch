"""Native app-server persistence adapter."""

from __future__ import annotations

from datetime import datetime, timezone

from mb_dispatch_core import provider_routing

APPSERVER_ERROR = "app-server operation failed"


class AppServerError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(APPSERVER_ERROR)


def _model(config: provider_routing.RoutingConfig, model: str) -> None:
    if not isinstance(config, provider_routing.RoutingConfig) or not isinstance(
        model, str
    ):
        raise AppServerError() from None
    if model not in {pool.model for pool in config.pools.values()}:
        raise AppServerError() from None


def record_status(
    store: object,
    config: provider_routing.RoutingConfig,
    run_id: str,
    *,
    model: str,
    status: str,
    decision: provider_routing.RouteDecision | None = None,
    now: datetime | None = None,
) -> None:
    """Reject unknown models before opening the write transaction."""
    _model(config, model)
    if status not in {"running", "completed", "failed", "cancelled"}:
        raise AppServerError() from None
    if decision is not None and not isinstance(
        decision, provider_routing.RouteDecision
    ):
        raise AppServerError() from None
    if status == "completed" and not _completed_decision_matches(model, decision):
        raise AppServerError() from None
    value = {"status": status, "model": model, "decision": _decision_value(decision)}
    if status != "running":
        current = now if now is not None else datetime.now(timezone.utc)
        if current.tzinfo is None:
            raise AppServerError() from None
        value["finishedAt"] = (
            current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        )
    try:
        with store.transaction() as transaction:
            transaction.put("runs", f"native/appserver/{run_id}", value)
    except Exception:  # noqa: BLE001 - state details stay behind the fixed boundary
        raise AppServerError() from None


def _completed_decision_matches(
    model: str, decision: provider_routing.RouteDecision | None
) -> bool:
    if (
        not isinstance(decision, provider_routing.RouteDecision)
        or decision.outcome != "selected"
        or decision.attempt_status != "attempted"
        or decision.resolved is None
        or decision.actual is None
        or decision.session_id is None
        or not decision.attempts
        or not decision.attempted_pools
        or decision.attempted_pools[-1] != decision.resolved.pool_id
        or decision.attempts[-1].resolved != decision.resolved
        or decision.attempts[-1].actual != decision.actual
        or decision.attempts[-1].session_id != decision.session_id
        or not decision.attempts[-1].success
        or decision.requested.model != model
        or decision.resolved.model != model
    ):
        return False
    actual_fields = (
        "provider",
        "model",
        "api",
        "reasoning_effort",
        "service_tier",
    )
    if any(
        getattr(decision.actual, field).status != "verified" for field in actual_fields
    ):
        return False
    return (
        all(
            getattr(decision.actual, field).value == getattr(decision.resolved, field)
            for field in actual_fields
        )
        and decision.actual.model.value == model
    )


def _decision_value(decision: provider_routing.RouteDecision | None) -> object:
    if decision is None:
        return None
    return {
        "outcome": decision.outcome,
        "attempt_status": decision.attempt_status,
        "requested": {
            "lane": decision.requested.lane,
            "provider": decision.requested.provider,
            "model": decision.requested.model,
            "api": decision.requested.api,
            "reasoning_effort": decision.requested.reasoning_effort,
            "service_tier": decision.requested.service_tier,
        },
        "resolved": None
        if decision.resolved is None
        else {
            "pool_id": decision.resolved.pool_id,
            "lane": decision.resolved.lane,
            "provider": decision.resolved.provider,
            "model": decision.resolved.model,
            "api": decision.resolved.api,
            "reasoning_effort": decision.resolved.reasoning_effort,
            "service_tier": decision.resolved.service_tier,
        },
        "actual": None
        if decision.actual is None
        else {
            field: {
                "status": getattr(decision.actual, field).status,
                "value": getattr(decision.actual, field).value,
            }
            for field in (
                "provider",
                "model",
                "api",
                "reasoning_effort",
                "service_tier",
            )
        },
        "session_id": decision.session_id,
    }


def resolve_resume(*args: object, **kwargs: object) -> provider_routing.ResumeDecision:
    return provider_routing.resolve_resume(*args, **kwargs)


def attach_successor_session(*args: object, **kwargs: object) -> None:
    provider_routing.attach_successor_session(*args, **kwargs)
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
