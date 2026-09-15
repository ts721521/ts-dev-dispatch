#!/usr/bin/env python3
"""Build one self-contained native ZCode skill archive."""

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

CORE_MODULES = ("identity.py", "provider_routing.py", "state.py")


def build(
    repo: Path, output: Path, *, version: str, source_commit: str
) -> dict[str, object]:
    repo = repo.resolve(strict=True)
    source = repo / "platforms/zcode/skill/mb-dispatch"
    core = repo / "src/mb_dispatch_core"
    if len(source_commit) != 40 or any(
        char not in "0123456789abcdef" for char in source_commit
    ):
        raise ValueError("source commit must be a lowercase 40-character SHA-1")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="zcode-build-", dir=output.parent
    ) as temporary:
        staged = Path(temporary) / "mb-dispatch"
        shutil.copytree(
            source,
            staged,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        vendored = staged / "scripts/mb_dispatch_core"
        vendored.mkdir()
        (vendored / "__init__.py").write_bytes(b"")
        for name in CORE_MODULES:
            shutil.copy2(core / name, vendored / name)
        manifest = packaging.build_manifest(
            staged,
            variant="native",
            version=version,
            source_commit=source_commit,
        )
        raw = packaging.build_reproducible_zip(staged, manifest)
        packaging.audit_zip(raw, hashlib.sha256(raw).hexdigest())
        staged_archive = Path(temporary) / output.name
        staged_archive.write_bytes(raw)
        staged_archive.replace(output)
    return {
        "archive": str(output),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "tree_sha256": manifest["tree_sha256"],
        "version": version,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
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
        print("zcode build failed", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
