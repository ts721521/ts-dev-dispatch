#!/usr/bin/env python3
"""Small, native-only installer for the ZCode mb-dispatch skill."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mb_dispatch_core import packaging


class DeploymentError(RuntimeError):
    """The requested installation could not be completed safely."""


SmokeCheck = Callable[[Path], bool | None]


@dataclass(frozen=True, slots=True)
class StagedArchive:
    directory: Path
    manifest: dict[str, Any]


@dataclass(frozen=True, slots=True)
class InstallationResult:
    directory: Path
    backup: Path | None
    tree_sha256: str
    version: str


def _reject_links(path: Path) -> None:
    """Reject an existing link/reparse point anywhere in a root's ancestry."""

    current = Path(path.anchor)
    for component in path.parts[1:]:
        current /= component
        if not current.exists() and not current.is_symlink():
            continue
        try:
            info = current.lstat()
        except OSError as exc:
            raise DeploymentError("deployment root cannot be inspected") from exc
        if stat.S_ISLNK(info.st_mode) or packaging._is_link_or_reparse(info):
            raise DeploymentError("deployment roots must not use links")


def _canonical_root(path: Path) -> Path:
    if not isinstance(path, Path):
        path = Path(path)
    absolute = path.absolute()
    _reject_links(absolute)
    try:
        return absolute.resolve(strict=False)
    except OSError as exc:
        raise DeploymentError("deployment root cannot be resolved") from exc


def _contains(parent: Path, child: Path) -> bool:
    parent_parts = tuple(os.path.normcase(part) for part in parent.parts)
    child_parts = tuple(os.path.normcase(part) for part in child.parts)
    return child_parts[: len(parent_parts)] == parent_parts


def validate_roots(zcode_root: Path, codex_root: Path) -> tuple[Path, Path]:
    """Return canonical, disjoint ZCode and Codex roots."""

    zcode = _canonical_root(zcode_root)
    codex = _canonical_root(codex_root)
    if _contains(zcode, codex) or _contains(codex, zcode):
        raise DeploymentError("ZCode and Codex roots must be disjoint")
    return zcode, codex


def _remove_directory(path: Path, *, parent: Path) -> None:
    if not (path.exists() or path.is_symlink()):
        return
    canonical_parent = _canonical_root(parent)
    if path.parent != canonical_parent or path.is_symlink():
        raise DeploymentError("installer cleanup target rejected")
    try:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or packaging._is_link_or_reparse(info):
            raise DeploymentError("installer directory link rejected")
        shutil.rmtree(path)
    except OSError as exc:
        raise DeploymentError("installer cleanup failed") from exc


def _native_payload(extracted: Path) -> Path:
    direct = extracted
    nested = extracted / "project" / ".zcode" / "skills" / "mb-dispatch"
    candidates = [path for path in (direct, nested) if (path / "SKILL.md").is_file()]
    if len(candidates) != 1:
        raise DeploymentError("native skill payload missing or ambiguous")
    return candidates[0]


def stage_archive(archive: Path, sha256: str, zcode_root: Path) -> StagedArchive:
    """Verify and stage a native archive beside the final skill directory."""

    zcode = _canonical_root(zcode_root)
    skills = zcode / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    _reject_links(skills)
    staging = skills / ".mb-dispatch.new"
    if staging.exists() or staging.is_symlink():
        raise DeploymentError("staging directory already exists")
    try:
        raw = Path(archive).read_bytes()
        manifest, extracted = packaging.extract_verified_zip(
            raw,
            sha256,
            skills,
            _name_factory=lambda: ".mb-dispatch.extract",
        )
        if manifest["platform"] != "zcode" or manifest["variant"] != "native":
            raise DeploymentError("only native ZCode archives can be installed")
        payload = _native_payload(extracted)
        if payload == extracted:
            os.replace(extracted, staging)
        else:
            os.replace(payload, staging)
            _remove_directory(extracted, parent=skills)
        return StagedArchive(staging, manifest)
    except (
        DeploymentError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        packaging.PackagingError,
    ) as exc:
        for leftover in (skills / ".mb-dispatch.extract", staging):
            if leftover.exists() and not leftover.is_symlink():
                _remove_directory(leftover, parent=skills)
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("archive verification or staging failed") from exc


