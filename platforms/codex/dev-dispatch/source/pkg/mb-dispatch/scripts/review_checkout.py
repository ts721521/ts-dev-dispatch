"""Resolve and freeze a source target independently of the issue/comment repo."""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit


def resolve_target(body: str, branch: str, anchor: Path, repo: str,
                   repo_override: str | None = None,
                   branch_override: str | None = None) -> dict:
    section = re.search(
        r"(?ms)^#{1,6}[^\n]*审查目标重绑定[^\n]*\n(.*?)(?=^#{1,6}\s|\Z)", body,
    )
    base_ref = None
    if section and not (repo_override and branch_override):
        text = section.group(1)
        local = re.search(r"本地\s*`([^`\n]+)`", text)
        slug = re.search(r"仓库[：:]\s*`([^`\n]+)`", text)
        selected = re.search(r"分支[：:]\s*`([^`\n]+)`", text)
        if not repo_override and not (local and slug):
            raise RuntimeError("审查目标重绑定缺少仓库及本地路径；请显式指定 --repo")
        if not branch_override and not selected:
            raise RuntimeError("审查目标重绑定缺少分支；请显式指定 --branch")
        if local and slug and not repo_override:
            anchor, repo = Path(local.group(1)), slug.group(1)
        if selected:
            branch = selected.group(1)
        incremental = re.search(r"本单增量区间\s*`([^`\s]+)\.\.([^`\s]+)`", text)
        if incremental:
            # The card's old right endpoint is historical; every dispatch freezes
            # the current remote tip while retaining the declared issue baseline.
            base_ref = incremental.group(1)
    if repo_override:
        anchor, repo = Path(repo_override), ""
    if branch_override:
        branch = branch_override
    return {"repo_path": str(anchor), "repo": repo, "branch": branch, "base_ref": base_ref}


def _git(root: Path, *args: str, raw: bool = False):
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True, timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Do not echo a remote URL which may contain credentials.
        raise RuntimeError(f"审查 Git {args[0]} 失败（{root}）；拒绝使用旧引用或空指纹") from exc
    return result.stdout if raw else result.stdout.decode("utf-8", errors="replace").strip()


def _commit(root: Path, ref: str) -> str:
    if not ref or ref.startswith("-"):
        raise RuntimeError("非法审查 revision")
    return _git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def freeze_target(target: dict, rng: str | None = None, *, merged_lookup=None) -> dict:
    target = dict(target)
    anchor, branch = Path(target["repo_path"]).resolve(), target["branch"]
    _git(anchor, "check-ref-format", "--branch", branch)
    url = _git(anchor, "remote", "get-url", "origin")
    parsed = urlsplit(url) if "://" in url else None
    if parsed and (parsed.password or parsed.query or parsed.fragment):
        raise RuntimeError("审查 origin URL 不得内嵌密码或查询/片段参数")
    slug = (parsed.path.strip("/").removesuffix(".git")
            if parsed and parsed.scheme != "file" else "")
    if not parsed:
        scp = re.fullmatch(r"[^/\\:]+@[^/\\:]+:([^\s]+)", url)
        if scp:
            slug = scp.group(1).removesuffix(".git")
    if slug and target["repo"] and slug != target["repo"]:
        raise RuntimeError("审查目标仓库与本地 origin 不匹配")
    target["repo"] = slug or target["repo"] or url
    # Explicit refspecs update tracking refs even after force-push. A missing
    # remote head must fail here even when an old origin/<branch> remains.
    refs = list(dict.fromkeys(("main", branch)))
    _git(anchor, "fetch", "--no-tags", "origin", *(
        f"+refs/heads/{name}:refs/remotes/origin/{name}" for name in refs
    ))
    head = _commit(anchor, f"refs/remotes/origin/{branch}")
    if rng:
        match = re.fullmatch(r"([^\s]+?)(\.\.\.?)([^\s]+)", rng)
        if not match:
            raise RuntimeError("--rng 必须是 base..head 或 base...head")
        left, separator, right = match.groups()
        if _commit(anchor, right) != head:
            raise RuntimeError("--rng 右端不是本次远端分支 head；拒绝不同树与指纹")
        base = _commit(anchor, left)
        if separator == "...":
            base = _git(anchor, "merge-base", base, head)
    elif target.get("base_ref"):
        base = _commit(anchor, target["base_ref"])
        _git(anchor, "merge-base", "--is-ancestor", base, head)
    else:
        base = _git(anchor, "merge-base", "refs/remotes/origin/main", head)
        if base == head and merged_lookup:
            merged_base, _ = merged_lookup(branch, target["repo"])
            if merged_base:
                base = _commit(anchor, merged_base)
    frozen_range = f"{base}..{head}"
    patch = _git(anchor, "diff", frozen_range, raw=True)
    if not patch:
        raise RuntimeError("审查补丁为空；请核对目标仓库、分支和 --rng")
    stat = _git(anchor, "diff", frozen_range, "--stat")
    target.update({
        "repo_path": str(anchor), "repo_url": url, "base_sha": base, "head_sha": head,
        "diff_rng": frozen_range, "diff_sha256": hashlib.sha256(patch).hexdigest(),
        "diff_stat": stat.splitlines()[-1] if stat else "",
    })
    return target


def prepare_checkout(target: dict, review_root: Path) -> Path:
    workdir = review_root / target["branch"]
    if workdir.exists():
        if not (workdir / ".git").exists():
            raise RuntimeError(f"审查目录已存在但不是 Git checkout：{workdir}")
        if _git(workdir, "status", "--porcelain", "--untracked-files=all"):
            raise RuntimeError(f"审查目录有脏文件，拒绝覆盖：{workdir}")
        if _git(workdir, "remote", "get-url", "origin") != target["repo_url"]:
            raise RuntimeError(f"审查目录 origin 与目标仓库不同：{workdir}")
    else:
        review_root.mkdir(parents=True, exist_ok=True)
        _git(review_root, "clone", "--no-checkout", "--no-hardlinks",
             target["repo_path"], str(workdir))
        _git(workdir, "remote", "set-url", "origin", target["repo_url"])
    # Fetch from the frozen local anchor, not a newly moving remote tip. The
    # anchor already proved that this object was the requested remote head.
    _git(workdir, "fetch", "--no-tags", target["repo_path"],
         target["base_sha"], target["head_sha"])
    _git(workdir, "checkout", "--detach", "--no-overwrite-ignore", target["head_sha"])
    if _commit(workdir, "HEAD") != target["head_sha"]:
        raise RuntimeError("审查 checkout HEAD 与冻结提交不一致")
    if _git(workdir, "status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("审查 checkout 不干净，拒绝启动")
    return workdir
