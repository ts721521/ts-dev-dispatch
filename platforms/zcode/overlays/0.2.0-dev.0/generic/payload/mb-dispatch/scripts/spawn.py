"""Provider routing adapter backed by the adjacent reviewed core."""

from __future__ import annotations

from dataclasses import dataclass

from mb_dispatch_core import provider_routing

ERROR = "spawn routing failed"
TIER_STRONG = "strong"
TIER_FLASH = "flash"


@dataclass(frozen=True)
class RoutedWork:
    decision: provider_routing.RouteDecision
    worktree: str


def load_config(raw):
    return provider_routing.load_config(raw)


def route(
    config,
    capabilities,
    request,
    *,
    store,
    run_id,
    attempt,
    worktree,
    dry_run=False,
    now=None,
    clock=None,
):
    if (
        not isinstance(request, provider_routing.RouteRequest)
        or not isinstance(run_id, str)
        or not run_id
    ):
        raise TypeError(ERROR)
    if not callable(attempt) or not isinstance(worktree, str) or not worktree:
        raise TypeError(ERROR)
    try:
        if dry_run:
            decision = provider_routing.dry_run(
                store, config, capabilities, request, now=now
            )
        else:
            decision = provider_routing.execute(
                store,
                config,
                capabilities,
                request,
                run_id,
                attempt,
                now=now,
                clock=clock,
            )
        return RoutedWork(decision, worktree)
    except provider_routing.RoutingError as exc:
        raise RuntimeError(ERROR) from exc
