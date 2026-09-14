"""Provider routing adapter backed by the adjacent reviewed core."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from mb_dispatch_core import provider_routing

ERROR = "spawn routing failed"
TIER_STRONG = "strong"
TIER_FLASH = "flash"
_SITE_KEY = re.compile(r"[0-9a-f]{64}\Z")
_DECLARED_BRANCH = re.compile(r"(?:^|\s)分支\s+`(t[1-9][0-9]*-[a-z0-9]+(?:-[a-z0-9]+)*)`")


@dataclass(frozen=True)
class RoutedWork:
    decision: provider_routing.RouteDecision
    worktree: str


@dataclass(frozen=True, slots=True)
class LaunchContext:
    platform: str
    site_key: str
    worktree: Path
    skill_root: Path


def branch_from_body(body: str | None, issue_number: int) -> str:
    """Preserve the legacy generic fallback used by new_meta_review self-test."""
    if type(issue_number) is not int or issue_number < 1 or (body is not None and not isinstance(body, str)):
        raise RuntimeError(ERROR) from None
    match = _DECLARED_BRANCH.search(body or "")
    branch = match.group(1) if match else f"t{issue_number}-work"
    return branch if branch.startswith(f"t{issue_number}-") else f"t{issue_number}-work"


def _context(*, platform, site_key, worktree, worktrees_root, skill_root):
    if platform != "zcode" or not isinstance(site_key, str) or _SITE_KEY.fullmatch(site_key) is None:
        raise RuntimeError(ERROR) from None
    root, cwd, skill = Path(worktrees_root), Path(worktree), Path(skill_root)
    if (not root.is_absolute() or not cwd.is_absolute() or not skill.is_absolute()
            or not root.is_dir() or not cwd.is_dir() or not skill.is_dir()):
        raise RuntimeError(ERROR) from None
    try:
        cwd.relative_to(root)
    except ValueError:
        raise RuntimeError(ERROR) from None
    return LaunchContext(platform, site_key, cwd, skill)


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
    except provider_routing.RoutingError:
        raise RuntimeError(ERROR) from None


def dispatch(
    config,
    capabilities,
    request,
    *,
    store,
    run_id,
    launcher,
    worktree,
    worktrees_root,
    site_key,
    skill_root,
    platform="zcode",
    dry_run=False,
    now=None,
    clock=None,
):
    """Production entry point using a host-injected process/app-server launcher."""
    if not callable(launcher):
        raise TypeError(ERROR) from None
    context = _context(platform=platform, site_key=site_key, worktree=worktree,
                       worktrees_root=worktrees_root, skill_root=skill_root)
    return route(
        config, capabilities, request, store=store, run_id=run_id,
        attempt=lambda spec: launcher(spec, context), worktree=str(context.worktree),
        dry_run=dry_run, now=now,
        clock=clock,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="spawn.py")
    commands = parser.add_subparsers(dest="command", required=True)
    launch = commands.add_parser("launch", description="Launch in a bounded ZCode worktree.")
    launch.add_argument("issue", type=int)
    launch.add_argument("--worktree", required=True, type=Path)
    launch.add_argument("--worktrees-root", required=True, type=Path)
    launch.add_argument("--skill-root", required=True, type=Path)
    launch.add_argument("--site-key", required=True)
    for name in ("provider", "model", "api", "reasoning-effort", "service-tier"):
        launch.add_argument(f"--{name}", required=True)
    launch.add_argument("--worker-argv-json", help=("JSON string array for the worker command; "
        "defaults to MB_DISPATCH_WORKER_ARGV_JSON. Last stdout line must report session_id "
        "and all requested provider fields."))
    args = parser.parse_args(argv)
    try:
        context = _context(platform="zcode", site_key=args.site_key, worktree=args.worktree,
                           worktrees_root=args.worktrees_root, skill_root=args.skill_root)
        raw = args.worker_argv_json or os.environ.get("MB_DISPATCH_WORKER_ARGV_JSON", "")
        worker = json.loads(raw)
        if not isinstance(worker, list) or not worker or any(
                not isinstance(item, str) or not item for item in worker):
            raise RuntimeError(ERROR)
        completed = subprocess.run(tuple(worker), cwd=context.worktree, text=True,
            capture_output=True, check=False, timeout=3600,
            env={**os.environ, "MB_DISPATCH_PLATFORM": "zcode",
                 "MB_DISPATCH_SITE_KEY": args.site_key})
        lines = completed.stdout.splitlines()
        reported = json.loads(lines[-1]) if lines else None
        expected = {name: getattr(args, name) for name in
                    ("provider", "model", "api", "reasoning_effort", "service_tier")}
        if (completed.returncode != 0 or not isinstance(reported, dict)
                or not isinstance(reported.get("session_id"), str)
                or any(reported.get(name) != value for name, value in expected.items())):
            raise RuntimeError(ERROR)
        print(json.dumps({"action": "spawn", "issue": args.issue, "status": "completed",
            "worktree": str(context.worktree.resolve(strict=True)),
            "session_id": reported["session_id"], "actual": expected},
            sort_keys=True, separators=(",", ":")))
        return 0
    except Exception:  # noqa: BLE001 - CLI boundary emits one fixed error
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
