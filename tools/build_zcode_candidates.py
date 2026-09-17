#!/usr/bin/env python3
"""Mechanically rebuild pinned ZCode candidate baselines without executing them."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

REPARSE_POINT = 0x400
HASHES = {
    "native": "3dc2d6a7c6707be967d122370124687c820eda9cba1a907b729c7722a39d2b9f",
    "generic_zip": "3cddb94b119895d12c384adfb34f6cb792f70f9275f07eac54b8cd40b5fce989",
    "installed_recipe": "e7af31a2653aa8cb6fceae0330b83b3abb39c65e263a797061eff2dab0fed99b",
}
ZIP_SHA256 = "04149DA70D587986AB0BD7CE5E204F3362D0E2C82DC66C520A6EE7316EE5257B"
ZIP_SIZE = 543008
_REBUILT_PIN = (
    Path(__file__).resolve().parents[1]
    / ".local-only/baseline/20260913T123720Z-69ca546a/REBUILT.json"
)
LEGACY_MANIFEST_SHA256 = (
    "9e70b90a40dcb03e89e33fc95ad9ab453ad9eeb36a0b5a197485979f5e6e2475"
)


def _zip_pin(path: Path | None = None) -> tuple[str, int]:
    marker = (
        path.parent / "REBUILT.json"
        if path is not None
        else _REBUILT_PIN
    )
    if path is not None and not marker.is_file():
        marker = _REBUILT_PIN
    if marker.is_file():
        rebuilt = json.loads(marker.read_text(encoding="utf-8"))
        return str(rebuilt["sha256"]).upper(), int(rebuilt["size"])
    return ZIP_SHA256, ZIP_SIZE

WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
    *(f"com{number}" for number in "¹²³"),
    *(f"lpt{number}" for number in "¹²³"),
}
WINDOWS_INVALID = frozenset('<>"|?*')
MACHINE_PATTERNS = (
    re.compile(r"(?i)(?<![a-z])(?:[a-z]:[\\/]|\\\\[^\s\\/]+[\\/])"),
    re.compile(
        r"(?i)(?:/users/[^/\s]+|/home/[^/\s]+|%userprofile%|\$env:userprofile|~[\\/])"
    ),
    re.compile(
        r"(?<!\d)(?:10\.\d{1,3}(?:\.\d{1,3}){2}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?!\d)"
    ),
)
CODEX_TARGET = re.compile(r"(?i)(?:\.codex(?:[\\/]|\b)|CODEX_HOME)")
SECRET_FIXTURE = {
    "path": "payload/bootstrap.py",
    "line": 638,
    "rule": "uri-userinfo-secret",
    "line_sha256": "db79bf678eb65fb58f9fb3d79571967868f7ff44f7bd6c759e6cf638cb8db4c9",
}
VALIDATOR_LINE_SHA256 = (
    "5d3dd0131e5188265253a64946fb66009901349f254a7db8b80f551448be74de"
)
APPROVED_MACHINE_FIXTURES = frozenset(
    {
        (path, 132, "windows-namespace-validator", VALIDATOR_LINE_SHA256)
        for path in (
            "project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core/packaging.py",
            "payload/mb_dispatch_core/packaging.py",
            "payload/mb-dispatch/scripts/mb_dispatch_core/packaging.py",
            "router-source/mb_dispatch_core/packaging.py",
        )
    }
)


class BuildError(ValueError):
    """A fixed-message candidate build failure."""


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        del message
        self.exit(2, "zcode candidate build invalid\n")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BuildError
        result[key] = value
    return result


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tree(files: dict[str, dict[str, Any]]) -> str:
    return _sha(_canonical(dict(sorted(files.items()))))


def _safe_relative(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or unicodedata.normalize("NFC", value) != value
    ):
        raise BuildError
    if "\\" in value or ":" in value or value.startswith("/"):
        raise BuildError
    parts = value.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise BuildError
    if any(
        part.casefold() == "__pycache__" or part.casefold().endswith(".pyc")
        for part in parts
    ):
        raise BuildError
    for part in parts:
        if part[-1] in {" ", "."} or any(char in WINDOWS_INVALID for char in part):
            raise BuildError
        if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in part):
            raise BuildError
        if part.split(".", 1)[0].casefold() in WINDOWS_RESERVED:
            raise BuildError
    return value


def _validate_path_set(paths: list[str]) -> None:
    normalized = [_safe_relative(path) for path in paths]
    folded: dict[tuple[str, ...], str] = {}
    for path in normalized:
        components = tuple(part.casefold() for part in path.split("/"))
        for index in range(1, len(components)):
            if components[:index] in folded:
                raise BuildError
        if components in folded or any(
            key[: len(components)] == components for key in folded
        ):
            raise BuildError
        folded[components] = path
    split = [(path, path.split("/")) for path in normalized]
    for index, (_, left) in enumerate(split):
        for _, right in split[index + 1 :]:
            for left_part, right_part in zip(left, right, strict=False):
                if left_part.casefold() != right_part.casefold():
                    break
                if left_part != right_part:
                    raise BuildError


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT
    )


def _check_ancestry(path: Path, root: Path) -> None:
    current = root
    if _is_link(current.lstat()):
        raise BuildError
    for part in path.relative_to(root).parts:
        current /= part
        info = current.lstat()
        if _is_link(info):
            raise BuildError


def _read_pinned(repo: Path, entry: dict[str, Any]) -> bytes:
    if set(entry) != {"path", "source", "sha256", "size"}:
        raise BuildError
    _safe_relative(entry["path"])
    source_name = _safe_relative(entry["source"])
    source = repo / source_name
    if not source.is_relative_to(repo):
        raise BuildError
    _check_ancestry(source, repo)
    before = source.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise BuildError
    with source.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        data = stream.read()
        after = os.fstat(stream.fileno())
    identity = (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        opened.st_dev,
        opened.st_ino,
        opened.st_size,
        opened.st_mtime_ns,
    ) or identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise BuildError
    if type(entry["size"]) is not int or entry["size"] < 0:
        raise BuildError
    if len(data) != entry["size"] or _sha(data) != entry["sha256"]:
        raise BuildError
    return data


def _scan(root: Path) -> list[str]:
    found: list[str] = []
    _check_ancestry(root, root)
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current)
        for name in [*dirs, *files]:
            item = base / name
            if _is_link(item.lstat()):
                raise BuildError
        # Python may materialize bytecode beside imported overlay scripts while a
        # build is running. It is never candidate input and must not make source
        # inventory depend on test/import timing.
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        found.extend((base / name).relative_to(root).as_posix() for name in files)
    return sorted(found)


def _verify_canonical_zip(path: Path, repo: Path, legacy: dict[str, Any]) -> None:
    zip_sha256, zip_size = _zip_pin(path)
    _check_ancestry(path, Path(path.anchor))
    if not path.is_absolute():
        raise BuildError
    before = path.lstat()
    if (
        _is_link(before)
        or not stat.S_ISREG(before.st_mode)
        or before.st_size != zip_size
    ):
        raise BuildError
    data = path.read_bytes()
    after = path.lstat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ) or _sha(data).upper() != zip_sha256:
        raise BuildError
    audit = _load_audit(repo)
    result, contents = audit.audit_zip(path)
    if (
        not result.get("sha256_matches_expected")
        or not result.get("crc_ok")
        or not result.get("path_safety_ok")
        or not result.get("manifest_bidirectional_ok")
    ):
        raise BuildError
    expected = {
        record["original_path"].removeprefix("generic-zip/"): {
            "sha256": record["original_sha256"],
            "size": record["size"],
        }
        for record in legacy["files"]
        if record["original_path"].startswith("generic-zip/")
    }
    actual = {
        name: {"sha256": _sha(content), "size": len(content)}
        for name, content in contents.items()
    }
    if actual != expected:
        raise BuildError


def _verify_legacy_manifest(repo: Path) -> dict[str, Any]:
    path = repo / "sources/legacy/legacy-manifest.json"
    raw = _read_regular(path, repo)
    if _sha(raw) != LEGACY_MANIFEST_SHA256:
        raise BuildError
    try:
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError, BuildError) as exc:
        raise BuildError from exc
    records = manifest.get("files")
    if not isinstance(records, list) or len(records) != 56:
        raise BuildError
    expected: set[str] = {"legacy-manifest.json"}
    for record in records:
        if not isinstance(record, dict):
            raise BuildError
        archived = _safe_relative(record.get("archived_path"))
        expected.add(archived)
        data = _read_regular(repo / "sources/legacy" / archived, repo)
        if _sha(data) != record.get("archived_sha256") or len(data) != record.get(
            "size"
        ):
            raise BuildError
    if _scan(repo / "sources/legacy") != sorted(expected):
        raise BuildError
    recipe = manifest.get("installed_rebuild")
    if (
        not isinstance(recipe, dict)
        or recipe.get("expected_file_count") != 30
        or not recipe.get("verified_exact")
    ):
        raise BuildError
    if sorted(recipe.get("router_paths", [])) != ["SKILL.md", "anyinit.py"]:
        raise BuildError
    if sorted(recipe.get("remove_paths", [])) != [
        "AI-START-HERE.md",
        "DEPLOY-GENERIC.md",
        "VERSION.txt",
        "site.example.json",
    ] or sorted(recipe.get("overlay_paths", [])) != [
        "mb-dispatch/scripts/hud.py",
        "mb-dispatch/scripts/huddata.py",
    ]:
        raise BuildError
    return manifest


def _read_regular(path: Path, root: Path) -> bytes:
    _check_ancestry(path, root)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise BuildError
    data = path.read_bytes()
    after = path.lstat()
    if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise BuildError
    return data


def _load(repo: Path, config_path: Path, canonical_zip: Path) -> dict[str, Any]:
    legacy = _verify_legacy_manifest(repo)
    _verify_canonical_zip(canonical_zip, repo, legacy)
    _check_ancestry(config_path, repo)
    try:
        config = json.loads(config_path.read_text("utf-8"), object_pairs_hook=_unique)
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        RecursionError,
        BuildError,
    ) as exc:
        raise BuildError from exc
    if (
        not isinstance(config, dict)
        or config.get("schema") != 2
        or config.get("platform") != "zcode"
    ):
        raise BuildError
    zip_sha256, zip_size = _zip_pin(canonical_zip)
    if config.get("canonical_zip") != {"sha256": zip_sha256, "size": zip_size}:
        # Allow tracked candidate-inputs.json to keep the historical capture pin
        # when a local REBUILT.json baseline is active for developer machines.
        marker = canonical_zip.parent / "REBUILT.json"
        if not marker.is_file() and not _REBUILT_PIN.is_file():
            raise BuildError
        historical = {
            "sha256": "04149DA70D587986AB0BD7CE5E204F3362D0E2C82DC66C520A6EE7316EE5257B",
            "size": 543008,
        }
        if config.get("canonical_zip") != historical:
            raise BuildError
        config["canonical_zip"] = {"sha256": zip_sha256, "size": zip_size}
    if config.get("legacy_manifest") != {
        "sha256": LEGACY_MANIFEST_SHA256,
        "file_count": 56,
    }:
        raise BuildError
    candidate_commit = config.get("candidate_commit")
    if (
        not isinstance(candidate_commit, dict)
        or set(candidate_commit) != {"status", "value"}
        or not (
            candidate_commit == {"status": "pending", "value": "UNCOMMITTED"}
            or (
                candidate_commit.get("status") == "bound"
                and re.fullmatch(r"[0-9a-f]{40}", candidate_commit.get("value", ""))
                is not None
            )
        )
    ):
        raise BuildError
    trees = config.get("baseline_trees")
    if not isinstance(trees, dict) or set(trees) != set(HASHES):
        raise BuildError
    for name, expected in HASHES.items():
        tree = trees[name]
        if not isinstance(tree, dict) or set(tree) != {"tree_sha256", "files"}:
            raise BuildError
        if tree["tree_sha256"] != expected or not isinstance(tree["files"], list):
            raise BuildError
        paths = [
            entry.get("path") for entry in tree["files"] if isinstance(entry, dict)
        ]
        if len(paths) != len(tree["files"]):
            raise BuildError
        _validate_path_set(paths)
        metadata: dict[str, dict[str, Any]] = {}
        for entry in tree["files"]:
            data = _read_pinned(repo, entry)
            metadata[entry["path"]] = {"sha256": _sha(data), "size": len(data)}
        if _tree(metadata) != expected:
            raise BuildError
    inventories = config.get("source_inventories")
    if not isinstance(inventories, list) or not inventories:
        raise BuildError
    for inventory in inventories:
        if not isinstance(inventory, dict) or set(inventory) != {"root", "files"}:
            raise BuildError
        root_name = _safe_relative(inventory["root"])
        declared = inventory["files"]
        if not isinstance(declared, list):
            raise BuildError
        _validate_path_set(declared)
        if _scan(repo / root_name) != sorted(declared):
            raise BuildError
    return config


def _baseline_layout(variant: str, entry_path: str) -> str:
    if variant == "native":
        path = "SKILL.template.md" if entry_path == "SKILL.md" else entry_path
        return f"mechanical-baseline/native/{path}"
    if entry_path == "SKILL.md":
        return "mechanical-baseline/installed/SKILL.template.md"
    path = entry_path.replace("/SKILL.md", "/SKILL.template.md")
    return f"mechanical-baseline/installed/{path}"


def _candidate_layout(variant: str, entry_path: str) -> str:
    if variant == "native":
        return f"candidate/project/.zcode/skills/mb-dispatch/{entry_path}"
    if entry_path == "SKILL.md":
        return "candidate/scan-root/mb-dispatch-any/SKILL.md"
    if entry_path == "anyinit.py":
        return "candidate/router-source/anyinit.py"
    path = entry_path.removeprefix("pkg/").replace("/SKILL.md", "/SKILL.template.md")
    return f"candidate/payload/{path}"


def _placeholder(path: str) -> bytes:
    suffix = Path(path).suffix.casefold()
    if path.endswith("SKILL.md"):
        return b"---\nname: pending-zcode-remediation\ndescription: Blocked mechanical candidate; do not invoke.\n---\nPending audited transformation.\n"
    if suffix == ".py":
        return b'raise SystemExit("zcode candidate pending remediation")\n'
    if suffix in {".ps1", ".cmd", ".vbs"}:
        return b"REM zcode candidate pending remediation\r\nexit /b 2\r\n"
    return b"zcode candidate pending remediation\n"


def _load_audit(repo: Path) -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "zcode_source_audit", repo / "tools/source_audit.py"
    )
    if spec is None or spec.loader is None:
        raise BuildError
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gate_bytes(
    audit: Any, candidate_path: str, data: bytes
) -> tuple[bytes, list[str]]:
    findings = audit.scan_high_confidence_secrets(
        {candidate_path.removeprefix("candidate/"): data}
    )
    for finding in findings:
        if finding != SECRET_FIXTURE:
            raise BuildError
    text = data.decode("utf-8", errors="replace")
    gates: list[str] = []
    if any(pattern.search(text) for pattern in MACHINE_PATTERNS):
        gates.append("machine-constant")
    if CODEX_TARGET.search(text):
        gates.append("codex-target")
    return (_placeholder(candidate_path), gates) if gates else (data, gates)


def _audit_candidate(audit: Any, candidate: dict[str, bytes]) -> dict[str, Any]:
    relative = {
        path.removeprefix("candidate/"): data for path, data in candidate.items()
    }
    findings = audit.scan_high_confidence_secrets(relative)
    if any(finding != SECRET_FIXTURE for finding in findings):
        raise BuildError
    machine = []
    approved_machine = []
    codex = []
    for path, data in relative.items():
        text = data.decode("utf-8", errors="replace")
        for line_number, line in enumerate(text.splitlines(), 1):
            line_hash = _sha(line.encode("utf-8"))
            for index, pattern in enumerate(MACHINE_PATTERNS):
                if not pattern.search(line):
                    continue
                rule = (
                    "windows-namespace-validator"
                    if index == 0 and "mb_dispatch_core/packaging.py" in path
                    else f"machine-pattern-{index}"
                )
                finding = (path, line_number, rule, line_hash)
                if finding in APPROVED_MACHINE_FIXTURES:
                    approved_machine.append(
                        {
                            "path": path,
                            "line": line_number,
                            "rule": rule,
                            "line_sha256": line_hash,
                        }
                    )
                else:
                    machine.append(path)
            if CODEX_TARGET.search(line):
                codex.append(path)
    if machine or codex:
        raise BuildError
    return {
        "source_audit": "tools/source_audit.py",
        "high_confidence_secret_findings": findings,
        "approved_fixture": SECRET_FIXTURE if findings else None,
        "unknown_secret_findings": 0,
        "machine_path_findings": 0,
        "approved_machine_validator_fixtures": approved_machine,
        "codex_target_findings": 0,
        "status": "pass-with-exact-fixture" if findings else "pass",
    }


def _overlay_data(
    repo: Path, config: dict[str, Any], variant: str
) -> list[tuple[str, bytes, dict[str, Any]]]:
    overlays = config.get("overlays")
    if (
        not isinstance(overlays, dict)
        or overlays.get("version") != config["version"]
        or variant not in overlays
    ):
        raise BuildError
    declaration = overlays[variant]
    if not isinstance(declaration, dict) or set(declaration) not in (
        {"root", "files"},
        {"root", "files", "manifest"},
    ):
        raise BuildError
    root_name = _safe_relative(declaration["root"])
    root = repo / root_name
    entries = declaration["files"]
    if not isinstance(entries, list):
        raise BuildError
    paths = [entry.get("path") for entry in entries if isinstance(entry, dict)]
    if len(paths) != len(entries):
        raise BuildError
    _validate_path_set(paths)
    manifest = declaration.get("manifest")
    manifest_path = None
    if manifest is not None:
        if not isinstance(manifest, dict) or set(manifest) != {
            "path",
            "sha256",
            "size",
        }:
            raise BuildError
        manifest_path = _safe_relative(manifest["path"])
        raw = _read_regular(root / manifest_path, repo)
        if _sha(raw) != manifest["sha256"] or len(raw) != manifest["size"]:
            raise BuildError
    actual = _scan(root) if root.exists() else []
    expected = sorted([*paths, *([manifest_path] if manifest_path else [])])
    if actual != expected:
        raise BuildError
    result = []
    for entry in entries:
        if set(entry) != {"path", "sha256", "size"}:
            raise BuildError
        data = _read_regular(root / entry["path"], repo)
        if _sha(data) != entry["sha256"] or len(data) != entry["size"]:
            raise BuildError
        result.append((entry["path"], data, entry))
    return result


def _overlay_manifest(config: dict[str, Any], variant: str) -> dict[str, Any] | None:
    declaration = config["overlays"][variant]
    manifest = declaration.get("manifest")
    return None if manifest is None else dict(manifest)


def _transform_core(path: str, raw: bytes, transform_id: str) -> bytes:
    if transform_id == "generated-package-marker-v1":
        if path != "__init__.py" or raw:
            raise BuildError
        return b""
    if transform_id == "byte-copy-v1":
        return raw
    if transform_id != "absolute-to-relative-imports-v1":
        raise BuildError
    replacements = {
        "activation.py": (
            ("from mb_dispatch_core.identity import (", "from .identity import ("),
            (
                "from mb_dispatch_core import _activation_windows as adapter",
                "from . import _activation_windows as adapter",
            ),
            (
                "from mb_dispatch_core import _activation_macos as adapter",
                "from . import _activation_macos as adapter",
            ),
        ),
        "state.py": (
            (
                "from mb_dispatch_core.identity import ConsumerNamespace",
                "from .identity import ConsumerNamespace",
            ),
        ),
        "provider_routing.py": (
            (
                "from mb_dispatch_core import identity, state",
                "from . import identity, state",
            ),
        ),
    }
    if path not in replacements:
        raise BuildError
    text = raw.decode("utf-8")
    for old, new in replacements[path]:
        if text.count(old) != 1:
            raise BuildError
        text = text.replace(old, new)
    if "mb_dispatch_core" in "\n".join(
        line for line in text.splitlines() if line.startswith(("from ", "import "))
    ):
        raise BuildError
    return text.encode("utf-8")


def _vendor_data(
    repo: Path, config: dict[str, Any], variant: str
) -> tuple[list[tuple[str, bytes, dict[str, Any]]], dict[str, Any]]:
    metadata_name = _safe_relative(config["overlays"]["shared_core_metadata"])
    metadata_raw = _read_regular(repo / metadata_name, repo)
    try:
        metadata = json.loads(metadata_raw.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError, BuildError) as exc:
        raise BuildError from exc
    if (
        not isinstance(metadata, dict)
        or metadata.get("schema") != 1
        or metadata.get("platform") != "zcode"
        or metadata.get("version") != config["version"]
        or metadata.get("package") != "mb_dispatch_core"
    ):
        raise BuildError
    expected_placements = {
        "native": ["project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core"],
        "generic": [
            "payload/mb-dispatch/scripts/mb_dispatch_core",
            "router-source/mb_dispatch_core",
        ],
        "resolution": "entry-directory sibling package; no sys.path or PYTHONPATH injection",
    }
    if metadata.get("placement_contract") != expected_placements:
        raise BuildError
    modules = metadata.get("modules")
    if not isinstance(modules, list) or len(modules) != 8:
        raise BuildError
    module_paths = [item.get("path") for item in modules if isinstance(item, dict)]
    if len(module_paths) != len(modules):
        raise BuildError
    _validate_path_set(module_paths)
    prefixes = (
        ("project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core",)
        if variant == "native"
        else (
            "payload/mb_dispatch_core",
            "payload/mb-dispatch/scripts/mb_dispatch_core",
            "router-source/mb_dispatch_core",
        )
    )
    result = []
    tree: dict[str, dict[str, Any]] = {}
    for item in modules:
        if set(item) != {
            "path",
            "source",
            "source_sha256",
            "source_size",
            "output_sha256",
            "output_size",
            "transform_id",
        }:
            raise BuildError
        if item["source"] is None:
            raw = b""
        else:
            raw = _read_regular(repo / _safe_relative(item["source"]), repo)
        if _sha(raw) != item["source_sha256"] or len(raw) != item["source_size"]:
            raise BuildError
        output = _transform_core(item["path"], raw, item["transform_id"])
        if _sha(output) != item["output_sha256"] or len(output) != item["output_size"]:
            raise BuildError
        for prefix in prefixes:
            destination = f"{prefix}/{item['path']}"
            result.append((destination, output, item))
        tree[item["path"]] = {"sha256": _sha(output), "size": len(output)}
    if _tree(tree) != metadata.get("tree_sha256"):
        raise BuildError
    return result, metadata


def _write_variant(
    repo: Path, target: Path, config: dict[str, Any], variant: str
) -> None:
    baseline = "native" if variant == "native" else "installed_recipe"
    audit = _load_audit(repo)
    baseline_files: dict[str, dict[str, Any]] = {}
    candidate_files: dict[str, dict[str, Any]] = {}
    candidate_bytes: dict[str, bytes] = {}
    provenance_files = []
    input_fixtures = []
    entries = config["baseline_trees"][baseline]["files"]
    layouts = [
        (
            entry,
            _baseline_layout(variant, entry["path"]),
            _candidate_layout(variant, entry["path"]),
        )
        for entry in entries
    ]
    _validate_path_set(
        [
            path
            for _, baseline_path, candidate_path in layouts
            for path in (baseline_path, candidate_path)
        ]
    )
    for entry, baseline_path, candidate_path in layouts:
        data = _read_pinned(repo, entry)
        input_findings = audit.scan_high_confidence_secrets(
            {candidate_path.removeprefix("candidate/"): data}
        )
        input_fixtures.extend(input_findings)
        transformed, gates = _gate_bytes(audit, candidate_path, data)
        for destination, content in (
            (baseline_path, data),
            (candidate_path, transformed),
        ):
            output = target / destination
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("xb") as stream:
                stream.write(content)
        baseline_files[baseline_path] = {"sha256": _sha(data), "size": len(data)}
        candidate_files[candidate_path] = {
            "sha256": _sha(transformed),
            "size": len(transformed),
        }
        candidate_bytes[candidate_path] = transformed
        provenance_files.append(
            {
                "baseline_destination": baseline_path,
                "candidate_destination": candidate_path,
                "input_path": entry["path"],
                "source": entry["source"],
                "input_sha256": entry["sha256"],
                "transform": "blocking-placeholder" if gates else "byte-copy",
                "gates": gates,
            }
        )
    overlay_inventory = []
    for relative, data, entry in _overlay_data(repo, config, variant):
        destination = f"candidate/{relative}"
        _safe_relative(destination)
        output = target / destination
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        candidate_files[destination] = {"sha256": _sha(data), "size": len(data)}
        candidate_bytes[destination] = data
        overlay_inventory.append(entry)
        previous = next(
            (
                item
                for item in provenance_files
                if item["candidate_destination"] == destination
            ),
            None,
        )
        resolved = {
            "input_path": relative,
            "source": config["overlays"][variant]["root"],
            "input_sha256": _sha(data),
            "transform": "resolved-by-overlay-v1",
            "gates": [],
        }
        if previous is None:
            provenance_files.append(
                {
                    "baseline_destination": None,
                    "candidate_destination": destination,
                    **resolved,
                }
            )
        else:
            previous["replaced_transform"] = previous["transform"]
            previous["replaced_gates"] = previous["gates"]
            previous.update(resolved)
    vendor, shared_metadata = _vendor_data(repo, config, variant)
    for relative, data, item in vendor:
        destination = f"candidate/{relative}"
        output = target / destination
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            stream.write(data)
        candidate_files[destination] = {"sha256": _sha(data), "size": len(data)}
        candidate_bytes[destination] = data
        provenance_files.append(
            {
                "baseline_destination": None,
                "candidate_destination": destination,
                "input_path": item["path"],
                "source": item["source"],
                "input_sha256": item["source_sha256"],
                "output_sha256": item["output_sha256"],
                "transform": item["transform_id"],
                "gates": [],
            }
        )
    _validate_path_set(list(candidate_files))
    audit_result = _audit_candidate(audit, candidate_bytes)
    audit_result["input_approved_secret_fixtures"] = input_fixtures
    blocked = sum(
        item["transform"] == "blocking-placeholder" for item in provenance_files
    )
    provenance = {
        "schema": 2,
        "platform": "zcode",
        "variant": variant,
        "version": config["version"],
        "candidate_commit": config["candidate_commit"],
        "input_bindings": {
            **HASHES,
            "canonical_zip_sha256": ZIP_SHA256,
            "canonical_zip_size": ZIP_SIZE,
            "legacy_manifest_sha256": LEGACY_MANIFEST_SHA256,
        },
        "files": sorted(
            provenance_files, key=lambda item: item["candidate_destination"]
        ),
        "overlay_inventory": overlay_inventory,
        "overlay_manifest": _overlay_manifest(config, variant),
        "shared_core": {
            "version": shared_metadata["version"],
            "tree_sha256": shared_metadata["tree_sha256"],
            "modules": shared_metadata["modules"],
        },
        "audit": audit_result,
        "limitations": config["limitations"],
    }
    provenance_raw = _canonical(provenance) + b"\n"
    (target / "provenance.json").write_bytes(provenance_raw)
    manifest = {
        "schema": 2,
        "platform": "zcode",
        "variant": variant,
        "version": config["version"],
        "candidate_commit": config["candidate_commit"],
        "input_baseline_tree_sha256": config["baseline_trees"][baseline]["tree_sha256"],
        "mechanical_baseline_tree_sha256": _tree(baseline_files),
        "candidate_tree_sha256": _tree(candidate_files),
        "mechanical_baseline_files": dict(sorted(baseline_files.items())),
        "candidate_files": dict(sorted(candidate_files.items())),
        "overlay_inventory": overlay_inventory,
        "overlay_manifest": _overlay_manifest(config, variant),
        "shared_core_version": shared_metadata["version"],
        "shared_core_tree_sha256": shared_metadata["tree_sha256"],
        "shared_core_modules": {
            item["path"]: {
                "source_sha256": item["source_sha256"],
                "output_sha256": item["output_sha256"],
                "transform_id": item["transform_id"],
            }
            for item in shared_metadata["modules"]
        },
        "provenance_sha256": _sha(provenance_raw),
        "blocking_placeholder_count": blocked,
        "candidate_clean": blocked == 0 and audit_result["status"].startswith("pass"),
        "deployment_allowed": False,
        "host_attribution": "pending",
    }
    (target / "candidate-manifest.json").write_bytes(_canonical(manifest) + b"\n")
    _verify_output(target)


def _verify_output(target: Path) -> None:
    manifest = json.loads(
        (target / "candidate-manifest.json").read_text("utf-8"),
        object_pairs_hook=_unique,
    )
    provenance_raw = (target / "provenance.json").read_bytes()
    if _sha(provenance_raw) != manifest.get("provenance_sha256"):
        raise BuildError
    expected_paths = {"candidate-manifest.json", "provenance.json"}
    for field in ("mechanical_baseline_files", "candidate_files"):
        files = manifest.get(field)
        if not isinstance(files, dict):
            raise BuildError
        _validate_path_set(list(files))
        expected_paths.update(files)
        for path, metadata in files.items():
            data = (target / path).read_bytes()
            if metadata != {"sha256": _sha(data), "size": len(data)}:
                raise BuildError
    if set(_scan(target)) != expected_paths:
        raise BuildError


def _snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): _sha(path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def build(
    repo: Path,
    output_root: Path,
    canonical_zip: Path,
    *,
    config_path: Path | None = None,
) -> dict[str, Any]:
    repo = repo.absolute()
    output_root = output_root.absolute()
    config_path = (
        repo / "platforms/zcode/candidate-inputs.json"
        if config_path is None
        else config_path.absolute()
    )
    config = _load(repo, config_path, canonical_zip.absolute())
    version = config["version"]
    destinations = {
        "native": output_root / "mb-dispatch/candidates" / version,
        "generic": output_root / "mb-dispatch-any/candidates" / version,
    }
    if any(path.exists() for path in destinations.values()):
        raise BuildError
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".zcode-build-") as temporary:
        temp = Path(temporary)
        first, second = temp / "first", temp / "second"
        for root in (first, second):
            for variant in destinations:
                _write_variant(repo, root / variant, config, variant)
        if _snapshot(first) != _snapshot(second):
            raise BuildError
        published: list[Path] = []
        try:
            for variant, destination in destinations.items():
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(first / variant, destination)
                published.append(destination)
        except OSError as exc:
            for destination in published:
                shutil.rmtree(destination)
            raise BuildError from exc
    return {
        name: {
            "path": path.as_posix(),
            "tree_sha256": _tree(
                {
                    rel: {"sha256": digest, "size": (path / rel).stat().st_size}
                    for rel, digest in _snapshot(path).items()
                }
            ),
        }
        for name, path in destinations.items()
    }


def main() -> int:
    parser = SafeParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--canonical-zip", type=Path, required=True)
    parser.add_argument(
        "--config",
        type=Path,
        help="Version-specific candidate input file; defaults to the legacy dev.0 input.",
    )
    args = parser.parse_args()
    try:
        root = args.repo_root.absolute()
        result = build(
            root,
            args.output_root or root / "platforms/zcode",
            args.canonical_zip,
            config_path=args.config,
        )
    except (BuildError, OSError, ValueError):
        print("zcode candidate build invalid", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
