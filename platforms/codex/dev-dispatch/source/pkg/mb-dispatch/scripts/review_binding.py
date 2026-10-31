"""Recompute E2 with a report's own frozen baseline and today's branch head."""
import hashlib
import json
import re
import subprocess

SHA = re.compile(r"diff-sha256:\s*`?([0-9a-f]{64})(?![0-9a-f])")
BASE = re.compile(r"(?m)^\s*base_ref:\s*`?([^`\s]+)`?\s*$")
RANGE = re.compile(r"(?m)^\s*diff_rng:\s*`?([^`\s]+)`?\s*$")


def binding(anchor, branch, num, report, runs_path, git):
    """Return (report hashes, recomputed hash, range), or None for legacy fallback.

    A report's explicit baseline outranks its spawn snapshot. Never pool hashes
    from other reports when a baseline is selected; invalid declarations fail
    closed. The historical right endpoint is not used to mask new changes.
    """
    blocks = re.split(r"(?m)(?=^### T3 预审报告)", report)
    blocks = [b for b in blocks if b.strip()]
    ledger = None
    for block in reversed(blocks):
        hashes = SHA.findall(block)
        bases, ranges = BASE.findall(block), RANGE.findall(block)
        base = None
        if bases or ranges:
            if len(set(bases)) > 1 or len(set(ranges)) > 1:
                raise ValueError("conflicting frozen review baselines")
            base = bases[0] if bases else None
            if ranges:
                match = re.fullmatch(r"([0-9a-f]{7,40})\.\.([0-9a-f]{7,40})", ranges[0])
                if not match or (base and base != match[1]):
                    raise ValueError("invalid frozen review range")
                base = match[1]
            if not hashes:
                raise ValueError("frozen review missing full diff-sha256")
        elif hashes:
            if ledger is None:
                ledger = json.loads(runs_path.read_text(encoding="utf-8")) if runs_path.exists() else {}
            candidates = []
            frozen_present = False
            for key, entry in ledger.items():
                if key != str(num) and not key.startswith(f"{num}-review"):
                    continue
                target = entry.get("review_target") or {}
                if ((target.get("branch") == branch and target.get("base_sha"))
                        or (entry.get("branch") == branch and entry.get("diff_rng"))):
                    frozen_present = True
                if (target.get("branch") == branch and target.get("diff_sha256") in hashes
                        and target.get("base_sha")):
                    # A rebound review from another source repository is not evidence here.
                    url = git(anchor, "remote", "get-url", "origin").strip()
                    if target.get("repo_url") != url:
                        raise ValueError("frozen review repository mismatch")
                    candidates.append(target["base_sha"])
                elif (entry.get("branch") == branch and entry.get("diff_sha256") in hashes
                      and entry.get("diff_rng") and not target):
                    match = re.fullmatch(r"([0-9a-f]{40})\.\.([0-9a-f]{40})", entry["diff_rng"])
                    if not match:
                        raise ValueError("spawn review range is not frozen")
                    candidates.append(match[1])
            if len(set(candidates)) > 1:
                raise ValueError("conflicting spawn review baselines")
            if candidates:
                base = candidates[0]
            elif frozen_present:
                raise ValueError("frozen spawn review exists but report fingerprint is stale")
        if base:
            if not re.fullmatch(r"[0-9a-f]{7,40}", base):
                raise ValueError("base_ref must name an immutable commit")
            base = git(anchor, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
            head = git(anchor, "rev-parse", "--verify", f"origin/{branch}^{{commit}}").strip()
            rng = f"{base}..{head}"
            patch = subprocess.run(["git", "-C", str(anchor), "diff", rng],
                                   capture_output=True, check=True, timeout=180).stdout
            if not patch:
                raise ValueError("empty frozen review patch")
            return hashes, hashlib.sha256(patch).hexdigest(), rng
    return None
