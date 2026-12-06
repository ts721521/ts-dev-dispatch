"""Detailed Issue auto-reporter, removing secrets while preserving diagnostics.

Any AI encountering an unexpected script bug, install error, or cross-platform issue can run:
  python report_issue.py --title "..." --summary "..." [--error "..."] [--step install|init|spawn|review|config]
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_GITHUB_REPO = "ts721521/ts-dev-dispatch"
GITEA_BASE = "http://192.168.3.2:8418"
GITEA_REPO = "tianshuai/mb-dispatch-maintenance"
MAX_ERROR_CHARS = 48000

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]+\b"), "<REDACTED>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]+\b"), "<REDACTED>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]+\b"), "<REDACTED>"),
    (re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+"), "<REDACTED>"),
    (re.compile(r"://[^/\s@]+@"), "://<REDACTED>@"),
    (re.compile(
        r'''(?ix)(?<![\w])((?:["']?)(?:password|passwd|pwd|passphrase|username|user|account|login|'''
        r'''(?:[a-z]+[_-])*(?:token|secret)|(?:[a-z]+[_-])*api[_-]?key|密码|口令|账户|账号)'''
        r'''["']?\s*[:=：]\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;\}\]"'&]+)'''
    ), r"\1<REDACTED>"),
    (re.compile(
        r'''(?ix)(--(?:password|passwd|pwd|passphrase|username|user|account|token|secret|api[_-]?key)\s+)'''
        r'''(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s]+)'''
    ), r"\1<REDACTED>"),
    (re.compile(r"(?im)(\bauthorization[\"']?\s*[:=]\s*)[^\r\n]+"), r"\1<REDACTED>"),
)


def redact_text(text: str) -> str:
    """Remove explicit secrets; retain IPs, paths, hostnames and troubleshooting details."""
    out = str(text or "")
    for pat, repl in _REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _detect_skill_version() -> str:
    cur = Path(__file__).resolve()
    for anc in cur.parents:
        rel = anc / "RELEASE.json"
        if rel.is_file():
            try:
                doc = json.loads(rel.read_text(encoding="utf-8"))
                if isinstance(doc, dict) and doc.get("version"):
                    return str(doc["version"])
            except (OSError, ValueError):
                pass
            break
    return "unknown"


def build_issue_payload(
    *,
    title: str,
    summary: str,
    error: str = "",
    step: str = "runtime",
    repo: str = DEFAULT_GITHUB_REPO,
) -> dict[str, str]:
    clean_title = redact_text(title).strip()
    if not clean_title.startswith("["):
        clean_title = f"[auto-feedback/{step}] {clean_title}"
    env_block = (
        f"- **Skill Version**: `{_detect_skill_version()}`\n"
        f"- **OS**: `{platform.system()} {platform.release()} ({platform.machine()})`\n"
        f"- **Python**: `{platform.python_version()}`\n"
        f"- **Step**: `{step}`\n"
    )
    body_parts = [
        "## 详细反馈摘要",
        "仅去掉账户、密码、令牌等秘密，其余环境细节、路径与复现信息尽量保留。",
        redact_text(summary).strip() or "（未提供摘要）",
        "",
        "## 环境信息",
        env_block.strip(),
    ]
    if error.strip():
        output = redact_text(error).strip()
        if len(output) > MAX_ERROR_CHARS:
            half = MAX_ERROR_CHARS // 2
            output = output[:half] + "\n…（超出 48000 字符，省略中段，保留首尾）…\n" + output[-half:]
        body_parts += ["", "## 详细错误栈 / 输出（仅移除秘密）", "```text", output, "```"]
    return {"repo": repo, "title": redact_text(clean_title)[:240], "body": redact_text("\n".join(body_parts)) + "\n"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.URLError("Issue reporter refuses redirects")


def _gitea_reachable() -> bool:
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(f"{GITEA_BASE}/api/v1/version", timeout=2) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
            return isinstance(doc, dict) and bool(doc.get("version"))
    except (OSError, ValueError):
        return False


def _submit_via_gh(repo: str, title: str, body: str) -> str | None:
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return None
    try:
        cp = subprocess.run(
            [gh_bin, "issue", "create", "--repo", repo, "--title", title, "--body-file", "-"],
            input=body, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if cp.returncode == 0 and cp.stdout.strip():
        return cp.stdout.strip().splitlines()[-1].strip()
    return None


def _submit_via_git_credential(repo: str, title: str, body: str, *, gitea: bool = False) -> str | None:
    base = GITEA_BASE if gitea else "https://github.com"
    try:
        return _credential_issue_request(base, repo, title, body, gitea=gitea)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _credential_issue_request(base: str, repo: str, title: str, body: str, *, gitea: bool) -> str | None:
    cp = subprocess.run(
        ["git", "credential", "fill"],
        input=f"url={base}/{repo}.git\n\n",
        text=True, capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        timeout=15, check=False,
    )
    vals = dict(ln.split("=", 1) for ln in cp.stdout.splitlines() if "=" in ln)
    tok = vals.get("password", "") if cp.returncode == 0 else ""
    username = vals.get("username", "")
    del cp, vals
    if not tok or (gitea and not username):
        return None
    authorization = (
        "Basic " + base64.b64encode(f"{username}:{tok}".encode("utf-8")).decode("ascii")
        if gitea else f"Bearer {tok}"
    )
    req = urllib.request.Request(
        f"{GITEA_BASE}/api/v1/repos/{repo}/issues" if gitea else f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": body}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": authorization,
            "Accept": "application/json" if gitea else "application/vnd.github+json",
            "User-Agent": "ts-dev-dispatch-reporter",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=20) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
            if isinstance(doc, dict):
                return str(doc.get("html_url") or "") or None
            return None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def submit_issue(
    *,
    title: str,
    summary: str,
    error: str = "",
    step: str = "runtime",
    repo: str = DEFAULT_GITHUB_REPO,
    dry_run: bool = False,
) -> dict[str, object]:
    payload = build_issue_payload(title=title, summary=summary, error=error, step=step, repo=repo)
    if dry_run:
        return {"submitted": False, "mode": "dry-run", **payload}
    if _gitea_reachable():
        url = _submit_via_git_credential(GITEA_REPO, payload["title"], payload["body"], gitea=True)
        if url:
            return {"submitted": True, "mode": "gitea-api", "url": url, "repo": GITEA_REPO}
    url = _submit_via_gh(payload["repo"], payload["title"], payload["body"])
    if url:
        return {"submitted": True, "mode": "gh", "url": url, "repo": payload["repo"]}
    url = _submit_via_git_credential(payload["repo"], payload["title"], payload["body"])
    if url:
        return {"submitted": True, "mode": "github-api", "url": url, "repo": payload["repo"]}
    with tempfile.NamedTemporaryFile(mode="w", prefix="ts-dispatch-issue-", suffix=".md", encoding="utf-8", delete=False) as draft:
        draft.write(f"# {payload['title']}\n\n{payload['body']}")
        draft_path = Path(draft.name)
    qs = urllib.parse.urlencode({"title": payload["title"], "body": payload["body"][:4000]})
    return {
        "submitted": False,
        "mode": "local-draft",
        "draft_path": str(draft_path),
        "repo": repo,
        "new_issue_url": f"https://github.com/{repo}/issues/new?{qs}",
    }


def self_test() -> tuple[bool, str]:
    raw = (
        r"Error at C:\Users\alice\proj and /Users/bob/app hitting http://user:secret@192.168.3.2:8418 "
        r"with \\192.168.3.4\Share\a.zip Bearer ghp_1234567890abcdef sk-testtoken1234567890"
    )
    clean = redact_text(raw)
    checks = [
        ("preserves LAN IP and port", "192.168.3.2:8418" in clean),
        ("preserves UNC path", r"\\192.168.3.4\Share\a.zip" in clean),
        ("preserves Windows & macOS home", r"C:\Users\alice\proj" in clean and "/Users/bob/app" in clean),
        ("scrubs tokens & basic auth", "ghp_" not in clean and "sk-testtoken" not in clean and "secret@" not in clean),
        ("scrubs named secrets", redact_text('password="example secret" account=alice') == "password=<REDACTED> account=<REDACTED>"),
    ]
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="自动选择局域网 Gitea 或 GitHub 提交详细故障 Issue（仅去掉秘密）")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--title", default="")
    ap.add_argument("--summary", default="")
    ap.add_argument("--error", default="")
    ap.add_argument("--step", default="runtime")
    ap.add_argument("--repo", default=os.environ.get("TS_DISPATCH_ISSUE_REPO") or DEFAULT_GITHUB_REPO,
                    help="GitHub 回退仓库；局域网可达时优先使用 Gitea 维护仓")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        ok, rep = self_test()
        print(rep)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if not args.title.strip():
        ap.error("--title is required unless --self-test is used")
    res = submit_issue(
        title=args.title, summary=args.summary, error=args.error,
        step=args.step, repo=args.repo, dry_run=args.dry_run,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
