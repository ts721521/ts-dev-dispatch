"""Native worktree and provider-routing adapter for the ZCode candidate."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mb_dispatch_core import provider_routing

NATIVE_ERROR = "native dispatch operation failed"
_BRANCH = re.compile(r"(?:codex/)?t(?P<issue>[1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_DECLARATION = re.compile(
    r"(?:^|\s)分支\s+(?:`(?P<quoted>[^`]*)`|(?P<plain>[^\s；;，,。]+))"
)


class NativeDispatchError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(NATIVE_ERROR)


class BranchSpecError(NativeDispatchError):
    """A declared native branch is ambiguous or malformed."""


@dataclass(frozen=True, slots=True)
class BranchSpec:
    issue_number: int
    branch: str

    def __post_init__(self) -> None:
        match = _BRANCH.fullmatch(self.branch) if isinstance(self.branch, str) else None
        if type(self.issue_number) is not int or match is None:
            raise BranchSpecError() from None
        if int(match.group("issue")) != self.issue_number:
            raise BranchSpecError() from None

    @property
    def worktree_name(self) -> str:
        return worktree_dirname(self.branch)


def branch_tokens(body: str | None) -> list[tuple[str, bool]]:
    if body is not None and not isinstance(body, str):
        raise BranchSpecError() from None
    result: list[tuple[str, bool]] = []
    for match in _DECLARATION.finditer(body or ""):
        quoted = match.group("quoted")
        result.append(
            (quoted if quoted is not None else match.group("plain"), quoted is not None)
        )
    return result


def branch_from_body(body: str | None, issue_number: int) -> str:
    if type(issue_number) is not int or issue_number < 1:
        raise BranchSpecError() from None
    declarations: set[str] = set()
    for token, quoted in branch_tokens(body):
        if _BRANCH.fullmatch(token) is None:
            if quoted:
                raise BranchSpecError() from None
            continue
        declarations.add(token)
    if len(declarations) > 1:
        raise BranchSpecError() from None
    branch = next(iter(declarations), f"t{issue_number}-work")
    BranchSpec(issue_number, branch)
    return branch


def worktree_dirname(branch: str) -> str:
    if not isinstance(branch, str) or _BRANCH.fullmatch(branch) is None:
        raise BranchSpecError() from None
    return branch.removeprefix("codex/")


def worktree_path(worktrees_root: str | Path, spec: BranchSpec) -> Path:
    root = Path(worktrees_root)
    if not root.is_absolute() or not isinstance(spec, BranchSpec):
        raise NativeDispatchError() from None
    candidate = root / spec.worktree_name
    if candidate.parent != root:
        raise NativeDispatchError() from None
    return candidate


def dry_route(
    store: object,
    config: provider_routing.RoutingConfig,
    capabilities: provider_routing.RoutingCapabilityMatrix,
    request: provider_routing.RouteRequest,
    *,
    now: object = None,
) -> provider_routing.RouteDecision:
    """Delegate a read-only preview to the audited routing core."""
    kwargs = {} if now is None else {"now": now}
    return provider_routing.dry_run(store, config, capabilities, request, **kwargs)


def execute_route(
    store: object,
    config: provider_routing.RoutingConfig,
    capabilities: provider_routing.RoutingCapabilityMatrix,
    request: provider_routing.RouteRequest,
    run_id: str,
    attempt: Callable[[provider_routing.AttemptSpec], provider_routing.AttemptResult],
    *,
    now: object = None,
    clock: Callable[[], object] | None = None,
) -> provider_routing.RouteDecision:
    """Delegate lane, fallback, quota, cursor and run persistence to Issue 006."""
    kwargs = {}
    if now is not None:
        kwargs["now"] = now
    if clock is not None:
        kwargs["clock"] = clock
    return provider_routing.execute(
        store, config, capabilities, request, run_id, attempt, **kwargs
    )
