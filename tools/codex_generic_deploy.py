#!/usr/bin/env python3
"""Install or roll back a versioned Codex mb-dispatch-any release."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_release_packaging as packaging


class DeploymentError(RuntimeError):
    pass


def _reject_link(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or packaging._is_link_or_reparse(info):
        raise DeploymentError("Codex deployment path cannot be a link")


def _remove_directory(path: Path, parent: Path) -> None:
    if not path.exists():
        return
    _reject_link(path)
    if path.parent != parent or not path.is_dir():
        raise DeploymentError("Codex cleanup target rejected")
    shutil.rmtree(path)


def _check_payload(root: Path) -> None:
    if not (root / "SKILL.md").is_file():
        raise DeploymentError("router descriptor missing")
    if not (root / "pkg/mb-dispatch/SKILL.md").is_file():
        raise DeploymentError("contained payload descriptor missing")
    for relative in (
        "anyinit.py",
        "pkg/mb-dispatch/scripts/dispatch_mode.py",
        "pkg/mb-dispatch/scripts/spawn.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        compile(source, str(root / relative), "exec")


def _manifest_from_release(root: Path) -> dict[str, object]:
    try:
        return json.loads((root / packaging.MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise DeploymentError("release manifest missing") from exc


def _publish_release(release: Path, codex_root: Path) -> Path | None:
    skills = codex_root / "skills"
    current = skills / "mb-dispatch-any"
    staging = skills / ".mb-dispatch-any.new"
    backup = skills / ".mb-dispatch-any.backup"
    for path in (skills, release):
        _reject_link(path)
    if staging.exists():
        raise DeploymentError("Codex staging directory already exists")
    shutil.copytree(release, staging)
    previous: Path | None = None
    published = False
    try:
        _check_payload(staging)
        if backup.exists():
            _remove_directory(backup, skills)
        if current.exists():
            _reject_link(current)
            os.replace(current, backup)
            previous = backup
        os.replace(staging, current)
        published = True
        _check_payload(current)
        return previous
    except Exception:
        if published and current.exists():
            _remove_directory(current, skills)
        if previous is not None and previous.exists():
            os.replace(previous, current)
        if staging.exists():
            _remove_directory(staging, skills)
        raise


def install(archive: Path, sha256: str, codex_root: Path) -> dict[str, object]:
    codex_root = codex_root.resolve()
    skills = codex_root / "skills"
    store = codex_root / "skill-releases" / "mb-dispatch-any"
    skills.mkdir(parents=True, exist_ok=True)
    store.mkdir(parents=True, exist_ok=True)
    for path in (codex_root, skills, store):
        _reject_link(path)
    raw = archive.read_bytes()
    manifest, _ = packaging.audit_zip(raw, sha256)
    if manifest["platform"] != "codex" or manifest["variant"] != "generic":
        raise DeploymentError("archive is not a Codex generic release")
    version = str(manifest["version"])
    release = store / version
    if release.exists():
        existing = _manifest_from_release(release)
        if existing.get("tree_sha256") != manifest["tree_sha256"]:
            raise DeploymentError("version already exists with different content")
    else:
        extracted = store / f".{version}.extract"
        if extracted.exists():
            raise DeploymentError("release extraction directory already exists")
        _, extracted = packaging.extract_verified_zip(
            raw, sha256, store, _name_factory=lambda: f".{version}.extract"
        )
        _check_payload(extracted)
        os.replace(extracted, release)
    previous = _publish_release(release, codex_root)
    return {
        "version": version,
        "tree_sha256": manifest["tree_sha256"],
        "archive_sha256": hashlib.sha256(raw).hexdigest(),
        "directory": str(skills / "mb-dispatch-any"),
        "release": str(release),
        "backup": str(previous) if previous else None,
    }


def rollback(codex_root: Path, version: str) -> dict[str, object]:
    codex_root = codex_root.resolve()
    release = codex_root / "skill-releases" / "mb-dispatch-any" / version
    if not release.is_dir():
        raise DeploymentError("requested rollback release is unavailable")
    manifest = _manifest_from_release(release)
    if manifest.get("platform") != "codex" or manifest.get("variant") != "generic":
        raise DeploymentError("rollback release has the wrong platform")
    previous = _publish_release(release, codex_root)
    return {
        "version": version,
        "tree_sha256": manifest["tree_sha256"],
        "directory": str(codex_root / "skills" / "mb-dispatch-any"),
        "backup": str(previous) if previous else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="operation", required=True)
    install_parser = sub.add_parser("install")
    install_parser.add_argument("--archive", required=True, type=Path)
    install_parser.add_argument("--sha", required=True)
    install_parser.add_argument("--codex-root", required=True, type=Path)
    install_parser.add_argument("--execute", action="store_true")
    rollback_parser = sub.add_parser("rollback")
    rollback_parser.add_argument("--version", required=True)
    rollback_parser.add_argument("--codex-root", required=True, type=Path)
    rollback_parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.execute:
            result = {"operation": args.operation, "would_execute": True}
        elif args.operation == "install":
            result = install(args.archive, args.sha, args.codex_root)
        else:
            result = rollback(args.codex_root, args.version)
        print(json.dumps({"ok": True, "result": result}, sort_keys=True))
        return 0
    except (DeploymentError, OSError, ValueError, TypeError, SyntaxError, packaging.PackagingError):
        print(json.dumps({"ok": False, "error": "Codex generic deployment rejected"}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
