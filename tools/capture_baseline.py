#!/usr/bin/env python3
"""Capture read-only mb-dispatch source evidence into a local-only snapshot.

The command never runs source scripts. It hashes each accepted source tree before
and after copying and refuses to publish a completed snapshot if either view
changes. Reparse points and runtime-like directories are excluded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

EXCLUDED_PARTS = {
    ".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache",
    "cache", "caches", "credential", "credentials", "log", "logs", "state",
}
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def is_reparse(path: Path) -> bool:
    info = path.lstat()
    attrs = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def inventory(root: Path) -> tuple[dict[str, dict[str, int | str]], list[dict[str, str]]]:
    files: dict[str, dict[str, int | str]] = {}
    excluded: list[dict[str, str]] = []
    pending = [root]
    while pending:
        current = pending.pop()
        for item in sorted(current.iterdir(), key=lambda value: value.name.casefold(), reverse=True):
            rel = item.relative_to(root).as_posix()
            if is_reparse(item):
                excluded.append({"path": rel, "reason": "reparse-point"})
                continue
            if item.is_dir():
                if item.name.casefold() in EXCLUDED_PARTS:
                    excluded.append({"path": rel, "reason": "runtime-or-metadata-directory"})
                else:
                    pending.append(item)
                continue
            if item.is_file():
                files[rel] = {"sha256": sha256_file(item), "size": item.stat().st_size}
    return dict(sorted(files.items())), sorted(excluded, key=lambda value: value["path"].casefold())


def copy_inventory(root: Path, destination: Path, files: dict[str, dict[str, int | str]]) -> None:
    for rel in files:
        source = root.joinpath(*PurePosixPath(rel).parts)
        target = destination.joinpath(*PurePosixPath(rel).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def git(repo: Path, *args: str) -> bytes:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=env,
    )
    return result.stdout


def collect_native_git_evidence(native: Path) -> tuple[dict[str, object], dict[str, bytes]]:
    repo = Path(git(native, "rev-parse", "--show-toplevel").decode().strip())
    rel_root = native.relative_to(repo).as_posix()
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    status_raw = git(repo, "status", "--porcelain=v2", "--untracked-files=all", "--", rel_root)
    unstaged = git(repo, "diff", "--binary", "--", rel_root)
    staged = git(repo, "diff", "--cached", "--binary", "--", rel_root)
    untracked: dict[str, dict[str, int | str]] = {}
    prefix = rel_root + "/"
    for raw_line in status_raw.decode("utf-8", errors="surrogateescape").splitlines():
        if not raw_line.startswith("? "):
            continue
        rel_repo = raw_line[2:]
        if rel_repo == rel_root or not rel_repo.startswith(prefix):
            continue
        candidate = repo.joinpath(*PurePosixPath(rel_repo).parts)
        if candidate.is_file() and not is_reparse(candidate):
            untracked[rel_repo[len(prefix):]] = {
                "sha256": sha256_file(candidate), "size": candidate.stat().st_size
            }
    evidence = {
        "head": head,
        "skill_path_in_repo": rel_root,
        "status_sha256": hashlib.sha256(status_raw).hexdigest(),
        "unstaged_patch_sha256": hashlib.sha256(unstaged).hexdigest(),
        "staged_patch_sha256": hashlib.sha256(staged).hexdigest(),
        "untracked": dict(sorted(untracked.items())),
    }
    return evidence, {"status.porcelain-v2.txt": status_raw, "unstaged.patch": unstaged, "staged.patch": staged}


def native_git_evidence(native: Path, destination: Path) -> dict[str, object]:
    evidence, artifacts = collect_native_git_evidence(native)
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in artifacts.items():
        (destination / name).write_bytes(data)
    (destination / "git-evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return evidence


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", type=Path)
    parser.add_argument("--installed", type=Path)
    parser.add_argument("--zip", dest="zip_path", type=Path)
    parser.add_argument("--unpacked", type=Path)
    parser.add_argument("--output", type=Path, default=Path(".local-only/baseline"))
    parser.add_argument("--verify-snapshot", type=Path)
    parser.add_argument("--verify-report", type=Path)
    return parser.parse_args()


def inventory_delta(
    current: dict[str, dict[str, int | str]], recorded: dict[str, dict[str, int | str]]
) -> dict[str, list[str]]:
    return {
        "missing": sorted(set(recorded) - set(current)),
        "extra": sorted(set(current) - set(recorded)),
        "mismatch": sorted(
            name for name in set(current) & set(recorded) if current[name] != recorded[name]
        ),
    }


def verify_snapshot(snapshot: Path, report_path: Path | None = None) -> int:
    snapshot = snapshot.resolve()
    manifest = json.loads((snapshot / "capture-manifest.json").read_text(encoding="utf-8"))
    checks: dict[str, bool] = {}
    live_deltas: dict[str, dict[str, list[str]]] = {}
    for label in ("native", "installed", "unpacked"):
        recorded = manifest["sources"][label]
        live_files, live_excluded = inventory(Path(recorded["source_path"]))
        copy_files, copy_excluded = inventory(snapshot / label)
        checks[label + "_live"] = live_files == recorded["files"] and live_excluded == recorded["excluded"]
        checks[label + "_copy"] = copy_files == recorded["files"] and not copy_excluded
        live_deltas[label] = inventory_delta(live_files, recorded["files"])
    zip_recorded = manifest["sources"]["zip"]
    checks["zip_live"] = sha256_file(Path(zip_recorded["source_path"])) == zip_recorded["sha256"]
    checks["zip_copy"] = sha256_file(snapshot / "mb-dispatch-generic-20260913.zip") == zip_recorded["sha256"]
    native_current, artifacts = collect_native_git_evidence(Path(manifest["sources"]["native"]["source_path"]))
    checks["native_git"] = native_current == manifest["native_git"] and all(
        (snapshot / "native-git" / name).read_bytes() == data for name, data in artifacts.items()
    )
    if report_path:
        status_lines = artifacts["status.porcelain-v2.txt"].decode(
            "utf-8", errors="surrogateescape"
        ).splitlines()
        report = {
            "schema": 1,
            "observation": "point-in-time read-only comparison; live sources may change again",
            "observed_at_utc": datetime.now(timezone.utc).isoformat(),
            "capture": {
                "run_id": manifest["run_id"],
                "captured_at_utc": manifest["captured_at_utc"],
                "native_head": manifest["native_git"]["head"],
            },
            "current_native": {
                "head": native_current["head"],
                "dirty_count": sum(
                    line.startswith(("1 ", "2 ", "u ", "? ")) for line in status_lines
                ),
            },
            "live_source_deltas": live_deltas,
            "zip": {
                "captured_sha256": zip_recorded["sha256"],
                "current_sha256": sha256_file(Path(zip_recorded["source_path"])),
                "live_equals_capture": checks["zip_live"],
            },
            "snapshot_internal_ok": all(
                checks[name] for name in ("native_copy", "installed_copy", "unpacked_copy", "zip_copy")
            ),
            "live_equals_capture": all(
                checks[name] for name in ("native_live", "installed_live", "unpacked_live", "zip_live", "native_git")
            ),
        }
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    print(json.dumps({"snapshot": str(snapshot), "checks": checks, "ok": all(checks.values())}, ensure_ascii=False))
    return 0 if all(checks.values()) else 2


def main() -> int:
    args = parse_args()
    if args.verify_snapshot:
        return verify_snapshot(args.verify_snapshot, args.verify_report)
    if not all((args.native, args.installed, args.zip_path, args.unpacked)):
        raise SystemExit("capture requires --native, --installed, --zip, and --unpacked")
    sources = {"native": args.native, "installed": args.installed, "unpacked": args.unpacked}
    for label, root in sources.items():
        if not root.is_dir():
            raise SystemExit(f"{label} source is not a directory")
    if not args.zip_path.is_file() or is_reparse(args.zip_path):
        raise SystemExit("zip source is missing or is a reparse point")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    staging = output / (".incomplete-" + run_id)
    completed = output / run_id
    staging.mkdir()
    manifest: dict[str, object] = {
        "schema": 1, "captured_at_utc": datetime.now(timezone.utc).isoformat(), "run_id": run_id,
        "sources": {},
    }
    try:
        for label, root in sources.items():
            before, excluded = inventory(root)
            copy_inventory(root, staging / label, before)
            after, excluded_after = inventory(root)
            if before != after or excluded != excluded_after:
                raise RuntimeError(f"source drift detected while copying {label}")
            copied, copied_excluded = inventory(staging / label)
            if copied != before or copied_excluded:
                raise RuntimeError(f"copied inventory mismatch for {label}")
            manifest["sources"][label] = {
                "source_path": str(root.resolve()), "files": before, "excluded": excluded,
            }

        zip_before = sha256_file(args.zip_path)
        shutil.copyfile(args.zip_path, staging / "mb-dispatch-generic-20260913.zip")
        zip_after = sha256_file(args.zip_path)
        zip_copy = sha256_file(staging / "mb-dispatch-generic-20260913.zip")
        if len({zip_before, zip_after, zip_copy}) != 1:
            raise RuntimeError("zip source drift or copy mismatch detected")
        manifest["sources"]["zip"] = {
            "source_path": str(args.zip_path.resolve()), "sha256": zip_before,
            "size": args.zip_path.stat().st_size,
        }
        manifest["native_git"] = native_git_evidence(args.native, staging / "native-git")
        (staging / "capture-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(staging, completed)
    except Exception:
        print(f"capture incomplete: {staging}", file=sys.stderr)
        raise
    print(json.dumps({"snapshot": str(completed), "zip_sha256": zip_before}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
