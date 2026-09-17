#!/usr/bin/env python3
"""Run hash-bound offline UAT against the checked-in ZCode candidates."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import math
import os
import py_compile
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

sys.dont_write_bytecode = True

GATES = (
    "manifest",
    "schema_compatibility",
    "adapt_anchors",
    "compile",
    "unit",
    "selftest",
    "package_safety_reproducibility",
    "discovery",
    "fault_uat",
)
VARIANTS = {
    "native": "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0",
    "generic": "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0",
}
MANIFEST_KEYS = {
    "blocking_placeholder_count",
    "candidate_clean",
    "candidate_commit",
    "candidate_files",
    "candidate_tree_sha256",
    "deployment_allowed",
    "host_attribution",
    "input_baseline_tree_sha256",
    "mechanical_baseline_files",
    "mechanical_baseline_tree_sha256",
    "overlay_inventory",
    "overlay_manifest",
    "platform",
    "provenance_sha256",
    "schema",
    "shared_core_modules",
    "shared_core_tree_sha256",
    "shared_core_version",
    "variant",
    "version",
}
PROVENANCE_KEYS = {
    "audit",
    "candidate_commit",
    "files",
    "input_bindings",
    "limitations",
    "overlay_inventory",
    "overlay_manifest",
    "platform",
    "schema",
    "shared_core",
    "variant",
    "version",
}
DRIVER_GATES = {
    "schema_compatibility",
    "adapt_anchors",
    "unit",
    "selftest",
    "discovery",
    "fault_uat",
}
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_SAFE_INTEGER = 2**53 - 1
REPARSE_POINT = 0x400
HEX = frozenset("0123456789abcdef")
CORE_MODULES = (
    "__init__.py",
    "_activation_macos.py",
    "_activation_windows.py",
    "activation.py",
    "identity.py",
    "packaging.py",
    "provider_routing.py",
    "state.py",
)
SCRATCH_ROOT = Path(tempfile.gettempdir()).resolve()


class UatError(ValueError):
    """A fixed fail-closed UAT error."""


def _temporary_directory(prefix: str):
    """Create run-scoped scratch space under the short system temp root."""
    return tempfile.TemporaryDirectory(prefix=prefix, dir=SCRATCH_ROOT)


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        del message
        self.exit(2, "zcode offline uat invalid\n")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise UatError("duplicate JSON key")
        result[key] = value
    return result


def _ijson(value: Any, *, depth: int = 0) -> Any:
    if depth > 64:
        raise UatError("JSON nesting limit exceeded")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise UatError("integer outside I-JSON range")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise UatError("non-finite JSON number")
        return value
    if isinstance(value, str):
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise UatError("non-Unicode-scalar string")
        return value
    if isinstance(value, list):
        return [_ijson(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise UatError("non-string JSON key")
            checked_key = _ijson(key, depth=depth + 1)
            result[checked_key] = _ijson(item, depth=depth + 1)
        return result
    raise UatError("unsupported JSON value")


def _read_json(path: Path) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise UatError("JSON unavailable") from exc
    if not raw or len(raw) > MAX_JSON_BYTES or raw.startswith(b"\xef\xbb\xbf"):
        raise UatError("JSON encoding or size rejected")

    def reject_constant(value: str) -> None:
        del value
        raise UatError("non-finite JSON number")

    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UatError("invalid JSON") from exc
    return _ijson(parsed)


def _write_json(path: Path, value: Any) -> None:
    encoded = json.dumps(
        _ijson(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())


def _strict(value: Any, keys: set[str], name: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise UatError(f"invalid {name}")
    return value


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _valid_sha(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX


def _safe_relative(value: Any) -> Path:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or ":" in value
        or unicodedata.normalize("NFC", value) != value
    ):
        raise UatError("unsafe path")
    path = Path(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise UatError("unsafe path")
    if any(
        part[-1] in {" ", "."} or any(ord(char) < 32 for char in part)
        for part in path.parts
    ):
        raise UatError("unsafe path")
    return path


def _inventory(root: Path, *, prefix: str = "") -> dict[str, dict[str, Any]]:
    if not root.is_dir() or root.is_symlink():
        raise UatError("candidate root invalid")
    files: dict[str, dict[str, Any]] = {}
    folded: set[str] = set()
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts:
            continue
        status = path.lstat()
        if (
            stat.S_ISLNK(status.st_mode)
            or getattr(status, "st_file_attributes", 0) & REPARSE_POINT
            or not (stat.S_ISDIR(status.st_mode) or stat.S_ISREG(status.st_mode))
        ):
            raise UatError("candidate special entry rejected")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            _safe_relative(relative)
            key = f"{prefix}/{relative}" if prefix else relative
            if key.casefold() in folded:
                raise UatError("candidate case collision")
            folded.add(key.casefold())
            raw = path.read_bytes()
            files[key] = {"sha256": _sha(raw), "size": len(raw)}
    return files


def _tree(files: dict[str, dict[str, Any]]) -> str:
    return _sha(
        json.dumps(
            dict(sorted(files.items())), sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _archive(root: Path, target: Path) -> str:
    # Case-fold sort matches the Windows-built release archives (case-insensitive
    # path order). Plain sorted() on macOS puts "SKILL.md" before "meta_...".
    files = sorted(
        (
            path
            for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        ),
        key=lambda path: path.relative_to(root).as_posix().casefold(),
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            info = zipfile.ZipInfo(
                path.relative_to(root).as_posix(), (1980, 1, 1, 0, 0, 0)
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0  # match historical Windows-built archives
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes())
    return _file_sha(target)


def _validate_request(value: Any) -> dict[str, Any]:
    value = _strict(
        value,
        {
            "schema_version",
            "platform",
            "run_id",
            "timeout_seconds",
            "candidate_source_commit",
            "candidates",
        },
        "input",
    )
    if value["schema_version"] != 1 or value["platform"] != "zcode":
        raise UatError("unsupported input")
    try:
        run_id = str(uuid.UUID(value["run_id"]))
    except (ValueError, TypeError, AttributeError) as exc:
        raise UatError("invalid run id") from exc
    if run_id != value["run_id"]:
        raise UatError("noncanonical run id")
    timeout = value["timeout_seconds"]
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise UatError("invalid timeout")
    commit = value["candidate_source_commit"]
    if not isinstance(commit, str) or len(commit) != 40 or set(commit) > HEX:
        raise UatError("invalid source commit")
    candidates = _strict(
        value["candidates"], {"native", "generic"}, "candidate bindings"
    )
    for variant, record in candidates.items():
        record = _strict(
            record,
            {
                "candidate_tree_sha256",
                "manifest_sha256",
                "provenance_sha256",
                "archive_sha256",
            },
            f"{variant} binding",
        )
        if any(not _valid_sha(item) for item in record.values()):
            raise UatError("invalid candidate hash")
    return value


def _git_head(repository: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repository,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        raise UatError("source commit unavailable")
    return result.stdout.strip()


def _verify_candidate_source_commit(repository: Path, commit: str) -> None:
    paths = [VARIANTS["native"], VARIANTS["generic"]]
    exists = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"],
        cwd=repository,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=10,
        check=False,
    )
    unchanged = subprocess.run(
        ["git", "diff", "--quiet", commit, "--", *paths],
        cwd=repository,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=10,
        check=False,
    )
    listed = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", commit, "--", *paths],
        cwd=repository,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if (
        exists.returncode != 0
        or unchanged.returncode != 0
        or listed.returncode != 0
        or not listed.stdout.strip()
    ):
        raise UatError("candidate source commit binding mismatch")


def _observed_candidate_bindings(repository: Path) -> dict[str, dict[str, str]]:
    result = {}
    for variant in ("native", "generic"):
        release = repository / VARIANTS[variant]
        result[variant] = {
            "candidate_tree_sha256": _tree(
                _inventory(release / "candidate", prefix="candidate")
            ),
            "manifest_sha256": _file_sha(release / "candidate-manifest.json"),
            "provenance_sha256": _file_sha(release / "provenance.json"),
        }
    return result


def _expected_worker_bindings(request_bindings: dict[str, Any]) -> dict[str, Any]:
    return {
        variant: {
            key: request_bindings[variant][key]
            for key in (
                "candidate_tree_sha256",
                "manifest_sha256",
                "provenance_sha256",
            )
        }
        for variant in ("native", "generic")
    }


def _require_observed_bindings(
    repository: Path, request_bindings: dict[str, Any], phase: str
) -> None:
    if _observed_candidate_bindings(repository) != _expected_worker_bindings(
        request_bindings
    ):
        raise UatError(f"{phase} candidate binding mismatch")


def _snapshot_candidates(
    source_repository: Path,
    snapshot_repository: Path,
    request_bindings: dict[str, Any],
) -> None:
    _require_observed_bindings(source_repository, request_bindings, "source pre-copy")
    for variant in ("native", "generic"):
        source_release = source_repository / VARIANTS[variant]
        snapshot_release = snapshot_repository / VARIANTS[variant]
        snapshot_release.mkdir(parents=True)
        shutil.copytree(source_release / "candidate", snapshot_release / "candidate")
        shutil.copy2(
            source_release / "candidate-manifest.json",
            snapshot_release / "candidate-manifest.json",
        )
        shutil.copy2(
            source_release / "provenance.json", snapshot_release / "provenance.json"
        )
    _require_observed_bindings(source_repository, request_bindings, "source post-copy")
    _require_observed_bindings(snapshot_repository, request_bindings, "snapshot")


def _candidate_data(
    repository: Path, variant: str
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    release = repository / VARIANTS[variant]
    manifest = _strict(
        _read_json(release / "candidate-manifest.json"),
        MANIFEST_KEYS,
        "candidate manifest",
    )
    provenance = _strict(
        _read_json(release / "provenance.json"), PROVENANCE_KEYS, "candidate provenance"
    )
    return release, manifest, provenance


def _shared_core_records(
    repository: Path, variant: str, manifest: dict[str, Any], provenance: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    roots = (
        [
            repository
            / VARIANTS[variant]
            / "candidate/project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core"
        ]
        if variant == "native"
        else [
            repository / VARIANTS[variant] / "candidate/payload/mb_dispatch_core",
            repository
            / VARIANTS[variant]
            / "candidate/payload/mb-dispatch/scripts/mb_dispatch_core",
            repository / VARIANTS[variant] / "candidate/router-source/mb_dispatch_core",
        ]
    )
    declared = manifest["shared_core_modules"]
    provenance_core = _strict(
        provenance["shared_core"], {"version", "tree_sha256", "modules"}, "shared core"
    )
    provenance_modules = {}
    if not isinstance(provenance_core["modules"], list):
        raise UatError("shared core provenance invalid")
    for item in provenance_core["modules"]:
        item = _strict(
            item,
            {
                "path",
                "source",
                "source_sha256",
                "source_size",
                "output_sha256",
                "output_size",
                "transform_id",
            },
            "shared core module provenance",
        )
        provenance_modules[item["path"]] = {
            "source_sha256": item["source_sha256"],
            "output_sha256": item["output_sha256"],
            "transform_id": item["transform_id"],
        }
    if set(declared) != set(CORE_MODULES) or provenance_modules != declared:
        raise UatError("shared core declaration mismatch")
    observed_tree = None
    for root in roots:
        inventory = _inventory(root)
        if set(inventory) != set(CORE_MODULES):
            raise UatError("shared core inventory mismatch")
        for name, record in inventory.items():
            if record["sha256"] != declared[name]["output_sha256"]:
                raise UatError("shared core module hash mismatch")
        tree = _tree(inventory)
        if observed_tree is None:
            observed_tree = tree
        elif tree != observed_tree:
            raise UatError("shared core track mismatch")
    if (
        observed_tree != manifest["shared_core_tree_sha256"]
        or observed_tree != provenance_core["tree_sha256"]
    ):
        raise UatError("shared core tree mismatch")
    return observed_tree, declared


def _manifest_gate(repository: Path, request: dict[str, Any]) -> dict[str, Any]:
    source_commit = request["candidate_source_commit"]
    _verify_candidate_source_commit(repository, source_commit)
    result: dict[str, Any] = {
        "candidate_source_commit": source_commit,
        "candidates": {},
    }
    shared_trees: set[str] = set()
    shared_modules: dict[str, Any] | None = None
    for variant in ("native", "generic"):
        release, manifest, provenance = _candidate_data(repository, variant)
        binding = request["candidates"][variant]
        manifest_sha = _file_sha(release / "candidate-manifest.json")
        provenance_sha = _file_sha(release / "provenance.json")
        files = _inventory(release / "candidate", prefix="candidate")
        tree = _tree(files)
        if (
            manifest_sha != binding["manifest_sha256"]
            or provenance_sha != binding["provenance_sha256"]
            or tree != binding["candidate_tree_sha256"]
            or manifest["candidate_files"] != files
            or manifest["candidate_tree_sha256"] != tree
            or manifest["provenance_sha256"] != provenance_sha
            or manifest["platform"] != "zcode"
            or manifest["variant"] != variant
            or manifest["candidate_clean"] is not True
            or manifest["blocking_placeholder_count"] != 0
            or manifest["deployment_allowed"] is not False
            or provenance["platform"] != "zcode"
            or provenance["variant"] != variant
            or not str(provenance["audit"].get("status", "")).startswith("pass")
        ):
            raise UatError("candidate binding mismatch")
        actual_shared_tree, actual_shared_modules = _shared_core_records(
            repository, variant, manifest, provenance
        )
        shared_trees.add(actual_shared_tree)
        if shared_modules is None:
            shared_modules = actual_shared_modules
        elif shared_modules != actual_shared_modules:
            raise UatError("shared core module mismatch")
        result["candidates"][variant] = {
            "tree_sha256": tree,
            "manifest_sha256": manifest_sha,
            "provenance_sha256": provenance_sha,
            "manifest_commit_semantics": manifest["candidate_commit"],
        }
    if len(shared_trees) != 1:
        raise UatError("shared core tree mismatch")
    result["shared_core_tree_sha256"] = next(iter(shared_trees))
    result["shared_core_modules"] = shared_modules
    return result


def _clear_modules() -> None:
    names = {
        "adapt",
        "anyinit",
        "appserver",
        "corpus_auto_merge",
        "dispatch_mode",
        "gc",
        "hud",
        "huddata",
        "patrol",
        "precheck",
        "quota_state",
        "rebuild_runs",
        "spawn",
    }
    for name in tuple(sys.modules):
        if (
            name == "mb_dispatch_core"
            or name.startswith("mb_dispatch_core.")
            or name in names
        ):
            sys.modules.pop(name, None)


def _load_file(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise UatError("candidate module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _paths(repository: Path, variant: str) -> tuple[Path, Path]:
    candidate = repository / VARIANTS[variant] / "candidate"
    scripts = (
        candidate / "project/.zcode/skills/mb-dispatch/scripts"
        if variant == "native"
        else candidate / "payload/mb-dispatch/scripts"
    )
    return candidate, scripts


def _routing_data() -> dict[str, Any]:
    def pool(identifier: str, lane: str, bucket: str, model: str) -> dict[str, Any]:
        return {
            "pool_id": identifier,
            "lane": lane,
            "quota_bucket_id": bucket,
            "provider": "provider",
            "model": model,
            "api": "https://api.example/v1",
            "reasoning_effort": "high",
            "service_tier": "priority",
            "argv": ["client"],
        }

    return {
        "schema": "mb-dispatch-provider-routing-v1",
        "platform": "zcode",
        "pools": [
            pool("strong-a", "strong", "a", "model-a"),
            pool("strong-b", "strong", "b", "model-b"),
            pool("flash-a", "flash", "c", "model-c"),
        ],
        "lanes": {"strong": ["strong-a", "strong-b"], "flash": ["flash-a"]},
        "transitions": {"strong": "flash"},
        "max_attempts": 3,
        "cooldown_seconds": 60,
        "lease_seconds": 30,
    }


def _load_native(repository: Path) -> tuple[Path, Path, Any, Any, Any, Any]:
    _clear_modules()
    candidate, scripts = _paths(repository, "native")
    sys.path.insert(0, str(scripts))
    try:
        identity = importlib.import_module("mb_dispatch_core.identity")
        state = importlib.import_module("mb_dispatch_core.state")
        routing = importlib.import_module("mb_dispatch_core.provider_routing")
        packaging = importlib.import_module("mb_dispatch_core.packaging")
    finally:
        sys.path.remove(str(scripts))
    return candidate, scripts, identity, state, routing, packaging


def _driver_schema(repository: Path) -> dict[str, Any]:
    _, _, _, state, routing, _ = _load_native(repository)
    values = {
        "state_schema_version": state.SCHEMA_USER_VERSION,
        "writer_version": state.WRITER_VERSION,
        "writer_min_version": state.WRITER_MIN_VERSION,
        "writer_max_version": state.WRITER_MAX_VERSION,
        "routing_schema": routing.CONFIG_SCHEMA,
    }
    if values != {
        "state_schema_version": 1,
        "writer_version": 1,
        "writer_min_version": 1,
        "writer_max_version": 1,
        "routing_schema": "mb-dispatch-provider-routing-v1",
    }:
        raise UatError("writer compatibility failed")
    return values


def _driver_adapt(repository: Path) -> dict[str, Any]:
    candidate, scripts = _paths(repository, "generic")
    _clear_modules()
    sys.path.insert(0, str(scripts))
    try:
        routing = importlib.import_module("mb_dispatch_core.provider_routing")
        adapt = _load_file("adapt", candidate / "payload/adapt.py")
        normalized = adapt.adapt(json.dumps(_routing_data()).encode())
        config = routing.load_config(normalized)
        try:
            adapt.adapt(b'{"schema":1,"schema":1}')
        except adapt.AdaptError:
            duplicate_rejected = True
        else:
            duplicate_rejected = False
    finally:
        sys.path.remove(str(scripts))
    if not duplicate_rejected or tuple(config.lanes["strong"]) != (
        "strong-a",
        "strong-b",
    ):
        raise UatError("adapt behavior failed")
    return {"normalized_pools": len(config.pools), "duplicate_rejected": True}


def _driver_unit(repository: Path) -> dict[str, Any]:
    candidate, scripts, identity, state, routing, _ = _load_native(repository)
    sys.path.insert(0, str(scripts))
    try:
        hud = importlib.import_module("hud")
        spawn = importlib.import_module("spawn")
        appserver = importlib.import_module("appserver")
    finally:
        sys.path.remove(str(scripts))
    required = (
        hud.clamp_position,
        hud.selftest,
        spawn.execute_route,
        appserver.record_status,
        routing.execute,
        state.StateStore.create,
    )
    if not all(callable(item) for item in required):
        raise UatError("candidate interface missing")
    if hud.clamp_position(90, 90, 20, 20, 100, 80) != (80, 60):
        raise UatError("native HUD behavior failed")
    site = identity.parse_site_identity(
        "https://example.com/owner/repo", platform="zcode"
    )
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    config = routing.load_config(json.dumps(_routing_data()))
    capabilities = _routing_matrix(identity, routing, config, namespace)
    pool = config.pools["strong-a"]
    request = routing.RouteRequest(
        "strong",
        pool.provider,
        pool.model,
        pool.api,
        pool.reasoning_effort,
        pool.service_tier,
    )
    with (
        _temporary_directory("zcode-uat-state-") as temporary,
        state.StateStore.create(Path(temporary), namespace) as store,
    ):
        with store.transaction() as transaction:
            transaction.put("metrics", "unit", {"ok": True})
        if store.get("metrics", "unit") != {"ok": True}:
            raise UatError("candidate state behavior failed")
        decision = spawn.execute_route(
            store,
            config,
            capabilities,
            request,
            "uat-unit-route",
            lambda spec: routing.AttemptResult(
                True,
                200,
                "none",
                _verified_report(routing, spec),
                "uat-unit-session",
            ),
            now=__import__("datetime").datetime(
                2026, 9, 14, tzinfo=__import__("datetime").timezone.utc
            ),
        )
        if (
            decision.outcome != "selected"
            or decision.resolved is None
            or decision.resolved.pool_id != "strong-a"
            or decision.actual is None
            or decision.actual.provider.status != "verified"
            or decision.actual.provider.value != pool.provider
            or decision.session_id != "uat-unit-session"
        ):
            raise UatError("native spawn routing contract failed")
        appserver.record_status(
            store,
            config,
            "uat-unit-route",
            model=pool.model,
            status="completed",
            decision=decision,
            now=__import__("datetime").datetime(
                2026, 9, 14, tzinfo=__import__("datetime").timezone.utc
            ),
        )
        recorded = store.get("runs", "native/appserver/uat-unit-route")
        if (
            not isinstance(recorded, dict)
            or recorded.get("status") != "completed"
            or recorded.get("model") != pool.model
            or recorded.get("decision", {}).get("actual", {}).get("provider")
            != {"status": "verified", "value": pool.provider}
        ):
            raise UatError("native appserver status contract failed")
    return {
        "required_callables": len(required),
        "native_candidate": candidate.relative_to(repository).as_posix(),
        "route_outcome": decision.outcome,
        "appserver_status": recorded["status"],
        "actual_provider": decision.actual.provider.value,
    }


def _driver_selftest(repository: Path) -> dict[str, Any]:
    trees_before = _observed_candidate_bindings(repository)
    _, scripts, _, _, _, _ = _load_native(repository)
    sys.path.insert(0, str(scripts))
    try:
        hud = importlib.import_module("hud")
        if hud.selftest(scripts) is not True:
            raise UatError("native selftest failed")
    finally:
        sys.path.remove(str(scripts))
    generic, generic_scripts = _paths(repository, "generic")
    _clear_modules()
    sys.path.insert(0, str(generic_scripts))
    try:
        mode = _load_file("dispatch_mode", generic_scripts / "dispatch_mode.py")
        router = _load_file("anyinit", generic / "router-source/anyinit.py")
        if mode.normalize("flash-everything") != "flash-everything":
            raise UatError("generic selftest failed")
        with _temporary_directory("zcode-uat-router-state-") as temporary:
            state_root = Path(temporary)
            state_before = _inventory(state_root)
            with mock.patch.object(router, "install", wraps=router.install) as install:
                try:
                    router.main(["install"])
                except RuntimeError as exc:
                    blocked = (
                        install.call_count == 1
                        and exc.__class__ is RuntimeError
                        and exc.args == (router.ERROR,)
                    )
                else:
                    blocked = False
            if _inventory(state_root) != state_before:
                raise UatError("router blocked command changed temporary state")
    finally:
        sys.path.remove(str(generic_scripts))
    if not blocked:
        raise UatError("router mutation was not blocked")
    if _observed_candidate_bindings(repository) != trees_before:
        raise UatError("router selftest changed candidate state")
    return {
        "native_hud": "passed",
        "generic_mode": "passed",
        "router_mutation": "blocked",
    }


def _host_matrix(identity: Any, routing: Any) -> Any:
    checks = {}
    now = "2026-09-14T00:00:00Z"
    for capability in identity.OS_REQUIRED_CAPABILITIES[
        routing.CURRENT_OPERATING_SYSTEM
    ]:
        evidence = identity.CapabilityEvidence.from_observation(
            capability=capability,
            operating_system=routing.CURRENT_OPERATING_SYSTEM,
            basis="behavior",
            kind="probe",
            observation={"ok": True},
            observed_at=now,
            source=f"evidence/{capability}.json",
        )
        checks[capability] = identity.CapabilityCheck("verified", evidence)
    return identity.CapabilityMatrix(routing.CURRENT_OPERATING_SYSTEM, checks)


def _routing_matrix(identity: Any, routing: Any, config: Any, namespace: Any) -> Any:
    checks = {}
    for pool_id, pool in config.pools.items():
        evidence = routing.CapabilityEvidence.from_observation(
            pool,
            operating_system=routing.CURRENT_OPERATING_SYSTEM,
            site_key=namespace.site_key,
            allowed_reasoning_efforts=(pool.reasoning_effort,),
            allowed_service_tiers=(pool.service_tier,),
            observed_at="2026-09-14T00:00:00Z",
            source=f"evidence/{pool_id}.json",
            observation={"ok": True},
        )
        checks[pool_id] = routing.CapabilityCheck("verified", evidence)
    return routing.RoutingCapabilityMatrix(
        routing.CURRENT_OPERATING_SYSTEM,
        namespace.site_key,
        checks,
        _host_matrix(identity, routing),
    )


def _not_reported(routing: Any) -> Any:
    return routing.ActualReport(
        routing.ActualField("provider", "not_reported"),
        routing.ActualField("model", "unsupported"),
        routing.ActualField("api", "not_reported"),
        routing.ActualField("reasoning_effort", "not_reported"),
        routing.ActualField("service_tier", "unsupported"),
    )


def _verified_report(routing: Any, pool: Any) -> Any:
    return routing.ActualReport(
        routing.ActualField("provider", "verified", pool.provider),
        routing.ActualField("model", "verified", pool.model),
        routing.ActualField("api", "verified", pool.api),
        routing.ActualField("reasoning_effort", "verified", pool.reasoning_effort),
        routing.ActualField("service_tier", "verified", pool.service_tier),
    )


def _driver_discovery(repository: Path) -> dict[str, Any]:
    _, _, _, _, _, packaging = _load_native(repository)
    results = {}
    for variant in ("native", "generic"):
        candidate, _ = _paths(repository, variant)
        with _temporary_directory("zcode-uat-discovery-manifest-") as temporary:
            source = Path(temporary) / "source"
            source.mkdir()
            (source / "marker.txt").write_text("zcode", encoding="utf-8")
            manifest = packaging.build_manifest(
                source,
                variant=variant,
                source_commit="0" * 40,
                version="0.2.0-dev.0",
            )
        if variant == "native":
            project = (candidate / "project").resolve()
            scan = (project / ".zcode/skills").resolve()
            skill = (scan / "mb-dispatch/SKILL.md").resolve()
            discovered = sorted(path.resolve() for path in scan.rglob("SKILL.md"))
            if discovered != [skill] or not skill.is_file():
                raise UatError("native discovery location mismatch")
            report = packaging.validate_discovery_layout(
                manifest,
                scan_root=scan,
                scan_roots=[scan],
                discovered_skills=[skill],
                payload_root=(candidate / "nonexistent-payload").resolve(),
                project_root=project,
            )
        else:
            scan = (candidate / "scan-root").resolve()
            payload = (candidate / "payload").resolve()
            skill = (scan / "mb-dispatch-any/SKILL.md").resolve()
            discovered = sorted(path.resolve() for path in candidate.rglob("SKILL.md"))
            if discovered != [skill] or not skill.is_file():
                raise UatError("generic discovery location mismatch")
            if (payload / "mb-dispatch/SKILL.md").exists():
                raise UatError("generic payload became discoverable")
            report = packaging.validate_discovery_layout(
                manifest,
                scan_root=scan,
                scan_roots=[scan],
                discovered_skills=[skill],
                payload_root=payload,
                router_skill=skill,
            )
        if report != {
            "schema": 1,
            "platform": "zcode",
            "variant": variant,
            "discoverable_skill_count": 1,
            "payload_outside_scan_roots": True,
            "deployment_allowed": False,
        }:
            raise UatError("discovery report mismatch")
        results[variant] = skill.relative_to(candidate).as_posix()
    return results


def _driver_faults(repository: Path) -> dict[str, Any]:
    _, _, identity, state, routing, packaging = _load_native(repository)
    outcomes: dict[str, str] = {}
    if os.name == "nt":
        windows = importlib.import_module("mb_dispatch_core._activation_windows")
        with _temporary_directory("zcode-uat-pointer-") as temporary:
            root = Path(temporary)
            source = root / "new"
            target = root / "current"
            source.write_text("new")
            target.write_text("old")
            error = OSError("blocked")
            error.winerror = 5
            with mock.patch.object(windows.os, "replace", side_effect=error):
                try:
                    windows.replace_with_retry(
                        source, target, attempts=2, delay=0, sleep=lambda _: None
                    )
                except windows.AdapterError:
                    pass
                else:
                    raise UatError("replace fault accepted")
            if target.read_text() != "old":
                raise UatError("old pointer not preserved")
    else:
        activation = importlib.import_module("mb_dispatch_core._activation_macos")
        if not callable(activation.replace_with_retry):
            raise UatError("replace adapter missing")
    outcomes["pointer_replacement"] = "passed"

    site = identity.parse_site_identity(
        "https://example.com/owner/repo", platform="zcode"
    )
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    with _temporary_directory("zcode-uat-ledger-") as temporary:
        root = Path(temporary)
        with (
            state.StateStore.create(root, namespace, retry_attempts=1) as first,
            state.StateStore.open(root, namespace, retry_attempts=1) as second,
        ):
            with first.transaction() as transaction:
                transaction.put("runs", "holder", True)
                try:
                    with second.transaction():
                        raise UatError("contended writer entered")
                except state.StateError:
                    outcomes["lock_contention"] = "passed"
            try:
                with first.transaction() as transaction:
                    transaction.put("runs", "crash", True)
                    raise RuntimeError("injected writer crash")
            except RuntimeError:
                pass
            if first.get("runs", "crash") is not None:
                raise UatError("writer crash committed")
            outcomes["sqlite_writer_crash"] = "passed"
        imports = root / "imports"
        imports.mkdir()
        corrupt = imports / "legacy.json"
        corrupt.write_text('{"x":1,"x":2}')
        try:
            state.observe_import_source(corrupt, source_root=imports)
        except state.StateError:
            outcomes["legacy_import"] = "passed"
        else:
            raise UatError("corrupt import accepted")

        config = routing.load_config(json.dumps(_routing_data()))
        capabilities = _routing_matrix(identity, routing, config, namespace)
        request_pool = config.pools["strong-a"]
        request = routing.RouteRequest(
            "strong",
            request_pool.provider,
            request_pool.model,
            request_pool.api,
            request_pool.reasoning_effort,
            request_pool.service_tier,
        )
        routing_root = root / "routing"
        routing_root.mkdir()
        with state.StateStore.create(routing_root, namespace) as store:
            seen = []

            def attempt(spec: Any) -> Any:
                seen.append(spec.pool_id)
                if len(seen) == 1:
                    return routing.AttemptResult(
                        False, 429, "rate_limit", _not_reported(routing)
                    )
                return routing.AttemptResult(True, 200, "none", _not_reported(routing))

            decision = routing.execute(
                store,
                config,
                capabilities,
                request,
                "uat-failover",
                attempt,
                now=__import__("datetime").datetime(
                    2026, 9, 14, tzinfo=__import__("datetime").timezone.utc
                ),
            )
            if (
                seen != ["strong-a", "strong-b"]
                or decision.resolved.pool_id != "strong-b"
            ):
                raise UatError("429 failover failed")
        outcomes["provider_failover"] = "passed"

    try:
        packaging.validate_archive_path("../escape")
    except packaging.PackagingError:
        outcomes["package_rejection"] = "passed"
    else:
        raise UatError("malicious package path accepted")

    generic, _ = _paths(repository, "generic")
    with _temporary_directory("zcode-uat-fault-manifest-") as temporary:
        source = Path(temporary) / "source"
        source.mkdir()
        (source / "marker.txt").write_text("zcode", encoding="utf-8")
        manifest = packaging.build_manifest(
            source,
            variant="generic",
            source_commit="0" * 40,
            version="0.2.0-dev.0",
        )
    scan = (generic / "scan-root").resolve()
    payload = (generic / "payload").resolve()
    skill = (scan / "mb-dispatch-any/SKILL.md").resolve()
    try:
        packaging.validate_discovery_layout(
            manifest,
            scan_root=scan,
            scan_roots=[scan],
            discovered_skills=[skill, skill],
            payload_root=payload,
            router_skill=skill,
        )
    except packaging.PackagingError:
        outcomes["discovery_collision"] = "passed"
    else:
        raise UatError("discovery collision accepted")
    return outcomes


DRIVERS = {
    "schema_compatibility": _driver_schema,
    "adapt_anchors": _driver_adapt,
    "unit": _driver_unit,
    "selftest": _driver_selftest,
    "discovery": _driver_discovery,
    "fault_uat": _driver_faults,
}
DRIVER_DETAIL_KEYS = {
    "schema_compatibility": {
        "state_schema_version",
        "writer_version",
        "writer_min_version",
        "writer_max_version",
        "routing_schema",
    },
    "adapt_anchors": {"normalized_pools", "duplicate_rejected"},
    "unit": {
        "required_callables",
        "native_candidate",
        "route_outcome",
        "appserver_status",
        "actual_provider",
    },
    "selftest": {"native_hud", "generic_mode", "router_mutation"},
    "discovery": {"native", "generic"},
    "fault_uat": {
        "pointer_replacement",
        "lock_contention",
        "sqlite_writer_crash",
        "legacy_import",
        "provider_failover",
        "package_rejection",
        "discovery_collision",
    },
}


def _driver_main(
    gate: str, nonce: str, repository: Path, result: Path, bindings_raw: str
) -> int:
    try:
        if (
            gate not in DRIVER_GATES
            or not repository.is_absolute()
            or not result.is_absolute()
        ):
            raise UatError("invalid driver request")
        resolved_result = result.resolve()
        resolved_result.relative_to(Path(tempfile.gettempdir()).resolve())
        if not resolved_result.parent.name.startswith("zcode-uat-driver-"):
            raise UatError("unsafe driver result path")
        bindings = _strict(
            _ijson(json.loads(bindings_raw, object_pairs_hook=_unique)),
            {"native", "generic"},
            "driver candidate binding",
        )
        for variant in ("native", "generic"):
            _strict(
                bindings[variant],
                {"candidate_tree_sha256", "manifest_sha256", "provenance_sha256"},
                "driver variant binding",
            )
            if any(not _valid_sha(value) for value in bindings[variant].values()):
                raise UatError("invalid driver candidate binding")
        if _observed_candidate_bindings(repository) != bindings:
            raise UatError("driver pre-execution candidate binding mismatch")
        details = DRIVERS[gate](repository)
        if _observed_candidate_bindings(repository) != bindings:
            raise UatError("driver post-execution candidate binding mismatch")
        _write_json(
            resolved_result,
            {
                "schema_version": 1,
                "gate": gate,
                "nonce": nonce,
                "status": "passed",
                "warnings": [],
                "candidate_bindings": bindings,
                "driver_sha256": _file_sha(Path(__file__)),
                "details": details,
            },
        )
    except Exception:  # noqa: BLE001 - driver fails closed across candidate exceptions
        return 1
    return 0


def _run_driver(
    repository: Path, gate: str, request_bindings: dict[str, Any], timeout: int
) -> dict[str, Any]:
    nonce = uuid.uuid4().hex
    driver_hash = _file_sha(Path(__file__))
    bindings = _expected_worker_bindings(request_bindings)
    if _observed_candidate_bindings(repository) != bindings:
        raise UatError("parent pre-execution candidate binding mismatch")
    with _temporary_directory("zcode-uat-driver-") as temporary:
        result = Path(temporary) / "result.json"
        command = [
            sys.executable,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "--driver",
            gate,
            nonce,
            str(repository),
            str(result),
            json.dumps(bindings, sort_keys=True, separators=(",", ":")),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=temporary,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                    "TEMP": temporary,
                    "TMP": temporary,
                    "TMPDIR": temporary,
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
        except subprocess.TimeoutExpired as exc:
            raise UatError("gate timeout") from exc
        if completed.returncode != 0:
            raise UatError("gate non-zero exit")
        if not result.is_file():
            raise UatError("gate result missing")
        value = _strict(
            _read_json(result),
            {
                "schema_version",
                "gate",
                "nonce",
                "status",
                "warnings",
                "candidate_bindings",
                "driver_sha256",
                "details",
            },
            "driver result",
        )
        if value != {
            **value,
            "schema_version": 1,
            "gate": gate,
            "nonce": nonce,
            "status": "passed",
            "warnings": [],
            "candidate_bindings": bindings,
            "driver_sha256": driver_hash,
        } or not isinstance(value["details"], dict):
            raise UatError("gate result binding mismatch")
        if set(value["details"]) != DRIVER_DETAIL_KEYS[gate]:
            raise UatError("gate result binding mismatch")
        if _observed_candidate_bindings(repository) != bindings:
            raise UatError("parent post-execution candidate binding mismatch")
        return value["details"]


def _compile_gate(repository: Path) -> dict[str, Any]:
    count = 0
    with _temporary_directory("zcode-uat-pyc-") as temporary:
        for variant in ("native", "generic"):
            candidate, _ = _paths(repository, variant)
            for source in candidate.rglob("*.py"):
                py_compile.compile(
                    str(source),
                    cfile=str(Path(temporary) / f"{count}.pyc"),
                    doraise=True,
                )
                count += 1
    if count == 0:
        raise UatError("no candidate Python sources")
    return {"compiled_files": count}


def _package_gate(repository: Path, request: dict[str, Any]) -> dict[str, Any]:
    results = {}
    with _temporary_directory("zcode-uat-archives-") as temporary:
        for variant in ("native", "generic"):
            candidate, _ = _paths(repository, variant)
            first = _archive(candidate, Path(temporary) / f"{variant}-1.zip")
            second = _archive(candidate, Path(temporary) / f"{variant}-2.zip")
            if (
                first != second
                or first != request["candidates"][variant]["archive_sha256"]
            ):
                raise UatError("archive binding mismatch")
            results[variant] = first
    return results


def _execute_snapshot_gates(
    snapshot: Path, request: dict[str, Any], manifest_details: dict[str, Any]
) -> list[dict[str, Any]]:
    gates = []
    for index, gate in enumerate(GATES, 1):
        gate_started = time.monotonic()
        if gate == "manifest":
            details = manifest_details
        elif gate == "compile":
            details = _compile_gate(snapshot)
        elif gate == "package_safety_reproducibility":
            details = _package_gate(snapshot, request)
        else:
            details = _run_driver(
                snapshot, gate, request["candidates"], request["timeout_seconds"]
            )
        gates.append(
            {
                "index": index,
                "name": gate,
                "status": "passed",
                "warnings": [],
                "duration_ms": max(0, round((time.monotonic() - gate_started) * 1000)),
                "details": details,
            }
        )
    return gates


@contextmanager
def _snapshot_workspace():
    """Yield this run's candidate snapshot under the short system temp root."""
    directory: Path | None = None
    with _temporary_directory("zcode-uat-snapshot-") as temporary:
        directory = Path(temporary).resolve()
        if directory.parent != SCRATCH_ROOT:
            raise UatError("candidate snapshot root mismatch")
        yield directory / "repository"
    if directory.exists():
        raise UatError("candidate snapshot cleanup failed")


