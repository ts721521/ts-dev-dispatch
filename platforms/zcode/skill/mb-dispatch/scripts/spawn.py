"""Native worktree and provider-routing adapter for the ZCode candidate."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

def _ensure_import_paths() -> None:
    """Make sibling scripts (and repo src) importable under ``python -I`` (#96)."""
    scripts = Path(__file__).resolve().parent
    ordered: list[Path] = [scripts]
    for parent in scripts.parents:
        candidate = parent / "src"
        if (candidate / "mb_dispatch_core").is_dir():
            ordered.append(candidate)
            break
    for path in ordered:
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)


_ensure_import_paths()

import dispatch_config  # noqa: E402

from mb_dispatch_core import provider_routing  # noqa: E402

NATIVE_ERROR = "native dispatch operation failed"
WORKER_COMMAND_ERROR = (
    "worker command is invalid: use a non-empty JSON string array in "
    "--worker-argv-json or MB_DISPATCH_WORKER_ARGV_JSON"
)
BRIDGE_ERROR_PREFIX = "zcode worker bridge error: "
BRIDGE_ENV_ALLOWLIST = (
    "PATH",
    "SystemRoot",
    "WINDIR",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "ZCODE_CLI_PATH",
    # Provider config file locations passed by ZCode desktop hosts (see
    # zcode_worker_bridge.ENV_ALLOWLIST); paths only, never credentials.
    "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
    "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
)
WORKTREE_PATH_LIMIT = 240
WORKTREE_PATH_ERROR = (
    "worktree path is too long; use a shorter --worktrees-root or branch"
)
WORKER_OUTPUT_FORMAT_HINT = (
    "最终汇报使用普通 Markdown 和 Unicode 空格；不要使用 HTML 实体，如 &#x20;。"
)
_BRANCH = re.compile(r"t(?P<issue>[1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_SITE_KEY = re.compile(r"[0-9a-f]{64}\Z")
_DECLARATION = re.compile(
    r"(?:^|\s)分支\s+(?:`(?P<quoted>[^`]*)`|(?P<plain>[^\s；;，,。]+))"
)
_RESULT_STATUSES = {"complete", "blocked", "changes-requested", "comment"}
_SENSITIVE_RESULT_KEYS = {
    "api", "apikey", "apiurl", "baseurl", "endpoint", "endpointurl",
    "headers", "authorization", "token", "credential", "credentials",
}
_SENSITIVE_RESULT_VALUE = re.compile(
    r"(?:api[_-]?key|token|authorization|headers|base[_-]?url|endpoint)\s*[:=]",
    re.IGNORECASE,
)
class NativeDispatchError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(NATIVE_ERROR)


class BranchSpecError(NativeDispatchError):
    """A declared native branch is ambiguous or malformed."""


class WorktreePathError(NativeDispatchError):
    """The selected root and branch exceed the conservative Windows budget."""

    def __init__(self) -> None:
        RuntimeError.__init__(self, WORKTREE_PATH_ERROR)


class WorkerCommandError(NativeDispatchError):
    def __init__(self) -> None:
        RuntimeError.__init__(self, WORKER_COMMAND_ERROR)



def _safe_reported(stdout_text: str) -> dict:
    lines = stdout_text.splitlines()
    if not lines:
        return {}
    try:
        value = json.loads(lines[-1])
    except (TypeError, json.JSONDecodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _print_reconciliation(
    *,
    issue: int,
    role: str,
    worktree: Path,
    session_id: str,
    stage: str,
    summary: str | None = None,
) -> None:
    """Emit a machine-readable receipt when the worker ran but final result is missing (#97)."""
    payload: dict[str, object] = {
        "action": "spawn",
        "error": NATIVE_ERROR,
        "issue": issue,
        "role": role,
        "session_id": session_id,
        "stage": stage,
        "status": "needs-reconciliation",
        "worktree": str(worktree),
    }
    if summary:
        payload["summary"] = summary
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))

def _worker_env(
    input_json: str, *, default_bridge: bool, site_key: str | None = None
) -> dict[str, str]:
    if not default_bridge:
        environment = {
            **os.environ,
            "MB_DISPATCH_PLATFORM": "zcode",
            "MB_DISPATCH_INPUT_JSON": input_json,
        }
        if site_key is not None:
            environment["MB_DISPATCH_SITE_KEY"] = site_key
        return environment
    return {
        **{name: os.environ[name] for name in BRIDGE_ENV_ALLOWLIST if name in os.environ},
        "MB_DISPATCH_INPUT_JSON": input_json,
    }


