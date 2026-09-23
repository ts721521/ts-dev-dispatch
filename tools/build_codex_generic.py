#!/usr/bin/env python3
"""Build the maintained Codex dev-dispatch router and payload."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_release_packaging as packaging

SOURCE_SUBTREE = "platforms/codex/dev-dispatch/source"


def _git(repo: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError as exc:
        raise packaging.PackagingError() from exc
    if result.returncode != 0:
        raise packaging.PackagingError()
    return result.stdout


def _ignored_source_path(path: str) -> bool:
    parts = path.split("/")
    return any(fnmatch.fnmatch(part, "__pycache__") for part in parts) or fnmatch.fnmatch(
        parts[-1], "*.pyc"
    )


def _committed_source(repo: Path, source_commit: str) -> dict[str, bytes]:
    if packaging.COMMIT_RE.fullmatch(source_commit) is None:
        raise packaging.PackagingError()
    resolved = _git(
        repo, "rev-parse", "--verify", "--end-of-options", f"{source_commit}^{{commit}}"
    ).decode("ascii", errors="strict").strip()
    if resolved != source_commit:
        raise packaging.PackagingError()

    files: dict[str, bytes] = {}
    prefix = f"{SOURCE_SUBTREE}/"
    records = _git(
        repo, "ls-tree", "-r", "-z", "--full-tree", source_commit, "--", SOURCE_SUBTREE
    ).split(b"\0")
    try:
        for record in records:
            if not record:
                continue
            metadata, raw_path = record.split(b"\t", 1)
            _mode, object_type, object_id = metadata.split(b" ", 2)
            path = raw_path.decode("utf-8", errors="strict")
            if object_type != b"blob" or not path.startswith(prefix):
                raise packaging.PackagingError()
            relative = path[len(prefix):]
            if not _ignored_source_path(relative):
                files[relative] = _git(repo, "cat-file", "blob", object_id.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise packaging.PackagingError() from exc
    if not files:
        raise packaging.PackagingError()
    return files


def _verify_staged_source(repo: Path, staged: Path, source_commit: str) -> None:
    expected = _committed_source(repo, source_commit)
    _files, actual = packaging._source_inventory(staged, retain=True)
    if actual != expected:
        raise packaging.PackagingError()


def build(repo: Path, output: Path, *, version: str, source_commit: str) -> dict[str, object]:
    repo = repo.resolve(strict=True)
    source = repo / "platforms/codex/dev-dispatch/source"
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codex-generic-build-", dir=output.parent) as raw_stage:
        staged = Path(raw_stage) / "dev-dispatch"
        shutil.copytree(
            source,
            staged,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        _verify_staged_source(repo, staged, source_commit)
        manifest = packaging.build_manifest(
            staged,
            platform="codex",
            variant="generic",
            version=version,
            source_commit=source_commit,
        )
        raw = packaging.build_reproducible_zip(staged, manifest)
    digest = hashlib.sha256(raw).hexdigest()
    packaging.audit_zip(raw, digest)
    with tempfile.NamedTemporaryFile(
        prefix=f".{output.name}.", suffix=".tmp", dir=output.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
    temporary.replace(output)
    return {
        "archive": str(output),
        "platform": "codex",
        "variant": "generic",
        "version": version,
        "sha256": digest,
        "tree_sha256": manifest["tree_sha256"],
        "size": len(raw),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args(argv)
    try:
        result = build(
            args.repo_root,
            args.output,
            version=args.version,
            source_commit=args.source_commit,
        )
    except (OSError, ValueError, packaging.PackagingError):
        print("Codex generic build failed", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