def run(
    input_path: Path, output_path: Path, *, repository: Path | None = None
) -> dict[str, Any]:
    started = time.monotonic()
    repository = (repository or Path(__file__).parents[1]).resolve()
    output = output_path.resolve()
    try:
        output.relative_to(repository)
    except ValueError as exc:
        raise UatError("output escapes repository") from exc
    request = _validate_request(_read_json(input_path))
    try:
        manifest_details = _manifest_gate(repository, request)
    except UatError:
        result = {
            "schema_version": 1,
            "platform": "zcode",
            "run_id": request["run_id"],
            "status": "blocked",
            "release_acceptance": "blocked",
            "deployment_allowed": False,
            "gates": [],
            "bindings": {},
            "pending": ["candidate_prerequisite_binding"],
            "duration_ms": max(0, round((time.monotonic() - started) * 1000)),
        }
        _write_json(output, result)
        return result
    with _snapshot_workspace() as snapshot:
        _snapshot_candidates(repository, snapshot, request["candidates"])
        gates = _execute_snapshot_gates(snapshot, request, manifest_details)
    result = {
        "schema_version": 1,
        "platform": "zcode",
        "run_id": request["run_id"],
        "status": "passed",
        "release_acceptance": "blocked",
        "deployment_allowed": False,
        "gates": gates,
        "bindings": {
            "candidate_source_commit": request["candidate_source_commit"],
            "driver_sha256": _file_sha(Path(__file__)),
            "candidates": request["candidates"],
            "shared_core_tree_sha256": manifest_details["shared_core_tree_sha256"],
            "shared_core_modules": manifest_details["shared_core_modules"],
        },
        "pending": [
            "real_zcode_isolation_and_discovery",
            "local_fake_provider_canary",
            "macos_real_machine_validation",
            "independent_final_review",
        ],
        "duration_ms": max(0, round((time.monotonic() - started) * 1000)),
    }
    _write_json(output, result)
    return result


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["--driver"]:
        if len(arguments) != 6:
            return 2
        return _driver_main(
            arguments[1],
            arguments[2],
            Path(arguments[3]),
            Path(arguments[4]),
            arguments[5],
        )
    parser = SafeParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(arguments)
    if args.output.exists():
        print("zcode offline uat failed", file=sys.stderr)
        return 1
    try:
        result = run(args.input, args.output)
    except (UatError, OSError, py_compile.PyCompileError):
        print("zcode offline uat failed", file=sys.stderr)
        return 1
    if result["status"] != "passed":
        print("zcode offline uat blocked")
        return 1
    print("zcode offline uat passed (release blocked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
