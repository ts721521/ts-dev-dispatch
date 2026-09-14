"""Hash a reviewed source manifest without executing skills or discovering roots.

Collection proves file identity at observation time, never actual host loading.
No recursive enumeration, link traversal or source writes. The caller must review
the manifest as source-only; filename filters cannot classify secret contents.
Run on each operating system; a Windows report cannot attest a macOS filesystem.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

SOURCE_SUFFIXES = {".py", ".md", ".txt", ".ps1", ".cmd", ".vbs", ".sh"}
FORBIDDEN_PARTS = {
    ".git", ".config", "config", "configuration", "logs", "log", "state", "sessions",
    "credentials", "credential", "secrets", "private", "cache", "caches", "__pycache__",
}
REPARSE_POINT = 0x400
OBSERVATION_FIELDS = {"sha256", "size", "device", "inode", "mtime_ns", "ctime_ns", "topology"}


class EvidenceError(Exception):
    """A safe, value-free reason for an incomplete observation."""


def check_source_path(path: Path) -> None:
    if not path.is_absolute() or ".." in path.parts:
        raise EvidenceError("absolute-normalized-path-required")
    if path.suffix.lower() not in SOURCE_SUFFIXES:
        raise EvidenceError("not-an-allowed-source-type")
    if any(p.lower() in FORBIDDEN_PARTS for p in path.parts):
        raise EvidenceError("runtime-or-sensitive-path")
    if path.name.lower().startswith((".env", "config.", "credentials.", "secrets.",
                                     "settings.", "preferences.", "token.")):
        raise EvidenceError("runtime-or-sensitive-path")
    if any(":" in p for p in path.parts[1:]):
        raise EvidenceError("alternate-data-stream")


def path_metadata(path: Path) -> list[dict]:
    """Inspect each component without following a link, including parent junctions."""
    components = []
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        info = current.lstat()
        linked = stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & REPARSE_POINT
        )
        components.append({
            "component": str(current), "is_link_or_reparse": linked,
            "device": info.st_dev, "inode": info.st_ino,
        })
        if linked:
            # The target remains deliberately unresolved; it may be a secret root.
            raise EvidenceError("link-or-reparse-target-not-read")
    return components


def fingerprint(info: os.stat_result, *, cross_api: bool = False) -> tuple:
    mode = stat.S_IFMT(info.st_mode) if cross_api else info.st_mode
    fields = (info.st_dev, info.st_ino, mode, info.st_size, info.st_mtime_ns)
    # Windows Python builds can expose different ctime semantics via stat and
    # fstat, and stat may infer executable bits from a .cmd filename. Compare
    # ctime and permission bits only within the same API.
    return fields if cross_api else (*fields, info.st_ctime_ns)


def observe(path: Path) -> dict:
    check_source_path(path)
    return read_regular(path)[0]


def read_regular(path: Path, *, manifest: bool = False) -> tuple[dict, bytes]:
    """Read a regular file after checking its ancestry; optionally retain a manifest."""
    topology = path_metadata(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise EvidenceError("not-a-regular-file")
    if manifest and before.st_size > 1024 * 1024:
        raise EvidenceError("manifest-too-large")
    # O_NOFOLLOW protects the final component where supported. Ancestry is also
    # checked before/after; this is drift detection, not an adversarial FS lock.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if fingerprint(opened, cross_api=True) != fingerprint(before, cross_api=True):
            raise EvidenceError("file-changed-before-read")
        digest = hashlib.sha256()
        retained = bytearray()
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if manifest:
                retained.extend(block)
                if len(retained) > 1024 * 1024:
                    raise EvidenceError("manifest-too-large")
        if fingerprint(os.fstat(stream.fileno())) != fingerprint(opened):
            raise EvidenceError("file-changed-during-read")
    if fingerprint(path.lstat()) != fingerprint(before) or path_metadata(path) != topology:
        raise EvidenceError("path-changed-during-read")
    return ({"sha256": digest.hexdigest(), "size": before.st_size,
             "device": before.st_dev, "inode": before.st_ino,
             "mtime_ns": before.st_mtime_ns, "ctime_ns": before.st_ctime_ns,
             "topology": topology}, bytes(retained))


def load_manifest(path: Path) -> dict:
    path = path.absolute()  # Do not resolve links before checking ancestry.
    if ".." in path.parts or ".local-only" not in path.parts or path.suffix.lower() != ".json":
        raise EvidenceError("manifest-must-be-local-only-json")
    return json.loads(read_regular(path, manifest=True)[1].decode("utf-8-sig"))


def validate_manifest(manifest: dict) -> list[dict]:
    if (not isinstance(manifest, dict) or type(manifest.get("schema")) is not int
            or manifest["schema"] != 1 or set(manifest) != {"schema", "source_roots", "files"}):
        raise EvidenceError("unsupported-manifest")
    roots = manifest["source_roots"]
    if not isinstance(roots, list) or not roots or not all(isinstance(r, str) for r in roots):
        raise EvidenceError("reviewed-source-roots-required")
    approved_roots = [Path(r) for r in roots]
    home = Path.home()
    for root in approved_roots:
        if (not root.is_absolute() or ".." in root.parts or root == Path(root.anchor)
                or root == home or root in home.parents
                or any(p.lower() in FORBIDDEN_PARTS for p in root.parts)):
            raise EvidenceError("source-root-too-broad-or-sensitive")
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise EvidenceError("nonempty-explicit-file-list-required")
    identifiers = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "declared_host", "style", "path"}:
            raise EvidenceError("invalid-file-entry")
        if not all(isinstance(v, str) and v for v in entry.values()):
            raise EvidenceError("invalid-file-entry")
        if entry["id"] in identifiers:
            raise EvidenceError("duplicate-file-id")
        identifiers.add(entry["id"])
        if entry["declared_host"] not in {"zcode", "codex", "historical", "vendor-documentation"}:
            raise EvidenceError("invalid-declared-host")
        if entry["style"] not in {"native", "generic", "documentation"}:
            raise EvidenceError("invalid-style")
        if not any(Path(entry["path"]).is_relative_to(root) for root in approved_roots):
            raise EvidenceError("file-outside-reviewed-source-roots")
    return entries


def collect(manifest: dict) -> dict:
    entries = validate_manifest(manifest)
    records = []
    # Two full passes catch changes between file observations. The report is not
    # an atomic multi-file snapshot and cannot establish absence of future drift.
    for entry in entries:
        record = {**entry, "host_attribution": "pending", "actual_loading": "pending"}
        try:
            record.update(observe(Path(entry["path"])))
            record["status"] = "observed"
        except (OSError, EvidenceError) as exc:
            for key in OBSERVATION_FIELDS:
                record.pop(key, None)
            record.update(status="pending", reason=str(exc) if isinstance(exc, EvidenceError) else type(exc).__name__)
        records.append(record)
    for record in records:
        if record["status"] != "observed":
            continue
        try:
            second = observe(Path(record["path"]))
            if any(record[key] != value for key, value in second.items()):
                raise EvidenceError("changed-between-passes")
        except (OSError, EvidenceError) as exc:
            for key in OBSERVATION_FIELDS:
                record.pop(key, None)
            record.update(status="pending", reason=str(exc) if isinstance(exc, EvidenceError) else type(exc).__name__)
    same_file_groups = {}
    for record in records:
        if record["status"] == "observed" and record["inode"]:
            key = (record["device"], record["inode"])
            same_file_groups.setdefault(key, []).append(record["id"])
    return {
        "schema": 1, "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "observer_thread_id": os.environ.get("CODEX_THREAD_ID", "unknown"),
        "operating_system": platform.system(), "python_version": platform.python_version(),
        "manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "collection_complete": all(r["status"] == "observed" for r in records),
        "host_attribution": "pending", "source_gate": "pending",
        "limitations": [
            "Declared host is an input label, not proof of loading or exclusivity.",
            "Caller must review input roots/files as source-only; path filters cannot detect disguised secrets.",
            "No configuration or runtime discovery, session/process inspection, or skill execution is performed.",
            "Links and reparse targets are not read; their resolution remains pending.",
            "Two-pass observation is not an atomic snapshot or protection against hostile filesystem races.",
            "Same-file groups describe filesystem identity, not cross-host use; equal hashes alone do not prove sharing.",
        ],
        "same_file_groups": [ids for ids in same_file_groups.values() if len(ids) > 1],
        "files": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path,
                        help="Explicit source-only input list prepared in local-only storage")
    args = parser.parse_args()
    try:
        manifest = load_manifest(args.manifest)
        report = collect(manifest)
    except (OSError, ValueError, EvidenceError) as exc:
        print(json.dumps({"collection_complete": False, "source_gate": "pending",
                          "error": str(exc) if isinstance(exc, EvidenceError) else type(exc).__name__}))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["collection_complete"] else 2


if __name__ == "__main__":
    sys.exit(main())