def _task_input(raw: str) -> tuple[dict, str]:
    task = json.loads(raw)
    if not isinstance(task, dict) or {
        "role",
        "task",
        "ownership",
        "acceptance",
    } - set(task):
        raise NativeDispatchError() from None
    role = task["role"]
    if (
        role not in dispatch_config.ROLES
        or not isinstance(task["task"], str)
        or not task["task"].strip()
        or any(
            not isinstance(task[field], list)
            or not task[field]
            or any(
                not isinstance(item, str) or not item.strip() for item in task[field]
            )
            for field in ("ownership", "acceptance")
        )
    ):
        raise NativeDispatchError() from None
    return task, role


def _decode_stream(stream: str | bytes | None) -> str:
    if stream is None:
        return ""
    if isinstance(stream, str):
        return stream
    return stream.decode("utf-8", "replace")


def _result(reported: dict) -> dict:
    result = reported.get("result")
    if (
        not isinstance(result, dict)
        or result.get("status") not in _RESULT_STATUSES
        or any(
            not isinstance(result.get(field), list)
            for field in ("changed_files", "verification", "blockers")
        )
        or _contains_sensitive_data(result)
    ):
        raise NativeDispatchError() from None
    return result


def _contains_sensitive_data(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            isinstance(key, str)
            and re.sub(r"[^a-z0-9]", "", key.casefold()) in _SENSITIVE_RESULT_KEYS
            or _contains_sensitive_data(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_sensitive_data(item) for item in value)
    return isinstance(value, str) and _SENSITIVE_RESULT_VALUE.search(value) is not None


@dataclass(frozen=True, slots=True)
class RoutedWork:
    decision: provider_routing.RouteDecision
    worktree: str


@dataclass(frozen=True, slots=True)
class LaunchContext:
    platform: str
    site_key: str
    worktree: Path
    skill_root: Path

    def __post_init__(self) -> None:
        if (
            self.platform != "zcode"
            or _SITE_KEY.fullmatch(self.site_key) is None
            or not self.worktree.is_absolute()
            or not self.worktree.is_dir()
            or not self.skill_root.is_absolute()
            or not self.skill_root.is_dir()
        ):
            raise NativeDispatchError() from None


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
    return branch


def project_key(repository_root: str | Path) -> str:
    repository = Path(repository_root)
    if not repository.is_absolute():
        raise NativeDispatchError() from None
    basename = repository.name.casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", basename).strip("-") or "repo"
    identity = os.path.normcase(str(repository.resolve(strict=False))).casefold()
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:15].rstrip('-') or 'repo'}-{suffix}"


def default_worktrees_root(repository_root: str | Path) -> Path:
    return Path.home() / "mbw" / project_key(repository_root)


def selected_worktrees_root(
    worktrees_root: str | Path | None, repository_root: str | Path
) -> Path:
    return (
        default_worktrees_root(repository_root)
        if worktrees_root is None
        else Path(worktrees_root)
    )


def worktree_path(worktrees_root: str | Path, spec: BranchSpec) -> Path:
    root = Path(worktrees_root)
    if not root.is_absolute() or not isinstance(spec, BranchSpec):
        raise NativeDispatchError() from None
    candidate = root / spec.worktree_name
    if candidate.parent != root:
        raise NativeDispatchError() from None
    if len(str(candidate)) > WORKTREE_PATH_LIMIT:
        raise WorktreePathError() from None
    return candidate


