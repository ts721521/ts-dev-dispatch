#!/usr/bin/env python3
"""Read-only observer for a proposed ZCode-only skill deployment layout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPARSE_POINT = 0x400
DEFAULT_CODEX_SHARED_ROOT = Path(r"C:\Users\admin\.agents\skills\mb-dispatch-any")


class IsolationError(RuntimeError):
    pass


def _absolute(path: str | os.PathLike[str]) -> Path:
    raw_input = os.fspath(path)
    if os.name == "nt" and raw_input.startswith(("\\\\", "//", "\\\\?\\", "\\\\.\\")):
        raise IsolationError("local drive path required")
    candidate = Path(path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise IsolationError("absolute normalized path required")
    if os.name == "nt" and (len(candidate.drive) != 2 or candidate.drive[1] != ":"):
        raise IsolationError("local drive path required")
    return Path(os.path.normpath(str(candidate)))


def _parts(path: Path) -> tuple[str, ...]:
    return tuple(os.path.normcase(part) for part in path.parts)


def _contains(left: Path, right: Path) -> bool:
    a, b = _parts(left), _parts(right)
    return len(a) <= len(b) and b[: len(a)] == a


def _reject_links(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if not current.exists() and not current.is_symlink():
            continue
        info = current.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
        ):
            raise IsolationError("link or reparse point rejected")


def _hash_regular(path: Path) -> str:
    """Hash one explicitly supplied resolver artifact without following links."""

    _reject_links(path)
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise IsolationError("resolver artifact must be a regular file")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        after = path.lstat()
    except OSError as exc:
        raise IsolationError("resolver artifact unavailable") from exc
    if (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    ) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise IsolationError("resolver artifact changed during observation")
    return digest.hexdigest()


def validate_zcode_isolation(
    deployment_root: str | os.PathLike[str],
    *,
    codex_shared_root: str | os.PathLike[str] = DEFAULT_CODEX_SHARED_ROOT,
    scan_root: str | os.PathLike[str] | None = None,
    payload_root: str | os.PathLike[str] | None = None,
    resolver_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate path isolation without creating, opening, or changing any file."""

    deployment = _absolute(deployment_root)
    shared = _absolute(codex_shared_root)
    _reject_links(deployment)
    _reject_links(shared)
    if _contains(deployment, shared) or _contains(shared, deployment):
        raise IsolationError("Codex-shared path rejected")
    if deployment.exists() and shared.exists():
        try:
            if os.path.samefile(deployment, shared):
                raise IsolationError("same-file Codex path rejected")
        except OSError as exc:
            raise IsolationError("path identity unavailable") from exc

    result: dict[str, Any] = {
        "schema": 1,
        "platform": "zcode",
        "mode": "read-only",
        "deployment_root": str(deployment),
        "codex_shared_root": str(shared),
        "path_isolation_valid": True,
        "resolver_isolated": False,
        "mutation_performed": False,
    }
    if scan_root is not None or payload_root is not None:
        if scan_root is None or payload_root is None:
            raise IsolationError("scan and payload roots must be supplied together")
        scan = _absolute(scan_root)
        payload = _absolute(payload_root)
        _reject_links(scan)
        _reject_links(payload)
        if not _contains(deployment, scan) or not _contains(deployment, payload):
            raise IsolationError("resolver roots must stay inside deployment root")
        if _contains(scan, payload) or _contains(payload, scan):
            raise IsolationError("payload and discovery roots must be disjoint")
        result.update(
            scan_root=str(scan), payload_root=str(payload), discovery_isolated=True
        )
    if resolver_evidence is not None:
        required = {
            "zcode_build_sha256",
            "zcode_build_info_path",
            "app_asar_sha256",
            "app_asar_path",
            "zcode_user_root",
            "agents_root",
            "resolved_skill_root",
            "precedence",
        }
        if set(resolver_evidence) != required:
            raise IsolationError("resolver evidence incomplete")
        hashes = (
            resolver_evidence["zcode_build_sha256"],
            resolver_evidence["app_asar_sha256"],
        )
        if any(
            not isinstance(value, str)
            or len(value) != hashlib.sha256().digest_size * 2
            or any(character not in "0123456789abcdef" for character in value)
            for value in hashes
        ):
            raise IsolationError("resolver evidence hash invalid")
        user_root = _absolute(resolver_evidence["zcode_user_root"])
        agents_root = _absolute(resolver_evidence["agents_root"])
        resolved = _absolute(resolver_evidence["resolved_skill_root"])
        app_asar = _absolute(resolver_evidence["app_asar_path"])
        build_info = _absolute(resolver_evidence["zcode_build_info_path"])
        for path in (user_root, agents_root, resolved, app_asar, build_info):
            _reject_links(path)
        if (
            resolver_evidence["precedence"] != ["zcode_user_root", "agents_root"]
            or deployment != user_root
            or resolved != user_root / "skills" / "mb-dispatch"
            or _contains(agents_root, resolved)
            or _contains(resolved, agents_root)
            or _contains(shared, resolved)
            or _contains(resolved, shared)
        ):
            raise IsolationError("resolver precedence evidence invalid")
        product_root = app_asar.parent.parent
        if (
            app_asar.name.casefold() != "app.asar"
            or app_asar.parent.name.casefold() != "resources"
            or build_info.parent != product_root
            or any(
                _contains(root, product_root) or _contains(product_root, root)
                for root in (user_root, agents_root, shared)
            )
        ):
            raise IsolationError("ZCode app.asar path invalid")
        actual_app_hash = _hash_regular(app_asar)
        actual_build_hash = _hash_regular(build_info)
        if actual_app_hash != hashes[1] or actual_build_hash != hashes[0]:
            raise IsolationError("resolver artifact hash mismatch")
        result.update(
            resolver_isolated=True,
            resolver_evidence={
                "zcode_build_sha256": hashes[0],
                "zcode_build_info_path": str(build_info),
                "app_asar_sha256": hashes[1],
                "app_asar_path": str(app_asar),
                "zcode_user_root": str(user_root),
                "agents_root": str(agents_root),
                "resolved_skill_root": str(resolved),
                "precedence": list(resolver_evidence["precedence"]),
            },
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deployment-root", required=True)
    parser.add_argument("--codex-shared-root", default=str(DEFAULT_CODEX_SHARED_ROOT))
    parser.add_argument("--scan-root")
    parser.add_argument("--payload-root")
    parser.add_argument("--resolver-evidence", type=Path)
    args = parser.parse_args(argv)
    try:
        evidence = None
        if args.resolver_evidence is not None:
            evidence = json.loads(args.resolver_evidence.read_text("utf-8"))
        result = validate_zcode_isolation(
            args.deployment_root,
            codex_shared_root=args.codex_shared_root,
            scan_root=args.scan_root,
            payload_root=args.payload_root,
            resolver_evidence=evidence,
        )
    except (
        IsolationError,
        OSError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
