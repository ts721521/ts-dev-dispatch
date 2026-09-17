#!/usr/bin/env python3
"""Build the maintained Codex mb-dispatch-any router and payload."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mb_dispatch_core import packaging


def build(repo: Path, output: Path, *, version: str, source_commit: str) -> dict[str, object]:
    repo = repo.resolve(strict=True)
    source = repo / "platforms/codex/mb-dispatch-any/source"
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codex-generic-build-", dir=output.parent) as raw_stage:
        staged = Path(raw_stage) / "mb-dispatch-any"
        shutil.copytree(
            source,
            staged,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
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
