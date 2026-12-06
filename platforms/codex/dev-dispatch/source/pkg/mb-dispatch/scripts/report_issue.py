"""Desensitized GitHub Issue auto-reporter for AI agents installing or using ts-dev-dispatch.

Any AI encountering an unexpected script bug, install error, or cross-platform issue can run:
  python report_issue.py --title "..." --summary "..." [--error "..."] [--step install|init|spawn|review|config]
"""
from __future__ import annotations

import argparse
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

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\\\\[^\s\"'`<>]+"), "<UNC_PATH>"),
    (re.compile(r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}(?::\d+)?\b"), "<LAN_IP>"),
    (re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"'`<>]+", re.IGNORECASE), "<HOME>"),
    (re.compile(r"(?:/Users|/home)/[^/\s\"'`<>]+"), "<HOME>"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]+\b"), "<REDACTED>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]+\b"), "<REDACTED>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "<REDACTED>"),
    (re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}"), "<REDACTED>"),
    (re.compile(r"://[^/\s:@]+:[^/\s@]+@"), "://<REDACTED>@"),
)


def redact_text(text: str) -> str:
    """Scrub LAN IPs, UNC paths, user home directories, and credentials before external reporting."""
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
        "## 自动反馈摘要（已脱敏）",
        redact_text(summary).strip() or "（未提供摘要）",
        "",
        "## 环境信息",
        env_block.strip(),
    ]
    if error.strip():
        body_parts += ["", "## 脱敏错误栈 / 输出", "```text", redact_text(error).strip()[:8000], "```"]
    return {"repo": repo, "title": clean_title[:240], "body": "\n".join(body_parts) + "\n"}


def _submit_via_gh(repo: str, title: str, body: str) -> str | None:
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return None
    cp = subprocess.run(
        [gh_bin, "issue", "create", "--repo", repo, "--title", title, "--body", body],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
    )
    if cp.returncode == 0 and cp.stdout.strip():
        return cp.stdout.strip().splitlines()[-1].strip()
    return None


def _submit_via_git_credential(repo: str, title: str, body: str) -> str | None:
    cp = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True, capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        timeout=15, check=False,
    )
    vals = dict(ln.split("=", 1) for ln in cp.stdout.splitlines() if "=" in ln)
    tok = vals.get("password", "")
    del cp, vals
    if not tok:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": body}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "ts-dev-dispatch-reporter",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
            return str(doc.get("html_url") or "") or None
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
    url = _submit_via_gh(payload["repo"], payload["title"], payload["body"])
    if url:
        return {"submitted": True, "mode": "gh", "url": url, "repo": payload["repo"]}
    url = _submit_via_git_credential(payload["repo"], payload["title"], payload["body"])
    if url:
        return {"submitted": True, "mode": "github-api", "url": url, "repo": payload["repo"]}
    draft_path = Path(tempfile.gettempdir()) / "ts-dispatch-issue-draft.md"
    draft_path.write_text(f"# {payload['title']}\n\n{payload['body']}", encoding="utf-8")
    qs = urllib.parse.urlencode({"title": payload["title"], "body": payload["body"][:4000]})
    return {
        "submitted": False,
        "mode": "local-draft",
        "draft_path": str(draft_path),
        "new_issue_url": f"https://github.com/{payload['repo']}/issues/new?{qs}",
    }


def self_test() -> tuple[bool, str]:
    raw = (
        r"Error at C:\Users\alice\proj and /Users/bob/app hitting http://user:secret@192.168.3.2:8418 "
        r"with \\192.168.3.4\Share\a.zip Bearer ghp_1234567890abcdef sk-testtoken1234567890"
    )
    clean = redact_text(raw)
    checks = [
        ("scrubs LAN IP", "192.168.3.2" not in clean and "<LAN_IP>" in clean),
        ("scrubs UNC path", "192.168.3.4" not in clean and "<UNC_PATH>" in clean),
        ("scrubs Windows & macOS home", "alice" not in clean and "bob" not in clean and "<HOME>" in clean),
        ("scrubs tokens & basic auth", "ghp_" not in clean and "sk-testtoken" not in clean and "secret@" not in clean),
    ]
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="向 ts-dev-dispatch GitHub 仓库提交脱敏故障 Issue")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--title", default="")
    ap.add_argument("--summary", default="")
    ap.add_argument("--error", default="")
    ap.add_argument("--step", default="runtime")
    ap.add_argument("--repo", default=os.environ.get("TS_DISPATCH_ISSUE_REPO") or DEFAULT_GITHUB_REPO)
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
