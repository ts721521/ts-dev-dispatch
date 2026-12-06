#!/usr/bin/env python3
"""Build the maintained Codex dev-dispatch router and payload."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_release_packaging as packaging

SOURCE_SUBTREE = "platforms/codex/dev-dispatch/source"
BUNDLED_DEPLOY_TOOLS = (
    "codex_generic_deploy.py",
    "codex_release_packaging.py",
)


class BuildError(packaging.PackagingError):
    """Stage-specific diagnostics containing no source bytes or Git stderr."""

    def __init__(self, reason: str) -> None:
        ValueError.__init__(self, reason)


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
        raise BuildError(f"git {args[0]} could not start") from exc
    if result.returncode != 0:
        raise BuildError(f"git {args[0]} failed (exit {result.returncode})")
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
            mode, object_type, object_id = metadata.split(b" ", 2)
            path = raw_path.decode("utf-8", errors="strict")
            if object_type != b"blob" or mode not in (b"100644", b"100755") or not path.startswith(prefix):
                raise BuildError("source contains a non-regular Git entry")
            relative = path[len(prefix):]
            packaging.validate_archive_path(relative)
            if not _ignored_source_path(relative):
                files[relative] = _git(repo, "cat-file", "blob", object_id.decode("ascii"))
    except BuildError:
        raise
    except (UnicodeDecodeError, ValueError) as exc:
        raise BuildError("invalid Git source path or tree record") from exc
    if not files:
        raise BuildError("specified commit has no package source")
    return files


def _verify_staged_source(repo: Path, staged: Path, source_commit: str) -> None:
    expected = _committed_source(repo, source_commit)
    _files, actual = packaging._source_inventory(staged, retain=True)
    if actual != expected:
        raise BuildError("staged package bytes differ from specified commit")


def _committed_bundled_tools(repo: Path, source_commit: str) -> dict[str, bytes]:
    """Bundle deploy/packaging helpers from `tools/` when present in `source_commit`."""
    records = _git(
        repo,
        "ls-tree",
        "-r",
        "-z",
        "--full-tree",
        source_commit,
        "--",
        *(f"tools/{name}" for name in BUNDLED_DEPLOY_TOOLS),
    ).split(b"\0")
    found: dict[str, bytes] = {}
    for record in records:
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, object_type, object_id = metadata.split(b" ", 2)
        path = raw_path.decode("utf-8", errors="strict")
        if object_type != b"blob" or mode not in (b"100644", b"100755"):
            raise BuildError("bundled tool is not a regular Git blob")
        name = path.removeprefix("tools/")
        rel = f"pkg/mb-dispatch/scripts/{name}"
        packaging.validate_archive_path(rel)
        found[rel] = _git(repo, "cat-file", "blob", object_id.decode("ascii"))
    return found


def build(repo: Path, output: Path, *, version: str, source_commit: str) -> dict[str, object]:
    repo = repo.resolve(strict=True)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codex-generic-build-", dir=output.parent) as raw_stage:
        staged = Path(raw_stage) / "dev-dispatch"
        committed_files = _committed_source(repo, source_commit)
        for relative, content in committed_files.items():
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        _verify_staged_source(repo, staged, source_commit)
        rel_json = staged / "RELEASE.json"
        if rel_json.is_file():
            try:
                rel_meta = json.loads(rel_json.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise BuildError("committed RELEASE.json is invalid JSON") from exc
            if isinstance(rel_meta, dict) and "version" in rel_meta:
                if str(rel_meta.get("version") or "").strip() != version:
                    raise BuildError(
                        f"committed RELEASE.json version {rel_meta.get('version')!r} "
                        f"does not match requested version {version!r}"
                    )
        if "pkg/mb-dispatch/scripts/desktop_sync.py" in committed_files:
            for relative, content in _committed_bundled_tools(repo, source_commit).items():
                target = staged / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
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
    except (OSError, ValueError, packaging.PackagingError) as exc:
        print(f"Codex generic build failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
