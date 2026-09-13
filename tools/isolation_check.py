#!/usr/bin/env python3
"""Check declared ZCode candidate/deployment path isolation without mutation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

REPARSE_POINT = 0x400
ROOT_FIELDS = (
    "candidate_roots",
    "deployment_roots",
    "codex_roots",
    "live_source_roots",
    "skill_scan_roots",
)
EVIDENCE_FIELDS = ("codex_roots", "live_source_roots", "skill_scan_roots")
WINDOWS_INVALID_CHARS = frozenset('<>"|?*')
WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
    *(f"com{number}" for number in "¹²³"),
    *(f"lpt{number}" for number in "¹²³"),
}


class IsolationError(ValueError):
    """Raised for malformed or unsafe input."""


class SafeArgumentParser(argparse.ArgumentParser):
    """Argument parser whose failures never reflect user-provided values."""

    def error(self, message: str) -> None:
        del message
        self.exit(2, "isolation check invalid\n")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise IsolationError("duplicate JSON key")
        result[key] = value
    return result


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT
    )


def _load_manifest(path: Path) -> tuple[dict[str, Any], str]:
    try:
        if _inspect_ancestry(path.parent) is not None:
            raise IsolationError("invalid manifest")
        info = path.lstat()
        if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
            raise IsolationError("invalid manifest")
        raw = path.read_bytes()
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except (
        OSError, UnicodeDecodeError, json.JSONDecodeError, IsolationError, RecursionError
    ) as exc:
        raise IsolationError("invalid manifest") from exc
    if not isinstance(manifest, dict):
        raise IsolationError("invalid manifest")
    return manifest, hashlib.sha256(raw).hexdigest()


def _validate_path(value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise IsolationError("invalid path")
    windows_form = value.replace("/", "\\")
    if windows_form.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        raise IsolationError("invalid path")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise IsolationError("invalid path")
    if os.path.normpath(value) != value:
        raise IsolationError("invalid path")
    for part in path.parts[1:]:
        if (not part or ":" in part or part[-1] in {" ", "."}
                or any(char in WINDOWS_INVALID_CHARS for char in part)
                or any(
                    ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF
                    for char in part
                )
                or part.split(".", 1)[0].casefold() in WINDOWS_RESERVED):
            raise IsolationError("invalid path")
    return path


def _validate_manifest(manifest: dict[str, Any]) -> dict[str, list[Path]]:
    if type(manifest.get("schema")) is not int or manifest["schema"] != 1:
        raise IsolationError("invalid manifest")
    if manifest.get("platform") != "zcode":
        raise IsolationError("invalid manifest")
    roots: dict[str, list[Path]] = {}
    for field in ROOT_FIELDS:
        values = manifest.get(field)
        if not isinstance(values, list):
            raise IsolationError("invalid manifest")
        roots[field] = [_validate_path(value) for value in values]
    if not roots["candidate_roots"] or not roots["deployment_roots"]:
        raise IsolationError("invalid manifest")
    return roots


def _path_key(path: Path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path.parts)


def _contains(left: Path, right: Path) -> bool:
    left_parts = _path_key(left)
    right_parts = _path_key(right)
    return len(left_parts) <= len(right_parts) and right_parts[:len(left_parts)] == left_parts


def _inspect_ancestry(path: Path) -> str | None:
    current = Path(path.anchor)
    existing = 0
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        except OSError:
            return "metadata-unavailable"
        existing += 1
        if _is_link_or_reparse(info):
            return "link-or-reparse"
        if not stat.S_ISDIR(info.st_mode):
            return "non-directory-component"
    if existing == 0:
        return "metadata-unavailable"
    return None


def check(manifest: dict[str, Any], input_sha256: str = "") -> dict[str, Any]:
    roots = _validate_manifest(manifest)
    findings: list[dict[str, Any]] = []

    declared_evidence_present = True
    for field in EVIDENCE_FIELDS:
        if not roots[field]:
            declared_evidence_present = False
            findings.append({"kind": "missing-evidence", "root_group": field})

    for field in ROOT_FIELDS:
        for index, path in enumerate(roots[field]):
            reason = _inspect_ancestry(path)
            if reason is not None:
                findings.append({"index": index, "kind": reason, "root_group": field})

    protected = [
        (field, path)
        for field in EVIDENCE_FIELDS
        for path in roots[field]
    ]
    controlled = [
        (field, path)
        for field in ("candidate_roots", "deployment_roots")
        for path in roots[field]
    ]

    for controlled_group, controlled_path in controlled:
        for protected_group, protected_path in protected:
            if _contains(controlled_path, protected_path) or _contains(
                protected_path, controlled_path
            ):
                findings.append({
                    "kind": "protected-root-overlap",
                    "left_group": controlled_group,
                    "right_group": protected_group,
                })

    for index, (left_group, left) in enumerate(controlled):
        for right_group, right in controlled[index + 1:]:
            if _contains(left, right) or _contains(right, left):
                findings.append({
                    "kind": "controlled-root-overlap",
                    "left_group": left_group,
                    "right_group": right_group,
                })

    findings.sort(key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")))
    isolated = not findings
    return {
        "schema": 1,
        "platform": "zcode",
        "input_sha256": input_sha256,
        "root_counts": {field: len(roots[field]) for field in ROOT_FIELDS},
        "declared_evidence_present": declared_evidence_present,
        "discovery_evidence": "pending",
        "isolated": isolated,
        "finding_count": len(findings),
        "findings": findings,
        "host_attribution": "pending",
        "deployment_allowed": False,
        "comparison_scope": (
            "declared-path isolation only; this does not prove that ZCode loads any target"
        ),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        manifest, digest = _load_manifest(args.manifest)
        report = check(manifest, digest)
    except IsolationError:
        print("isolation check invalid", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0 if report["isolated"] and report["declared_evidence_present"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
