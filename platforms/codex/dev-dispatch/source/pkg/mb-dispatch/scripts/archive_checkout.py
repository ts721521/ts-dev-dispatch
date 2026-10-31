"""Bounded-memory branch export and fail-closed frozen-evidence selection."""
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import time

PATTERN = "experiments/*/output/asm/*.json"
FROZEN = re.compile(r"experiments/[^/]+/output/asm/[^/]+\.json\Z")


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          check=True, timeout=1800).stdout.decode("utf-8", errors="strict")


def _keep_referenced_fixtures(anchor, ref, candidates):
    """Frozen files whose basename appears verbatim under tests/ stay in the
    export: they are gate fixtures, not disposable dumps. The first trim pass
    dropped asm_manifest/canonical fixtures and cost gate 4c five frozen-input
    errors (2026-10-30 extract repro). Literal basename scan; any scan failure
    keeps the file — fail-closed toward the full export, never toward a hole."""
    kept = set()
    for path in candidates:
        base = path.rsplit("/", 1)[-1]
        if not base:
            continue
        try:
            probe = subprocess.run(
                ["git", "-C", str(anchor), "grep", "-I", "-q", base, ref, "--", "tests"],
                capture_output=True, timeout=300, check=False)
        except (subprocess.SubprocessError, OSError):
            kept.add(path)
            continue
        if probe.returncode == 0:
            kept.add(path)
    return kept


def selection(anchor, ref):
    """Missing ancestry or any change (including rename/delete) forbids trimming.

    Trimming is opt-in (MB_ARCHIVE_TRIM=1): frozen asm dumps double as gate
    fixtures referenced indirectly through manifests (inputs.json files maps),
    so a static keep-list cannot be exhaustive - the 2026-10-30/31 accepts lost
    four frozen-input tests even with referenced files retained. Default is the
    full export; the 1800s streaming budget covers it."""
    result = {"policy": PATTERN, "excluded_paths": [], "fallback": True,
              "reason": "trim disabled by default; set MB_ARCHIVE_TRIM=1 to opt in"}
    if os.environ.get("MB_ARCHIVE_TRIM") != "1":
        return result
    try:
        base = git(anchor, "merge-base", "origin/main", ref).strip()
        changed = git(anchor, "diff", "--no-renames", "--name-only", "-z", base, ref, "--")
        affected = [p for p in changed.split("\0") if FROZEN.fullmatch(p)]
        result.update(base=base, changed_excluded_paths=affected)
        if affected:
            result["reason"] = "excluded evidence changed"
        else:
            paths = git(anchor, "ls-tree", "-r", "--name-only", "-z", ref).split("\0")
            frozen = [p for p in paths if FROZEN.fullmatch(p)]
            kept = _keep_referenced_fixtures(anchor, ref, frozen)
            result.update(excluded_paths=[p for p in frozen if p not in kept],
                          kept_fixtures=sorted(kept),
                          fallback=False, reason="excluded evidence unchanged")
    except (subprocess.SubprocessError, OSError, UnicodeError):
        pass  # Full export remains mandatory; failures of the export itself propagate.
    return result


def export(anchor, ref, dest, validate):
    report = selection(anchor, ref)
    timeout = float(os.environ.get("MB_ARCHIVE_TIMEOUT", "1800"))
    if not 0 < timeout < float("inf"):
        raise ValueError("MB_ARCHIVE_TIMEOUT must be finite and positive")
    args = ["git", "-C", str(anchor), "-c", "core.autocrlf=false",
            "archive", "--format=tar", ref]
    if report["excluded_paths"]:
        args += ["--", "."]
        args += [f":(top,exclude){p}" for p in report["excluded_paths"]]
    # A real file descriptor is the stdout sink, never PIPE/BytesIO or .stdout.
    with tempfile.NamedTemporaryFile(prefix=".mb-archive-", suffix=".tar", dir=dest, delete=False) as tmp:
        archive = Path(tmp.name)
    start = time.monotonic()
    try:
        try:
            with archive.open("wb") as sink:
                subprocess.run(args, stdout=sink, stderr=subprocess.PIPE,
                               timeout=timeout, check=True)
        finally:
            report.update(archive_seconds=round(time.monotonic() - start, 3),
                          archive_bytes=archive.stat().st_size if archive.exists() else 0,
                          archive_timeout=timeout)
            print("archive: " + json.dumps(report, ensure_ascii=True), flush=True)
        with tarfile.open(archive, "r:") as tf:
            members = validate(tf, dest)
            for member in members:
                tf.extract(member, dest)
            report["checkout_bytes"] = sum(m.size for m in members if m.isfile())
    finally:
        archive.unlink(missing_ok=True)
    return report


def sparse_prepare(dest, report):
    """Configure only a disposable --no-checkout clone before its first checkout."""
    if not report["excluded_paths"]:
        return
    git(dest, "config", "core.sparseCheckout", "true")
    git(dest, "config", "core.sparseCheckoutCone", "false")
    info = dest / ".git/info"
    info.mkdir(parents=True, exist_ok=True)
    # gitignore patterns also match directory names; only omit the exact files
    # selected from the pinned tree, never a wildcard *.json directory.
    patterns = ["/*"]
    for path in report["excluded_paths"]:
        if "\n" in path or "\r" in path:
            raise ValueError("cannot represent excluded path in sparse patterns")
        escaped = re.sub(r"([\\*?\[\] !#])", r"\\\1", path)
        patterns.append("!/" + escaped)
    (info / "sparse-checkout").write_text("\n".join(patterns) + "\n", encoding="utf-8")


def checkout_size(dest):
    # Working-tree bytes, including attribute conversion; never count .git objects.
    total = 0
    for root, dirs, files in os.walk(dest):
        if Path(root) == dest and ".git" in dirs:
            dirs.remove(".git")
        total += sum((Path(root) / name).stat().st_size for name in files)
    return total


def describe(report):
    return "归档/检出：" + json.dumps(report, ensure_ascii=False, sort_keys=True)