def restore_backup(zcode_root: Path) -> Path | None:
    """Restore the single installer backup, or remove a failed first install."""

    zcode = _canonical_root(zcode_root)
    skills = zcode / "skills"
    current = skills / "mb-dispatch"
    backup = skills / ".mb-dispatch.backup"
    if current.exists() or current.is_symlink():
        _remove_directory(current, parent=skills)
    if backup.exists() or backup.is_symlink():
        _reject_links(backup)
        os.replace(backup, current)
        return current
    return None


def _publish(staged: Path, zcode_root: Path) -> Path | None:
    skills = zcode_root / "skills"
    current = skills / "mb-dispatch"
    backup = skills / ".mb-dispatch.backup"
    previous: Path | None = None
    if current.exists() or current.is_symlink():
        _reject_links(current)
        current_info = current.lstat()
        if not stat.S_ISDIR(current_info.st_mode):
            raise DeploymentError("existing skill is not a directory")
        if backup.exists() or backup.is_symlink():
            _remove_directory(backup, parent=skills)
        os.replace(current, backup)
        previous = backup
    try:
        os.replace(staged, current)
    except OSError:
        if previous is not None and not current.exists():
            os.replace(previous, current)
        raise
    return previous


def _default_discover(skill_root: Path) -> bool:
    return (skill_root / "SKILL.md").is_file()


def _default_functional_smoke(skill_root: Path) -> bool:
    try:
        return (
            subprocess.run(
                [
                    sys.executable,
                    str(skill_root / "scripts/precheck.py"),
                    "issue",
                    "1",
                    "--skill-root",
                    str(skill_root),
                ],
                text=True,
                capture_output=True,
                check=False,
                timeout=30,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def _run_smoke(check: SmokeCheck, skill_root: Path, name: str) -> None:
    try:
        result = check(skill_root)
    except Exception as exc:
        raise DeploymentError(f"{name} smoke check failed") from exc
    if result is False:
        raise DeploymentError(f"{name} smoke check failed")


def install_native(
    archive: Path,
    sha256: str,
    zcode_root: Path,
    codex_root: Path,
    *,
    discover: SmokeCheck = _default_discover,
    functional_smoke: SmokeCheck = _default_functional_smoke,
) -> InstallationResult:
    """Atomically install one native skill and restore the prior version on failure."""

    zcode, _ = validate_roots(zcode_root, codex_root)
    staged = stage_archive(archive, sha256, zcode)
    current = zcode / "skills" / "mb-dispatch"
    backup: Path | None = None
    published = False
    try:
        backup = _publish(staged.directory, zcode)
        published = True
        _run_smoke(discover, current, "discovery")
        _run_smoke(functional_smoke, current, "functional")
        return InstallationResult(
            current,
            backup,
            staged.manifest["tree_sha256"],
            staged.manifest["version"],
        )
    except Exception as exc:
        if published:
            try:
                restore_backup(zcode)
            except DeploymentError as restore_exc:
                raise DeploymentError(
                    "installation failed and backup restore failed"
                ) from restore_exc
        elif staged.directory.exists():
            _remove_directory(staged.directory, parent=zcode / "skills")
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("native installation failed") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install the native ZCode mb-dispatch skill"
    )
    parser.add_argument("operation", choices=("install",))
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--zcode-root", required=True, type=Path)
    parser.add_argument("--codex-root", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        zcode, _ = validate_roots(args.zcode_root, args.codex_root)
        raw = args.archive.read_bytes()
        manifest, _ = packaging.audit_zip(raw, args.sha)
        if manifest["platform"] != "zcode" or manifest["variant"] != "native":
            raise DeploymentError("only native ZCode archives can be installed")
        if not args.execute:
            result: dict[str, Any] = {
                "operation": "install",
                "would_execute": True,
                "directory": str(zcode / "skills" / "mb-dispatch"),
                "tree_sha256": manifest["tree_sha256"],
                "version": manifest["version"],
            }
        else:
            installed = install_native(
                args.archive, args.sha, args.zcode_root, args.codex_root
            )
            result = {
                "operation": "install",
                "directory": str(installed.directory),
                "backup": str(installed.backup) if installed.backup else None,
                "tree_sha256": installed.tree_sha256,
                "version": installed.version,
            }
        print(json.dumps({"ok": True, "result": result}, sort_keys=True))
        return 0
    except (
        DeploymentError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        packaging.PackagingError,
    ):
        print(
            json.dumps(
                {"ok": False, "error": "zcode installation rejected"},
                sort_keys=True,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