def _git_value(path: Path, *arguments: str) -> str:
    try:
        return subprocess.run(
            ("git", *arguments), cwd=path, text=True, capture_output=True, check=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001 - fixed dispatch boundary masks git details
        raise NativeDispatchError() from None


def verified_worktree(
    worktrees_root: str | Path, spec: BranchSpec, repository_root: str | Path
) -> Path:
    raw_root = Path(worktrees_root)
    raw_candidate = worktree_path(raw_root, spec)
    root = raw_root.resolve(strict=True)
    candidate = raw_candidate.resolve(strict=True)
    repository = Path(repository_root).resolve(strict=True)
    try:
        if (
            candidate.parent != root
            or not candidate.is_dir()
            or not repository.is_dir()
        ):
            raise NativeDispatchError() from None
        top = _git_value(candidate, "rev-parse", "--show-toplevel")
        branch = _git_value(candidate, "branch", "--show-current")
        candidate_common = Path(
            _git_value(
                candidate, "rev-parse", "--path-format=absolute", "--git-common-dir"
            )
        ).resolve(strict=True)
        repository_common = Path(
            _git_value(
                repository, "rev-parse", "--path-format=absolute", "--git-common-dir"
            )
        ).resolve(strict=True)
        candidate_origin = _git_value(candidate, "remote", "get-url", "origin").rstrip(
            "/"
        )
        repository_origin = _git_value(
            repository, "remote", "get-url", "origin"
        ).rstrip("/")
    except Exception:  # noqa: BLE001 - fixed dispatch boundary masks git details
        raise NativeDispatchError() from None
    if (
        Path(top).resolve(strict=True) != candidate
        or branch != spec.branch
        or candidate_common != repository_common
        or not candidate_origin
        or candidate_origin != repository_origin
    ):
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


def dispatch(
    store: object,
    config: provider_routing.RoutingConfig,
    capabilities: provider_routing.RoutingCapabilityMatrix,
    request: provider_routing.RouteRequest,
    run_id: str,
    launcher: Callable[
        [provider_routing.AttemptSpec, LaunchContext], provider_routing.AttemptResult
    ],
    *,
    worktrees_root: str | Path | None = None,
    issue_number: int,
    site_key: str,
    skill_root: str | Path,
    repository_root: str | Path,
    issue_body: str | None = None,
    dry_run: bool = False,
    now: object = None,
    clock: Callable[[], object] | None = None,
) -> RoutedWork:
    """Resolve one worktree and route through an injected production launcher."""
    if not callable(launcher):
        raise NativeDispatchError() from None
    spec = BranchSpec(issue_number, branch_from_body(issue_body, issue_number))
    root = selected_worktrees_root(worktrees_root, repository_root)
    path = verified_worktree(root, spec, repository_root)
    context = LaunchContext("zcode", site_key, path, Path(skill_root))
    try:
        decision = (
            dry_route(store, config, capabilities, request, now=now)
            if dry_run
            else execute_route(
                store,
                config,
                capabilities,
                request,
                run_id,
                lambda attempt_spec: launcher(attempt_spec, context),
                now=now,
                clock=clock,
            )
        )
    except provider_routing.RoutingError:
        raise NativeDispatchError() from None
    return RoutedWork(decision, str(path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spawn.py")
    commands = parser.add_subparsers(dest="command", required=True)
    launch = commands.add_parser(
        "launch", description="Launch one worker in a verified ZCode git worktree."
    )
    launch.add_argument("issue", type=int)
    launch.add_argument("--branch", required=True)
    launch.add_argument(
        "--worktrees-root",
        type=Path,
        help=(
            "existing worktree parent; defaults to "
            "<user-home>\\mbw\\<short-project-key>"
        ),
    )
    launch.add_argument("--repository-root", type=Path, required=True)
    launch.add_argument("--site-key", required=True)
    for name in ("provider", "model", "api", "reasoning-effort", "service-tier"):
        launch.add_argument(f"--{name}")
    launch.add_argument("--from-config", action="store_true")
    launch.add_argument(
        "--project-root", type=Path,
        help="deprecated compatibility option; global configuration is always used",
    )
    launch.add_argument("--task-json", required=True)
    launch.add_argument(
        "--worker-argv-json",
        help=(
            "JSON string array for a custom worker command. Defaults to "
            "MB_DISPATCH_WORKER_ARGV_JSON, then the bundled ZCode app-server "
            "bridge. The worker's "
            "last stdout line must be JSON containing session_id, result and the "
            "five requested provider fields."
        ),
    )
    args = parser.parse_args(argv)
    try:
        task, role = _task_input(args.task_json)
        spec = BranchSpec(args.issue, args.branch)
        root = selected_worktrees_root(args.worktrees_root, args.repository_root)
        cwd = verified_worktree(root, spec, args.repository_root)
        names = ("provider", "model", "api", "reasoning_effort", "service_tier")
        safe_names = ("provider", "model", "reasoning_effort", "service_tier")
        explicit = {name: getattr(args, name) for name in names}
        config, _source = dispatch_config.load()
        if args.from_config:
            if any(explicit.values()):
                raise NativeDispatchError()
            candidates = dispatch_config.resolve(config, role)
            if not candidates:
                raise NativeDispatchError()
            selected = candidates[0]
            expected = {name: selected[name] for name in safe_names}
        else:
            if any(value is None for value in explicit.values()):
                raise NativeDispatchError()
            expected = explicit
        safe_route = {name: expected[name] for name in safe_names}
        raw = (
            args.worker_argv_json
            if args.worker_argv_json is not None
            else os.environ.get("MB_DISPATCH_WORKER_ARGV_JSON")
        )
        using_default_bridge = raw is None
        if using_default_bridge:
            bridge = Path(__file__).with_name("zcode_worker_bridge.py")
            if not bridge.is_file():
                raise WorkerCommandError()
            worker_argv = [sys.executable, str(bridge)]
        else:
            try:
                worker_argv = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                raise WorkerCommandError() from None
            if (
                not isinstance(worker_argv, list)
                or not worker_argv
                or any(not isinstance(item, str) or not item for item in worker_argv)
            ):
                raise WorkerCommandError()
        worker_input = json.dumps(
            {
                "task": task,
                "role_prompt": "\n\n".join(
                    part
                    for part in (
                        dispatch_config.resolve_prompt(config, role),
                        WORKER_OUTPUT_FORMAT_HINT
                        if role in {"worker", "complex"}
                        else "",
                    )
                    if part
                ),
                "route": safe_route,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        completed = subprocess.run(
            tuple(worker_argv),
            cwd=cwd,
            # Bytes on purpose: decode with "replace" below so a stray non-UTF-8
            # byte from a worker report never aborts an otherwise finished launch.
            capture_output=True,
            check=False,
            timeout=3600,
            env=_worker_env(
                worker_input,
                default_bridge=using_default_bridge,
                site_key=args.site_key,
            ),
        )
        stdout_text = _decode_stream(completed.stdout)
        stderr_text = _decode_stream(completed.stderr)
        reported = _safe_reported(stdout_text)
        session_id = reported.get("session_id")
        route_mismatch = any(
            reported.get(name) != expected[name] for name in safe_names
        ) or (
            not using_default_bridge
            and "api" in expected
            and reported.get("api") != expected["api"]
        )
        if (
            completed.returncode != 0
            or not isinstance(session_id, str)
            or not session_id
            or route_mismatch
        ):
            if completed.returncode != 0:
                stage = "worker-exit"
            elif not isinstance(session_id, str) or not session_id:
                stage = "worker-receipt"
            elif route_mismatch:
                stage = "route-mismatch"
            else:
                stage = "worker-receipt"
            summary = None
            if using_default_bridge:
                safe_error = stderr_text.strip()
                if safe_error.startswith(BRIDGE_ERROR_PREFIX):
                    summary = safe_error.splitlines()[0]
                    print(summary, file=sys.stderr)
                    if isinstance(session_id, str) and session_id:
                        _print_reconciliation(
                            issue=args.issue,
                            role=role,
                            worktree=cwd,
                            session_id=session_id,
                            stage=stage,
                            summary=summary,
                        )
                    return 2
            if isinstance(session_id, str) and session_id:
                print(NATIVE_ERROR, file=sys.stderr)
                _print_reconciliation(
                    issue=args.issue,
                    role=role,
                    worktree=cwd,
                    session_id=session_id,
                    stage=stage,
                    summary=summary,
                )
                return 2
            raise NativeDispatchError()
        try:
            result = _result(reported)
        except NativeDispatchError:
            # Worker produced a session but no usable business receipt (#97).
            print(NATIVE_ERROR, file=sys.stderr)
            _print_reconciliation(
                issue=args.issue,
                role=role,
                worktree=cwd,
                session_id=session_id,
                stage="worker-receipt",
            )
            return 2
        print(
            json.dumps(
                {
                    "action": "spawn",
                    "issue": args.issue,
                    "worktree": str(cwd),
                    "role": role,
                    "session_id": reported["session_id"],
                    "actual": safe_route,
                    "result": result,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 0
    except WorktreePathError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except WorkerCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - CLI boundary emits one fixed error
        print(NATIVE_ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
