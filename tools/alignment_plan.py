#!/usr/bin/env python3
"""Create a deterministic, read-only three-way manifest alignment plan."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

TARGETS = ("native", "installed", "unpacked")
CLASSIFICATIONS = ("unchanged", "ours-only", "theirs-only", "converged", "conflict")
HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
    *(f"com{number}" for number in "¹²³"),
    *(f"lpt{number}" for number in "¹²³"),
}
WINDOWS_INVALID_CHARS = frozenset('<>"|?*')


class PlanError(ValueError):
    """Raised when an input manifest is unsafe or malformed."""


class SafeArgumentParser(argparse.ArgumentParser):
    """Argument parser whose failures never reflect user-provided values."""

    def error(self, message: str) -> None:
        del message
        self.exit(2, "alignment plan invalid\n")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PlanError("duplicate JSON key")
        result[key] = value
    return result


def _load_manifest(path: Path) -> tuple[dict[str, Any], str]:
    try:
        raw = path.read_bytes()
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, PlanError, RecursionError) as exc:
        raise PlanError("invalid manifest") from exc
    if not isinstance(manifest, dict) or type(manifest.get("schema")) is not int:
        raise PlanError("invalid manifest")
    if manifest["schema"] != 1:
        raise PlanError("invalid manifest")
    return manifest, hashlib.sha256(raw).hexdigest()


def _validate_path(path: Any) -> str:
    if (not isinstance(path, str) or not path or "\\" in path or ":" in path
            or any(char in WINDOWS_INVALID_CHARS for char in path)):
        raise PlanError("unsafe path")
    if path.startswith("/") or path.endswith("/"):
        raise PlanError("unsafe path")
    parts = path.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise PlanError("unsafe path")
    for part in parts:
        if part[-1] in {" ", "."} or any(
            ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in part
        ):
            raise PlanError("unsafe path")
        if part.split(".", 1)[0].casefold() in WINDOWS_RESERVED:
            raise PlanError("unsafe path")
    return path


def _structural_conflicts(paths: list[str]) -> list[dict[str, str]]:
    conflicts = []
    split_paths = [(path, path.split("/")) for path in paths]
    for index, (left_path, left) in enumerate(split_paths):
        for right_path, right in split_paths[index + 1:]:
            common = min(len(left), len(right))
            shared = True
            case_collision = False
            for offset in range(common):
                if left[offset].casefold() != right[offset].casefold():
                    shared = False
                    break
                if left[offset] != right[offset]:
                    case_collision = True
            if case_collision:
                conflicts.append({
                    "left": left_path, "reason": "case-collision", "right": right_path,
                })
            elif shared and len(left) != len(right):
                conflicts.append({
                    "left": left_path, "reason": "file-directory-collision", "right": right_path,
                })
    return conflicts


def _validate_files(manifest: dict[str, Any], target: str) -> dict[str, dict[str, Any]]:
    if type(manifest.get("schema")) is not int or manifest["schema"] != 1:
        raise PlanError("invalid manifest")
    sources = manifest.get("sources")
    if not isinstance(sources, dict):
        raise PlanError("invalid manifest")
    source = sources.get(target)
    if not isinstance(source, dict) or not isinstance(source.get("files"), dict):
        raise PlanError("invalid manifest")

    files: dict[str, dict[str, Any]] = {}
    for raw_path, raw_metadata in source["files"].items():
        path = _validate_path(raw_path)
        if not isinstance(raw_metadata, dict) or set(raw_metadata) != {"sha256", "size"}:
            raise PlanError("invalid file metadata")
        sha256 = raw_metadata["sha256"]
        size = raw_metadata["size"]
        if not isinstance(sha256, str) or HASH_RE.fullmatch(sha256) is None:
            raise PlanError("invalid file metadata")
        if type(size) is not int or size < 0:
            raise PlanError("invalid file metadata")
        files[path] = {"sha256": sha256, "size": size}
    if _structural_conflicts(sorted(files)):
        raise PlanError("structurally conflicting paths")
    return dict(sorted(files.items()))


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _tree_summary(files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "file_count": len(files),
        "total_size": sum(metadata["size"] for metadata in files.values()),
        "tree_sha256": _canonical_sha256(files),
    }


def _classification(base: Any, ours: Any, theirs: Any) -> str:
    if ours == base and theirs == base:
        return "unchanged"
    if ours != base and theirs == base:
        return "ours-only"
    if ours == base and theirs != base:
        return "theirs-only"
    if ours == theirs:
        return "converged"
    return "conflict"


def build_plan(
    base_manifest: dict[str, Any],
    ours_manifest: dict[str, Any],
    theirs_manifest: dict[str, Any],
    target: str,
    input_sha256: dict[str, str] | None = None,
) -> dict[str, Any]:
    if target not in TARGETS:
        raise PlanError("invalid target")
    trees = {
        "base": _validate_files(base_manifest, target),
        "ours": _validate_files(ours_manifest, target),
        "theirs": _validate_files(theirs_manifest, target),
    }

    hash_sizes: dict[str, int] = {}
    for files in trees.values():
        for metadata in files.values():
            previous = hash_sizes.setdefault(metadata["sha256"], metadata["size"])
            if previous != metadata["size"]:
                raise PlanError("inconsistent hash metadata")

    counts = {name: 0 for name in CLASSIFICATIONS}
    entries = []
    tentative: dict[str, dict[str, Any] | None] = {}
    all_paths = sorted(set().union(*(files.keys() for files in trees.values())))
    for path in all_paths:
        base = trees["base"].get(path)
        ours = trees["ours"].get(path)
        theirs = trees["theirs"].get(path)
        classification = _classification(base, ours, theirs)
        counts[classification] += 1
        selected = {
            "unchanged": base,
            "ours-only": ours,
            "theirs-only": theirs,
            "converged": ours,
            "conflict": None,
        }[classification]
        if selected is not None or (
            classification == "conflict" and (ours is not None or theirs is not None)
        ):
            tentative[path] = selected
        entries.append({
            "base": base,
            "classification": classification,
            "ours": ours,
            "path": path,
            "theirs": theirs,
        })

    structural_conflicts = _structural_conflicts(sorted(tentative))
    original_classifications = {
        entry["path"]: entry["classification"] for entry in entries
    }
    for conflict in structural_conflicts:
        if any(
            original_classifications[conflict[side]] == "conflict"
            for side in ("left", "right")
        ):
            conflict["reason"] = "conditional-" + conflict["reason"]
    structurally_blocked = {
        conflict[side]
        for conflict in structural_conflicts
        for side in ("left", "right")
    }
    for entry in entries:
        if entry["path"] in structurally_blocked and entry["classification"] != "conflict":
            counts[entry["classification"]] -= 1
            entry["classification"] = "conflict"
            counts["conflict"] += 1

    return {
        "schema": 1,
        "target": target,
        "inputs": input_sha256 or {},
        "trees": {name: _tree_summary(files) for name, files in trees.items()},
        "counts": counts,
        "conflicts": counts["conflict"],
        "structural_conflicts": structural_conflicts,
        "deployment_allowed": False,
        "host_attribution": "pending",
        "comparison_scope": (
            "manifest-metadata-only; runtime host attribution and content bytes are not verified"
        ),
        "files": entries,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--ours", required=True, type=Path)
    parser.add_argument("--theirs", required=True, type=Path)
    parser.add_argument("--target", required=True, choices=TARGETS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        loaded = {
            name: _load_manifest(getattr(args, name))
            for name in ("base", "ours", "theirs")
        }
        plan = build_plan(
            loaded["base"][0], loaded["ours"][0], loaded["theirs"][0], args.target,
            {name: loaded[name][1] for name in ("base", "ours", "theirs")},
        )
    except PlanError:
        print("alignment plan invalid", file=sys.stderr)
        return 2
    print(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 1 if plan["conflicts"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
