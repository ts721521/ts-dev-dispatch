#!/usr/bin/env python3
"""Audit a local-only baseline and emit source-relative, shareable evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

EXPECTED_ZIP_SHA256 = "04149da70d587986ab0bd7ce5e204f3362d0e2c82dc66c520a6ee7316ee5257b"
_REBUILT_PIN = (
    Path(__file__).resolve().parents[1]
    / ".local-only/baseline/20260913T123720Z-69ca546a/REBUILT.json"
)


def expected_zip_sha256(path: Path | None = None) -> str:
    marker = path.parent / "REBUILT.json" if path is not None else _REBUILT_PIN
    if path is not None and not marker.is_file():
        marker = _REBUILT_PIN
    if marker.is_file():
        return json.loads(marker.read_text(encoding="utf-8"))["sha256"].lower()
    return EXPECTED_ZIP_SHA256


HASH_LINE = re.compile(r"^([0-9a-fA-F]{64})\s+(.+?)\s*$")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
TEXT_SUFFIXES = {".py", ".md", ".txt", ".json", ".ps1", ".cmd", ".vbs", ".toml", ".yaml", ".yml"}
RULES = {
    "absolute-windows-path": re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\[a-z0-9_.-]+[\\/])"),
    "user-profile-reference": re.compile(r"(?i)(?:users[\\/][^\\/\s'\"]+|%userprofile%|\$env:userprofile|~[\\/])"),
    "private-network-address": re.compile(r"(?<!\d)(?:10\.\d{1,3}(?:\.\d{1,3}){2}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?!\d)"),
    "credential-assignment": re.compile(r"(?i)\b(?:token|password|passwd|secret|api[_-]?key)\b\s*[:=]\s*['\"][^'\"]{8,}"),
    "uri-userinfo": re.compile(r"(?i)https?://[^\s/:]+:[^\s/@]+@"),
}
HIGH_CONFIDENCE_SECRET_RULES = {
    "private-key-block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "known-token-prefix": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{20,})\b"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "uri-userinfo-secret": re.compile(r"(?i)https?://[^\s/:]+:[^\s/@]+@"),
    "literal-token-assignment": re.compile(r"(?i)\b(?:token|api[_-]?key|secret)\b\s*[:=]\s*['\"](?:[A-Fa-f0-9]{32,}|[A-Za-z0-9_./+=-]{40,})['\"]"),
}
APPROVED_SECRET_FIXTURES = {
    (
        "generic-zip/bootstrap.py",
        638,
        "uri-userinfo-secret",
    ): "db79bf678eb65fb58f9fb3d79571967868f7ff44f7bd6c759e6cf638cb8db4c9",
}
APPROVED_MANUAL_FINDINGS = {
    ("zip-unpacked", "mb-dispatch/scripts/patrol.py", 1165, "credential-assignment"): "cdfeae172fde5014d81ff7dd8af8234e881cd7be9c9733aa475f898ecca5277b",
    ("installed-tree", "pkg/mb-dispatch/scripts/patrol.py", 1165, "credential-assignment"): "cdfeae172fde5014d81ff7dd8af8234e881cd7be9c9733aa475f898ecca5277b",
    ("native", "scripts/patrol.py", 1245, "credential-assignment"): "cdfeae172fde5014d81ff7dd8af8234e881cd7be9c9733aa475f898ecca5277b",
    ("zip-unpacked", "bootstrap.py", 638, "uri-userinfo"): "db79bf678eb65fb58f9fb3d79571967868f7ff44f7bd6c759e6cf638cb8db4c9",
    ("installed-tree", "pkg/bootstrap.py", 638, "uri-userinfo"): "db79bf678eb65fb58f9fb3d79571967868f7ff44f7bd6c759e6cf638cb8db4c9",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def files_under(root: Path) -> dict[str, dict[str, int | str]]:
    return {
        path.relative_to(root).as_posix(): {"sha256": sha256_file(path), "size": path.stat().st_size}
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def safe_member(name: str) -> tuple[bool, str, str]:
    normalized = name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return False, normalized, "absolute-or-empty"
    raw_parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        return False, normalized, "dot-or-empty-component"
    for part in raw_parts:
        stem = part.rstrip(". ").split(".", 1)[0].casefold()
        if ":" in part or stem in WINDOWS_RESERVED or part != part.rstrip(". "):
            return False, normalized, "windows-unsafe-name"
    return True, normalized, ""


def audit_zip(path: Path) -> tuple[dict[str, object], dict[str, bytes]]:
    seen: set[str] = set()
    errors: list[dict[str, str]] = []
    contents: dict[str, bytes] = {}
    total_compressed = 0
    total_uncompressed = 0
    crc_ok = True
    with zipfile.ZipFile(path) as archive:
        accepted: list[tuple[zipfile.ZipInfo, str]] = []
        for info in archive.infolist():
            ok, normalized, reason = safe_member(info.filename)
            folded = normalized.casefold()
            if not ok:
                errors.append({"path": normalized, "reason": reason})
                continue
            if folded in seen:
                errors.append({"path": normalized, "reason": "case-collision"})
                continue
            seen.add(folded)
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                errors.append({"path": normalized, "reason": "symlink-entry"})
                continue
            total_compressed += info.compress_size
            total_uncompressed += info.file_size
            if info.file_size > 100 * 1024 * 1024:
                errors.append({"path": normalized, "reason": "entry-size-limit"})
                continue
            if info.compress_size and info.file_size / info.compress_size > 200:
                errors.append({"path": normalized, "reason": "compression-ratio-limit"})
                continue
            accepted.append((info, normalized))
        if total_uncompressed > 500 * 1024 * 1024:
            errors.append({"path": "<archive>", "reason": "total-size-limit"})
        if not errors:
            for info, normalized in accepted:
                try:
                    contents[normalized] = archive.read(info)
                except (zipfile.BadZipFile, RuntimeError):
                    crc_ok = False
                    errors.append({"path": normalized, "reason": "crc-or-read-failure"})
                    break
    root_names = {name.split("/", 1)[0] for name in contents}
    common_root = next(iter(root_names)) if len(root_names) == 1 else None
    relative = {
        name[len(common_root) + 1:] if common_root and name.startswith(common_root + "/") else name: data
        for name, data in contents.items()
    }
    version = relative.get("VERSION.txt", b"").decode("utf-8", errors="replace")
    declared = {match.group(2).replace("\\", "/"): match.group(1).lower() for line in version.splitlines() if (match := HASH_LINE.match(line))}
    actual_manifest_scope = {
        name: sha256_bytes(data) for name, data in relative.items()
        if name != "VERSION.txt" and "__pycache__" not in PurePosixPath(name).parts
    }
    manifest_missing = sorted(set(declared) - set(actual_manifest_scope))
    manifest_extra = sorted(set(actual_manifest_scope) - set(declared))
    manifest_mismatch = sorted(name for name in set(declared) & set(actual_manifest_scope) if declared[name] != actual_manifest_scope[name])
    result = {
        "sha256": sha256_file(path), "expected_sha256": expected_zip_sha256(path),
        "sha256_matches_expected": sha256_file(path) == expected_zip_sha256(path),
        "entry_count": len(contents), "crc_ok": crc_ok,
        "path_safety_ok": not errors, "path_errors": errors,
        "total_compressed_bytes": total_compressed, "total_uncompressed_bytes": total_uncompressed,
        "common_root": common_root, "manifest_entries": len(declared),
        "manifest_bidirectional_ok": not manifest_missing and not manifest_extra and not manifest_mismatch,
        "manifest_missing": manifest_missing, "manifest_extra": manifest_extra,
        "manifest_mismatch": manifest_mismatch,
    }
    return result, relative


def scan_tree(label: str, root: Path) -> list[dict[str, int | str]]:
    findings: list[dict[str, int | str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.casefold() not in TEXT_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), 1):
            for rule, pattern in RULES.items():
                if pattern.search(line):
                    findings.append({
                        "source": label, "path": rel, "line": line_no, "rule": rule,
                        "line_sha256": sha256_bytes(line.encode("utf-8")),
                    })
    return findings


def scan_high_confidence_secrets(items: dict[str, bytes]) -> list[dict[str, int | str]]:
    findings: list[dict[str, int | str]] = []
    for rel, data in sorted(items.items()):
        if Path(rel).suffix.casefold() not in TEXT_SUFFIXES:
            continue
        text = data.decode("utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), 1):
            for rule, pattern in HIGH_CONFIDENCE_SECRET_RULES.items():
                if pattern.search(line):
                    findings.append({
                        "path": rel,
                        "line": line_no,
                        "rule": rule,
                        "line_sha256": sha256_bytes(line.encode("utf-8")),
                    })
    return findings


def unresolved_secret_findings(findings: list[dict[str, int | str]]) -> list[dict[str, int | str]]:
    return [
        finding for finding in findings
        if APPROVED_SECRET_FIXTURES.get(
            (str(finding["path"]), int(finding["line"]), str(finding["rule"]))
        ) != finding["line_sha256"]
    ]


def secret_allowlist_self_test() -> None:
    approved = {
        "path": "generic-zip/bootstrap.py", "line": 638, "rule": "uri-userinfo-secret",
        "line_sha256": APPROVED_SECRET_FIXTURES[("generic-zip/bootstrap.py", 638, "uri-userinfo-secret")],
    }
    copied = {**approved, "path": "generic-zip/copied-fixture.py"}
    changed = {**approved, "line_sha256": "0" * 64}
    assert unresolved_secret_findings([approved]) == []
    assert unresolved_secret_findings([copied]) == [copied]
    assert unresolved_secret_findings([changed]) == [changed]


def archived_name(rel: str) -> str:
    parts = list(PurePosixPath(rel).parts)
    if parts and parts[-1].casefold() == "skill.md":
        parts[-1] = "SKILL.template.md"
    return PurePosixPath(*parts).as_posix()


def export_legacy(
    output: Path,
    zip_files: dict[str, bytes],
    installed_root: Path,
    native_root: Path,
    native_git: dict[str, object],
    installed_rebuild: dict[str, object],
) -> dict[str, object]:
    router_files = {
        path.name: path.read_bytes() for path in sorted(installed_root.iterdir())
        if path.is_file() and path.name in {"SKILL.md", "anyinit.py"}
    }
    export_inputs = {"generic-zip/" + name: data for name, data in zip_files.items()}
    export_inputs.update({"installed-router/" + name: data for name, data in router_files.items()})
    export_inputs.update({
        "native/" + path.relative_to(native_root).as_posix(): path.read_bytes()
        for path in sorted(native_root.rglob("*")) if path.is_file()
    })
    export_inputs.update({
        "installed-payload-overrides/" + rel: (installed_root / "pkg").joinpath(
            *PurePosixPath(rel).parts
        ).read_bytes()
        for rel in installed_rebuild["overlay_paths"]
    })
    secret_findings = scan_high_confidence_secrets(export_inputs)
    unresolved = unresolved_secret_findings(secret_findings)
    if unresolved:
        raise RuntimeError("high-confidence secret patterns found; legacy export refused")

    rows: list[dict[str, object]] = []
    for original, data in sorted(export_inputs.items()):
        archived = archived_name(original)
        target = output.joinpath(*PurePosixPath(archived).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if not target.is_file() or target.read_bytes() != data:
                raise RuntimeError(f"legacy export collision: {archived}")
        else:
            target.write_bytes(data)
        rows.append({
            "original_path": original,
            "archived_path": archived,
            "original_sha256": sha256_bytes(data),
            "archived_sha256": sha256_file(target),
            "size": len(data),
            "transformation": "rename-only" if original != archived else "none",
        })
    result = {
        "schema": 1,
        "purpose": "legacy source archive; not an installable or stable release",
        "high_confidence_secret_scan": {
            "status": "pass", "finding_count": len(secret_findings),
            "approved_fixture_count": len(secret_findings), "unresolved_count": 0,
        },
        "native_identity": native_git,
        "installed_rebuild": installed_rebuild,
        "skill_restore_rule": "Rename each SKILL.template.md to SKILL.md only in an isolated maintenance candidate after review.",
        "files": rows,
    }
    (output / "legacy-manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return result


def write_tsv(path: Path, rows: list[tuple[str, ...]]) -> None:
    path.write_text(
        "\n".join("\t".join(row) for row in rows) + "\n", encoding="utf-8", newline="\n"
    )


def native_identity(snapshot: Path, captured: dict[str, object]) -> dict[str, object]:
    prefix = str(captured["skill_path_in_repo"]) + "/"
    dirty_paths: list[str] = []
    status = (snapshot / "native-git" / "status.porcelain-v2.txt").read_text(
        encoding="utf-8", errors="surrogateescape"
    )
    for line in status.splitlines():
        if line.startswith("1 "):
            fields = line.split(" ", 8)
            path = fields[8] if len(fields) == 9 else ""
        elif line.startswith("? "):
            path = line[2:]
        else:
            continue
        dirty_paths.append(path.removeprefix(prefix))
    return {
        "head": captured["head"],
        "working_tree": "dirty" if dirty_paths else "clean",
        "dirty_count": len(dirty_paths),
        "dirty_paths": sorted(dirty_paths),
        "status_sha256": captured["status_sha256"],
        "unstaged_patch_sha256": captured["unstaged_patch_sha256"],
        "staged_patch_sha256": captured["staged_patch_sha256"],
        "untracked": captured["untracked"],
    }


def verify_installed_rebuild(
    zip_files: dict[str, bytes], installed_root: Path, installed_inventory: dict[str, dict[str, int | str]]
) -> dict[str, object]:
    rebuilt = {"pkg/" + name: data for name, data in zip_files.items()}
    removed = sorted(name for name in zip_files if "pkg/" + name not in installed_inventory)
    for name in removed:
        rebuilt.pop("pkg/" + name)
    overlays = sorted(
        name for name, data in zip_files.items()
        if "pkg/" + name in installed_inventory
        and sha256_bytes(data) != installed_inventory["pkg/" + name]["sha256"]
    )
    for name in overlays:
        rebuilt["pkg/" + name] = (installed_root / "pkg").joinpath(
            *PurePosixPath(name).parts
        ).read_bytes()
    router_paths = sorted(name for name in installed_inventory if not name.startswith("pkg/"))
    for name in router_paths:
        rebuilt[name] = installed_root.joinpath(*PurePosixPath(name).parts).read_bytes()
    rebuilt_inventory = {
        name: {"sha256": sha256_bytes(data), "size": len(data)} for name, data in rebuilt.items()
    }
    return {
        "base": "all generic ZIP members under pkg/",
        "remove_paths": removed,
        "overlay_paths": overlays,
        "router_paths": router_paths,
        "order": ["copy ZIP members to pkg/", "remove remove_paths", "apply overlay_paths", "add router_paths"],
        "expected_file_count": len(installed_inventory),
        "verified_exact": rebuilt_inventory == installed_inventory,
        "missing": sorted(set(installed_inventory) - set(rebuilt_inventory)),
        "extra": sorted(set(rebuilt_inventory) - set(installed_inventory)),
        "mismatch": sorted(
            name for name in set(rebuilt_inventory) & set(installed_inventory)
            if rebuilt_inventory[name] != installed_inventory[name]
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path, nargs="?")
    parser.add_argument("--output", type=Path, default=Path("sources"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        secret_allowlist_self_test()
        print(json.dumps({"secret_allowlist_self_test": "pass", "copied_fixture_rejected": True, "changed_fixture_rejected": True}))
        return 0
    if args.snapshot is None:
        raise SystemExit("snapshot is required unless --self-test is used")
    snapshot = args.snapshot.resolve()
    manifest = json.loads((snapshot / "capture-manifest.json").read_text(encoding="utf-8"))
    roots = {name: snapshot / name for name in ("native", "installed", "unpacked")}
    inventories = {name: files_under(root) for name, root in roots.items()}
    zip_result, zip_files = audit_zip(snapshot / "mb-dispatch-generic-20260913.zip")

    unpacked_compare = {name: value for name, value in inventories["unpacked"].items() if "__pycache__" not in PurePosixPath(name).parts}
    zip_inventory = {name: {"sha256": sha256_bytes(data), "size": len(data)} for name, data in zip_files.items()}
    zip_unpacked_missing = sorted(set(zip_inventory) - set(unpacked_compare))
    zip_unpacked_extra = sorted(set(unpacked_compare) - set(zip_inventory))
    zip_unpacked_mismatch = sorted(name for name in set(zip_inventory) & set(unpacked_compare) if zip_inventory[name] != unpacked_compare[name])

    installed_package = {
        name[len("pkg/"):]: value for name, value in inventories["installed"].items()
        if name.startswith("pkg/")
    }
    installed_only = sorted(name for name in inventories["installed"] if not name.startswith("pkg/"))
    payload_missing = sorted(set(zip_inventory) - set(installed_package))
    payload_extra = sorted(set(installed_package) - set(zip_inventory))
    payload_mismatch = sorted(
        name for name in set(zip_inventory) & set(installed_package)
        if zip_inventory[name] != installed_package[name]
    )
    installed_rebuild = verify_installed_rebuild(
        zip_files, roots["installed"], inventories["installed"]
    )

    capture_integrity: dict[str, object] = {}
    for label, inventory in inventories.items():
        recorded = manifest["sources"][label]["files"]
        capture_integrity[label] = {
            "ok": inventory == recorded,
            "missing": sorted(set(recorded) - set(inventory)),
            "extra": sorted(set(inventory) - set(recorded)),
            "mismatch": sorted(
                name for name in set(inventory) & set(recorded) if inventory[name] != recorded[name]
            ),
        }
    captured_zip_sha = sha256_file(snapshot / "mb-dispatch-generic-20260913.zip")
    capture_integrity["zip"] = {
        "ok": captured_zip_sha == manifest["sources"]["zip"]["sha256"],
        "sha256": captured_zip_sha,
    }

    findings = scan_tree("zip-unpacked", roots["unpacked"]) + scan_tree("installed-tree", roots["installed"])
    findings += scan_tree("native", roots["native"])
    export_candidates = {"generic-zip/" + name: data for name, data in zip_files.items()}
    export_candidates.update({
        "installed-router/" + path.name: path.read_bytes() for path in roots["installed"].iterdir()
        if path.is_file() and path.name in {"SKILL.md", "anyinit.py"}
    })
    export_candidates.update({
        "native/" + path.relative_to(roots["native"]).as_posix(): path.read_bytes()
        for path in roots["native"].rglob("*") if path.is_file()
    })
    export_candidates.update({
        "installed-payload-overrides/" + rel: (roots["installed"] / "pkg").joinpath(
            *PurePosixPath(rel).parts
        ).read_bytes()
        for rel in installed_rebuild["overlay_paths"]
    })
    high_confidence_findings = scan_high_confidence_secrets(export_candidates)
    unresolved_high_confidence = unresolved_secret_findings(high_confidence_findings)
    credential_review: list[dict[str, object]] = []
    for item in findings:
        if item["rule"] == "credential-assignment":
            key = (str(item["source"]), str(item["path"]), int(item["line"]), str(item["rule"]))
            known_parser_literal = APPROVED_MANUAL_FINDINGS.get(key) == item["line_sha256"]
            credential_review.append({
                **item,
                "classification": "safe-parser-literal" if known_parser_literal else "pending",
                "reason": (
                    "The line checks whether command output starts with a password field name; it contains no assigned credential value."
                    if known_parser_literal else "Requires manual review before export."
                ),
            })
    userinfo_review: list[dict[str, object]] = []
    for item in findings:
        if item["rule"] == "uri-userinfo":
            key = (str(item["source"]), str(item["path"]), int(item["line"]), str(item["rule"]))
            known_negative_fixture = APPROVED_MANUAL_FINDINGS.get(key) == item["line_sha256"]
            userinfo_review.append({
                **item,
                "classification": "safe-negative-test-fixture" if known_negative_fixture else "pending",
                "reason": (
                    "Synthetic one-character userinfo is an input-rejection test fixture, not a usable credential."
                    if known_negative_fixture else "Requires manual review before export."
                ),
            })
    manual_secret_review_ok = all(
        item["classification"] != "pending" for item in credential_review + userinfo_review
    )
    counts = Counter(str(item["rule"]) for item in findings)
    report = {
        "schema": 1,
        "baseline": {
            "native_head": manifest["native_git"]["head"],
            "native_source_commit": manifest["native_git"]["head"],
            "generic_source_commit": "unknown",
            "installed_source_commit": "unknown",
            "unpacked_source_commit": "unknown",
            "canonical_generic": "exact ZIP bytes",
        },
        "capture_integrity": capture_integrity,
        "zip": zip_result,
        "zip_vs_unpacked": {
            "exact_after_excluding_runtime_cache": not zip_unpacked_missing and not zip_unpacked_extra and not zip_unpacked_mismatch,
            "missing": zip_unpacked_missing, "extra": zip_unpacked_extra, "mismatch": zip_unpacked_mismatch,
        },
        "installed_vs_generic_payload": {
            "missing": payload_missing, "extra": payload_extra, "mismatch": payload_mismatch,
            "installed_only": installed_only,
            "classification": "pending: each difference requires port/supersede/packaging-only/reject review",
        },
        "installed_rebuild": installed_rebuild,
        "sensitive_constant_scan": {
            "status": "review-required" if findings else "no-pattern-match",
            "counts_by_rule": dict(sorted(counts.items())), "findings": findings,
            "note": "Locations only; matched values and snippets are intentionally omitted.",
        },
        "high_confidence_secret_scan": {
            "status": "pass" if not unresolved_high_confidence else "fail",
            "finding_count": len(high_confidence_findings),
            "approved_fixture_count": len(high_confidence_findings) - len(unresolved_high_confidence),
            "unresolved_count": len(unresolved_high_confidence),
            "findings": high_confidence_findings,
            "unresolved_findings": unresolved_high_confidence,
            "note": "Locations and line hashes only; only exact path/line/rule/hash fixtures may be approved.",
        },
        "manual_secret_review": {
            "credential_assignment": credential_review,
            "uri_userinfo": userinfo_review,
            "all_classified_safe": manual_secret_review_ok,
        },
        "release_assessment": "legacy baseline only; not approved as a safe or stable release",
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "baseline-audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    hash_rows = [("source", "path", "sha256", "size")]
    for label, inventory in inventories.items():
        for name, details in inventory.items():
            hash_rows.append((label, name, str(details["sha256"]), str(details["size"])))
    write_tsv(args.output / "hash-map.tsv", hash_rows)
    delta_rows = [("scope", "path", "classification")]
    delta_rows += [("installed-only", name, "pending-review") for name in installed_only]
    delta_rows += [("payload-extra", name, "pending-review") for name in payload_extra]
    delta_rows += [("payload-missing", name, "pending-review") for name in payload_missing]
    delta_rows += [("payload-mismatch", name, "pending-review") for name in payload_mismatch]
    write_tsv(args.output / "installed-delta.tsv", delta_rows)
    logical_paths = {"mb-dispatch/" + name for name in inventories["native"]}
    logical_paths.update(zip_inventory)
    logical_paths.update(installed_package)
    logical_paths.update("router/" + name for name in installed_only)
    map_rows = [("logical_path", "native_sha256", "generic_sha256", "installed_sha256", "relation")]
    for logical in sorted(logical_paths):
        native_key = logical[len("mb-dispatch/"):] if logical.startswith("mb-dispatch/") else None
        installed_key = logical[len("router/"):] if logical.startswith("router/") else None
        native_hash = str(inventories["native"].get(native_key, {}).get("sha256", "")) if native_key else ""
        generic_hash = str(zip_inventory.get(logical, {}).get("sha256", ""))
        if installed_key is not None:
            installed_hash = str(inventories["installed"].get(installed_key, {}).get("sha256", ""))
        else:
            installed_hash = str(installed_package.get(logical, {}).get("sha256", ""))
        present = [value for value in (native_hash, generic_hash, installed_hash) if value]
        relation = "identical" if len(present) > 1 and len(set(present)) == 1 else ("single-source" if len(present) == 1 else "different")
        map_rows.append((logical, native_hash, generic_hash, installed_hash, relation))
    write_tsv(args.output / "three-way-map.tsv", map_rows)
    if not manual_secret_review_ok:
        raise RuntimeError("manual secret-pattern review is incomplete; legacy export refused")
    legacy = export_legacy(
        args.output / "legacy", zip_files, roots["installed"], roots["native"],
        native_identity(snapshot, manifest["native_git"]), installed_rebuild,
    )
    print(json.dumps({
        "zip_sha256_ok": zip_result["sha256_matches_expected"],
        "zip_crc_ok": zip_result["crc_ok"],
        "zip_paths_ok": zip_result["path_safety_ok"],
        "zip_manifest_ok": zip_result["manifest_bidirectional_ok"],
        "zip_unpacked_exact": report["zip_vs_unpacked"]["exact_after_excluding_runtime_cache"],
        "capture_integrity_ok": all(bool(value["ok"]) for value in capture_integrity.values()),
        "sensitive_findings": len(findings),
        "high_confidence_secret_findings": len(high_confidence_findings),
        "unresolved_high_confidence_secret_findings": len(unresolved_high_confidence),
        "legacy_files": len(legacy["files"]),
        "installed_rebuild_exact": installed_rebuild["verified_exact"],
    }))
    return 0 if all((
        zip_result["sha256_matches_expected"], zip_result["crc_ok"], zip_result["path_safety_ok"],
        zip_result["manifest_bidirectional_ok"], all(bool(value["ok"]) for value in capture_integrity.values()),
        not unresolved_high_confidence,
        manual_secret_review_ok,
        bool(installed_rebuild["verified_exact"]),
    )) else 2


if __name__ == "__main__":
    raise SystemExit(main())
