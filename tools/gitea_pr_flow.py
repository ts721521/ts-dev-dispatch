"""Create, verify, auto-merge, protect, inspect, and clean Gitea PR branches.

Any authenticated AI may run this tool. The commit status records test evidence for
the exact pushed head; it does not identify or privilege a particular task/thread.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from gitea_governance import API, ROOT

LOCAL_STATUS_CONTEXT = "local/full-suite"
ACTIONS_STATUS_CONTEXT = "PR verify / portable (pull_request)"
if not __debug__:
    raise RuntimeError("Optimized Python is unsupported: PR safety checks must remain enabled")


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=ROOT, text=True, capture_output=True, check=check
    )


def git_at(
    worktree: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(worktree), *args],
        text=True,
        capture_output=True,
        check=check,
    )


def parse_worktrees(raw: str) -> list[dict[str, str | bool]]:
    records: list[dict[str, str | bool]] = []
    current: dict[str, str | bool] = {}
    for line in [*raw.splitlines(), ""]:
        if not line:
            if current:
                records.append(current)
                current = {}
            continue
        key, separator, value = line.partition(" ")
        current[key] = value if separator else True
    return records


def same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))


def common_git_dir(worktree: Path) -> Path:
    result = git_at(
        worktree,
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
    )
    return Path(result.stdout.strip()).resolve()


def validate_branch_name(branch: str, base: str = "main") -> None:
    assert base == "main", "pull requests must target protected main"
    assert branch.startswith("codex/") and branch != "codex/", "head must be a codex/* branch"
    assert branch != base, "head and base branches must differ"
    assert ".." not in branch and not branch.endswith("/"), "unsafe branch name"


def require_ready_head(head: str, base: str) -> str:
    validate_branch_name(head, base)
    assert git("status", "--porcelain").stdout == "", "working tree must be clean"
    assert git("branch", "--show-current").stdout.strip() == head, "HEAD is not the requested branch"
    git("fetch", "origin", base, head)
    local_sha = git("rev-parse", "HEAD").stdout.strip()
    remote_sha = git("rev-parse", f"origin/{head}").stdout.strip()
    assert local_sha == remote_sha, "local HEAD differs from the pushed branch"
    ancestor = git("merge-base", "--is-ancestor", f"origin/{base}", "HEAD", check=False)
    assert ancestor.returncode == 0, f"{head} must contain the current origin/{base}"
    return local_sha


def status_payload(state: str, description: str) -> dict[str, str]:
    assert state in {"pending", "success", "failure"}, "unsupported local status state"
    return {"context": LOCAL_STATUS_CONTEXT, "description": description, "state": state}


def merge_payload(head_sha: str, method: str = "merge") -> dict[str, object]:
    return {
        "delete_branch_after_merge": True,
        "do": method,
        "head_commit_id": head_sha,
        "merge_when_checks_succeed": True,
    }


def protection_payload() -> dict[str, object]:
    return {
        "block_admin_merge_override": True,
        "block_on_outdated_branch": True,
        "block_on_rejected_reviews": True,
        "dismiss_stale_approvals": True,
        "enable_approvals_whitelist": False,
        "enable_bypass_allowlist": False,
        "enable_force_push": False,
        "enable_merge_whitelist": False,
        "enable_push": False,
        "enable_push_whitelist": False,
        "enable_status_check": True,
        "required_approvals": 0,
        "rule_name": "main",
        "status_check_contexts": [LOCAL_STATUS_CONTEXT, ACTIONS_STATUS_CONTEXT],
    }


def post_status(api: API, sha: str, state: str, description: str) -> dict:
    return api.documented_write(
        "POST",
        api.repo_path + "/statuses/" + quote(sha, safe=""),
        "/repos/{owner}/{repo}/statuses/{sha}",
        "CreateStatusOption",
        status_payload(state, description),
    )


def preferred_local_python() -> str:
    if os.name == "nt":
        for raw in (
            r"E:\MBStage\_cache\pyinstaller-venv\Scripts\python.exe",
            r"C:\MBStage\_cache\pyinstaller-venv\Scripts\python.exe",
        ):
            candidate = Path(raw)
            if candidate.is_file():
                return str(candidate)
    return sys.executable


def preferred_ruff() -> str:
    found = shutil.which("ruff")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / ("ruff.exe" if os.name == "nt" else "ruff")
    return str(local) if local.is_file() else "ruff"


def run_local_checks(base: str) -> None:
    commands = [
        [
            preferred_local_python(),
            "-B",
            "tools/portable_ci.py",
            "--base",
            f"origin/{base}",
            "--all-tests",
            "--quiet",
            "--timings",
        ],
        [
            preferred_ruff(),
            "check",
            "src",
            "tools",
            "tests",
            "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts",
        ],
    ]
    for command in commands:
        subprocess.run(command, cwd=ROOT, check=True)


def find_open_pr(api: API, head: str, base: str) -> dict | None:
    for pull in api.pages(api.repo_path + "/pulls?state=open&base_branch=" + quote(base, safe="")):
        if pull["head"]["ref"] == head and pull["base"]["ref"] == base:
            return pull
    return None


def create_or_reuse_pr(api: API, head: str, base: str, title: str, body: str) -> dict:
    existing = find_open_pr(api, head, base)
    if existing:
        return existing
    return api.documented_write(
        "POST",
        api.repo_path + "/pulls",
        "/repos/{owner}/{repo}/pulls",
        "CreatePullRequestOption",
        {
            "allow_maintainer_edit": True,
            "base": base,
            "body": body,
            "head": head,
            "title": title,
        },
    )


def active_main_protection(api: API) -> dict | None:
    protections = api.call("GET", api.repo_path + "/branch_protections") or []
    expected = protection_payload()
    for item in protections:
        if all(
            set(item.get(key, [])) == set(value)
            if key == "status_check_contexts"
            else item.get(key) == value
            for key, value in expected.items()
        ):
            return item
    return None


def submit(api: API, head: str, base: str, title: str, body_file: Path, method: str) -> None:
    assert body_file.is_file(), "PR body file does not exist"
    head_sha = require_ready_head(head, base)
    post_status(api, head_sha, "pending", "local exact-head verification is running")
    try:
        run_local_checks(base)
    except (AssertionError, subprocess.CalledProcessError):
        post_status(api, head_sha, "failure", "local exact-head verification failed")
        raise
    post_status(api, head_sha, "success", "full local suite passed on the exact pushed head")
    pull = create_or_reuse_pr(api, head, base, title, body_file.read_text(encoding="utf-8"))
    protection = active_main_protection(api)
    if protection is None:
        print(
            json.dumps(
                {
                    "auto_merge": "not-scheduled: main protection must require local/full-suite and an observed Actions context",
                    "head": head,
                    "head_sha": head_sha,
                    "pr": pull["number"],
                    "url": pull["html_url"],
                },
                ensure_ascii=False,
            )
        )
        return
    current = api.call("GET", api.repo_path + f"/pulls/{pull['number']}")
    assert current["state"] == "open" and not current.get("merged"), "PR is no longer open"
    assert current["base"]["ref"] == base, "PR base changed"
    assert current["head"]["ref"] == head and current["head"]["sha"] == head_sha, "PR head changed"
    api.documented_write(
        "POST",
        api.repo_path + f"/pulls/{pull['number']}/merge",
        "/repos/{owner}/{repo}/pulls/{index}/merge",
        "MergePullRequestOption",
        merge_payload(head_sha, method),
    )
    print(
        json.dumps(
            {
                "auto_merge": "scheduled",
                "delete_branch_after_merge": True,
                "head": head,
                "head_sha": head_sha,
                "pr": pull["number"],
                "url": pull["html_url"],
            },
            ensure_ascii=False,
        )
    )


def latest_statuses(api: API, sha: str) -> dict[str, dict]:
    assert re.fullmatch(r"[0-9a-f]{40}", sha), "head SHA must be a full lowercase SHA-1"
    statuses = api.call(
        "GET",
        api.repo_path
        + "/statuses/"
        + quote(sha, safe="")
        + "?sort=recentupdate&limit=50",
    ) or []
    latest = {}
    for status in sorted(
        statuses,
        key=lambda item: (item.get("updated_at", ""), item.get("id", 0)),
        reverse=True,
    ):
        latest.setdefault(status["context"], status)
    return latest


def protect(api: API, head_sha: str) -> None:
    statuses = latest_statuses(api, head_sha)
    action_status = statuses.get(ACTIONS_STATUS_CONTEXT)
    assert action_status is not None, "the exact head has not produced the observed Actions context"
    assert action_status["status"] == "success", "the observed Actions context is not successful"
    assert "/actions/runs/" in action_status.get("target_url", ""), "status is not backed by a Gitea Actions run"
    payload = protection_payload()
    protections = api.call("GET", api.repo_path + "/branch_protections") or []
    existing = next((item for item in protections if item["rule_name"] == "main"), None)
    if existing:
        update = dict(payload)
        update.pop("rule_name")
        result = api.documented_write(
            "PATCH",
            api.repo_path + "/branch_protections/main",
            "/repos/{owner}/{repo}/branch_protections/{name}",
            "EditBranchProtectionOption",
            update,
        )
    else:
        result = api.documented_write(
            "POST",
            api.repo_path + "/branch_protections",
            "/repos/{owner}/{repo}/branch_protections",
            "CreateBranchProtectionOption",
            payload,
        )
    print(json.dumps({"protection": result}, ensure_ascii=False))


def inspect(api: API, head_sha: str | None = None) -> None:
    pulls = api.pages(api.repo_path + "/pulls?state=all")
    protections = api.call("GET", api.repo_path + "/branch_protections") or []
    branches = api.pages(api.repo_path + "/branches")
    print(
        json.dumps(
            {
                "branches": [item["name"] for item in branches],
                "protections": protections,
                "statuses": None if head_sha is None else latest_statuses(api, head_sha),
                "workflow_runs": (api.call("GET", api.repo_path + "/actions/runs") or {}).get("workflow_runs", [])[:10],
                "pulls": [
                    {
                        "head": item["head"]["ref"],
                        "merged": item.get("merged"),
                        "number": item["number"],
                        "state": item["state"],
                        "url": item["html_url"],
                    }
                    for item in pulls
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cleanup(api: API, branches: list[str]) -> None:
    git("fetch", "origin", "--prune")
    open_heads = {
        pull["head"]["ref"] for pull in api.pages(api.repo_path + "/pulls?state=open")
    }
    deleted = []
    for branch in branches:
        validate_branch_name(branch)
        assert branch not in open_heads, f"open PR still uses {branch}"
        remote = f"origin/{branch}"
        assert git("show-ref", "--verify", "--quiet", f"refs/remotes/{remote}", check=False).returncode == 0, f"missing {remote}"
        remote_sha = git("rev-parse", remote).stdout.strip()
        if git("merge-base", "--is-ancestor", remote, "origin/main", check=False).returncode:
            merges = git("rev-list", "--merges", f"origin/main..{remote}").stdout.splitlines()
            assert not merges, f"unmerged merge commits remain on {branch}"
            cherry = git("cherry", "origin/main", remote).stdout.splitlines()
            assert not [line for line in cherry if line.startswith("+")], f"unmerged commits remain on {branch}"
        git(
            "push",
            f"--force-with-lease=refs/heads/{branch}:{remote_sha}",
            "origin",
            f":refs/heads/{branch}",
        )
        deleted.append(branch)
    print(json.dumps({"deleted": deleted}, ensure_ascii=False))


def prune_local_worktrees(api: API) -> None:
    assert git("status", "--porcelain").stdout == "", "primary worktree must be clean"
    assert (
        git("branch", "--show-current").stdout.strip() == "main"
    ), "run worktree cleanup from the primary main checkout"
    git("fetch", "origin", "main", "--prune")
    root = ROOT.resolve()
    root_common = common_git_dir(root)
    open_heads = {
        pull["head"]["ref"] for pull in api.pages(api.repo_path + "/pulls?state=open")
    }
    removed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    records = parse_worktrees(git("worktree", "list", "--porcelain").stdout)
    for record in records:
        raw_path = record.get("worktree")
        if not isinstance(raw_path, str):
            continue
        path = Path(raw_path).resolve()
        if same_path(path, root):
            continue
        branch_ref = record.get("branch")
        if not isinstance(branch_ref, str) or not branch_ref.startswith(
            "refs/heads/codex/"
        ):
            skipped.append({"path": str(path), "reason": "not a codex/* worktree"})
            continue
        branch = branch_ref.removeprefix("refs/heads/")
        head = record.get("HEAD")
        assert isinstance(head, str) and re.fullmatch(
            r"[0-9a-f]{40}", head
        ), "worktree HEAD must be a full lowercase SHA-1"
        if record.get("locked"):
            skipped.append({"branch": branch, "path": str(path), "reason": "locked"})
            continue
        if branch in open_heads:
            skipped.append({"branch": branch, "path": str(path), "reason": "open PR"})
            continue
        if not same_path(common_git_dir(path), root_common):
            skipped.append(
                {"branch": branch, "path": str(path), "reason": "different repository"}
            )
            continue
        if git_at(path, "status", "--porcelain").stdout:
            skipped.append({"branch": branch, "path": str(path), "reason": "dirty"})
            continue
        if git_at(path, "rev-parse", "HEAD").stdout.strip() != head:
            skipped.append({"branch": branch, "path": str(path), "reason": "HEAD changed"})
            continue
        if git("merge-base", "--is-ancestor", head, "origin/main", check=False).returncode:
            skipped.append({"branch": branch, "path": str(path), "reason": "not merged"})
            continue
        # Re-read immediately before removal so a concurrent edit or checkout fails closed.
        assert git_at(path, "status", "--porcelain").stdout == "", "worktree became dirty"
        assert git_at(path, "rev-parse", "HEAD").stdout.strip() == head, "worktree HEAD changed"
        git("worktree", "remove", str(path))
        deleted = git("update-ref", "-d", branch_ref, head, check=False)
        assert deleted.returncode == 0, f"local branch changed while removing {branch}"
        removed.append({"branch": branch, "head": head, "path": str(path)})
    git("worktree", "prune", "--verbose")
    print(json.dumps({"removed": removed, "skipped": skipped}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect_parser = sub.add_parser("inspect")
    inspect_parser.add_argument("--head-sha")
    protect_parser = sub.add_parser("protect")
    protect_parser.add_argument("--head-sha", required=True)
    submit_parser = sub.add_parser("submit")
    submit_parser.add_argument("--base", default="main")
    submit_parser.add_argument("--body-file", type=Path, required=True)
    submit_parser.add_argument("--head", required=True)
    submit_parser.add_argument("--merge-method", default="merge", choices=("merge", "rebase", "rebase-merge", "squash", "fast-forward-only"))
    submit_parser.add_argument("--title", required=True)
    cleanup_parser = sub.add_parser("cleanup")
    cleanup_parser.add_argument("branches", nargs="+")
    sub.add_parser("prune-worktrees")
    args = parser.parse_args()
    api = API()
    if args.command == "inspect":
        inspect(api, args.head_sha)
    elif args.command == "protect":
        protect(api, args.head_sha)
    elif args.command == "cleanup":
        cleanup(api, args.branches)
    elif args.command == "prune-worktrees":
        prune_local_worktrees(api)
    else:
        submit(api, args.head, args.base, args.title, args.body_file, args.merge_method)


if __name__ == "__main__":
    main()
