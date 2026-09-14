"""Collect a source-only Codex skill inventory from explicit reviewed roots.

The collector never discovers skill roots, reads configuration, follows links, or
executes skill code. Runtime catalog membership is supplied as observation input
and remains distinguishable from filesystem facts in the resulting evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

SOURCE_SUFFIXES = {".cmd", ".md", ".ps1", ".py", ".sh", ".txt", ".vbs"}
FORBIDDEN_PARTS = {
    ".config",
    ".git",
    "__pycache__",
    "cache",
    "caches",
    "config",
    "configuration",
    "credential",
    "credentials",
    "log",
    "logs",
    "private",
    "secret",
    "secrets",
    "session",
    "sessions",
    "state",
}
REPARSE_POINT = 0x400


class InventoryError(Exception):
    """A value-free reason why safe collection could not complete."""


def canonical_sha256(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT
    )


def _check_component_path(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts or path == Path(path.anchor):
        raise InventoryError("narrow-absolute-path-required")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        if part.lower() in FORBIDDEN_PARTS:
            raise InventoryError("sensitive-path-rejected")
        current /= part
        info = current.lstat()
        if _is_link_or_reparse(info):
            raise InventoryError("link-or-reparse-rejected")


def _file_record(root: Path, path: Path) -> dict:
    _check_component_path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise InventoryError("non-regular-source-rejected")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    digest = hashlib.sha256()
    descriptor_name = None
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ):
            raise InventoryError("file-changed-before-read")
        first = bytearray()
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if len(first) < 8192:
                first.extend(block[: 8192 - len(first)])
        after_open = os.fstat(stream.fileno())
        if (after_open.st_size, after_open.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
            raise InventoryError("file-changed-during-read")
    after = path.lstat()
    if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    ):
        raise InventoryError("file-changed-during-read")
    if path.name == "SKILL.md":
        for line in bytes(first).decode("utf-8-sig", errors="replace").splitlines()[:12]:
            if line.startswith("name:"):
                descriptor_name = line.partition(":")[2].strip()
                break
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": digest.hexdigest(),
        "size": before.st_size,
        **({"descriptor_name": descriptor_name} if descriptor_name else {}),
    }


def observe_root(entry: dict) -> dict:
    path = Path(entry["path"])
    _check_component_path(path)
    if not path.is_dir():
        raise InventoryError("source-root-directory-required")
    records = []
    excluded_directory_count = 0
    for directory, names, files in os.walk(path, topdown=True, followlinks=False):
        parent = Path(directory)
        kept = []
        for name in sorted(names):
            child = parent / name
            if name.lower() in FORBIDDEN_PARTS:
                excluded_directory_count += 1
                continue
            if _is_link_or_reparse(child.lstat()):
                raise InventoryError("link-or-reparse-rejected")
            kept.append(name)
        names[:] = kept
        for name in sorted(files):
            child = parent / name
            if name.lower() in FORBIDDEN_PARTS or child.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            records.append(_file_record(path, child))
    if not records:
        raise InventoryError("nonempty-source-inventory-required")
    entry_relative = entry.get("entry", "SKILL.md")
    entry_records = [record for record in records if record["path"] == entry_relative]
    if len(entry_records) != 1:
        raise InventoryError("unique-skill-entry-required")
    tree_lines = [f'{r["path"]}\0{r["sha256"]}\0{r["size"]}\n' for r in records]
    return {
        "id": entry["id"],
        "variant": entry["variant"],
        "runtime_catalog_advertised": entry["runtime_catalog_advertised"],
        "input_path": str(path),
        "resolved_path": str(path.resolve(strict=True)),
        "root_link_or_reparse": False,
        "entry": entry_relative,
        "entry_sha256": entry_records[0]["sha256"],
        "descriptor_name": entry_records[0].get("descriptor_name"),
        "file_count": len(records),
        "excluded_directory_count": excluded_directory_count,
        "tree_sha256": hashlib.sha256("".join(tree_lines).encode()).hexdigest(),
        "files": records,
    }


def validate_spec(spec: dict) -> list[dict]:
    if set(spec) != {"schema", "catalog_surface", "roots"} or spec["schema"] != 1:
        raise InventoryError("unsupported-spec")
    if not isinstance(spec["catalog_surface"], str) or not spec["catalog_surface"]:
        raise InventoryError("catalog-surface-required")
    roots = spec["roots"]
    if not isinstance(roots, list) or len(roots) < 2:
        raise InventoryError("multiple-explicit-roots-required")
    identifiers = set()
    for entry in roots:
        if not isinstance(entry, dict) or set(entry) != {
            "entry",
            "id",
            "path",
            "runtime_catalog_advertised",
            "variant",
        }:
            raise InventoryError("invalid-root-entry")
        if entry["id"] in identifiers:
            raise InventoryError("duplicate-root-id")
        identifiers.add(entry["id"])
        if entry["variant"] not in {"generic", "native"}:
            raise InventoryError("invalid-variant")
        if type(entry["runtime_catalog_advertised"]) is not bool:
            raise InventoryError("catalog-membership-boolean-required")
    return roots


def collect(spec: dict, *, observed_at_utc: str | None = None) -> dict:
    roots = validate_spec(spec)
    first = [observe_root(entry) for entry in roots]
    second = [observe_root(entry) for entry in roots]
    if [(r["id"], r["tree_sha256"]) for r in first] != [
        (r["id"], r["tree_sha256"]) for r in second
    ]:
        raise InventoryError("source-changed-between-passes")
    relationships = []
    for index, left in enumerate(first):
        left_path = Path(left["resolved_path"])
        for right in first[index + 1 :]:
            right_path = Path(right["resolved_path"])
            if right_path.is_relative_to(left_path):
                relation = "contains"
            elif left_path.is_relative_to(right_path):
                relation = "contained-by"
            else:
                relation = "separate-paths"
            relationships.append({"left": left["id"], "right": right["id"], "relation": relation})
    report = {
        "schema": 1,
        "platform": "codex",
        "observed_at_utc": observed_at_utc or datetime.now(timezone.utc).isoformat(),
        "catalog_surface": spec["catalog_surface"],
        "collection_complete": True,
        "roots": first,
        "relationships": relationships,
        "limitations": [
            "Runtime catalog membership is observed input, not inferred from filesystem names.",
            "No configuration, credentials, logs, session databases, tasks, or processes are read.",
            "No skill code is imported or executed.",
            "A non-advertised comparison root is not attributed to another host without that host's evidence.",
            "This observation is point-in-time evidence and does not prevent later drift.",
        ],
    }
    report["evidence_sha256"] = canonical_sha256(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--verify", type=Path, help="Reobserve and compare with saved evidence")
    args = parser.parse_args()
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
        if args.verify:
            expected = json.loads(args.verify.read_text(encoding="utf-8-sig"))
            expected_digest = expected.get("evidence_sha256")
            unsigned = {key: value for key, value in expected.items() if key != "evidence_sha256"}
            if not isinstance(expected_digest, str) or canonical_sha256(unsigned) != expected_digest:
                raise InventoryError("saved-evidence-digest-invalid")
            report = collect(spec, observed_at_utc=expected.get("observed_at_utc"))
            if report != expected:
                print(json.dumps({"verified": False, "reason": "observation-drift"}))
                return 1
            print(json.dumps({"verified": True, "evidence_sha256": expected_digest}))
            return 0
        report = collect(spec)
    except (InventoryError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, InventoryError) else type(exc).__name__
        print(json.dumps({"collection_complete": False, "error": reason}))
        return 2
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
