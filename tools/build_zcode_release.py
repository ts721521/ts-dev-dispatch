#!/usr/bin/env python3
"""Build a deterministic, blocked ZCode release from versioned candidates."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mb_dispatch_core import packaging


class ReleaseBuildError(RuntimeError):
    pass


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
        + b"\n"
    )


def _tree(files: dict[str, dict[str, Any]]) -> str:
    return _sha(
        json.dumps(
            dict(sorted(files.items())), sort_keys=True, separators=(",", ":")
        ).encode("ascii")
    )


def _verify_candidate(
    candidate: Path, manifest: dict[str, Any], provenance_raw: bytes
) -> None:
    if _sha(provenance_raw) != manifest.get("provenance_sha256"):
        raise ReleaseBuildError("candidate provenance mismatch")
    try:
        provenance = json.loads(provenance_raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseBuildError("candidate provenance invalid") from exc
    if (
        provenance.get("platform") != "zcode"
        or provenance.get("variant") != manifest.get("variant")
        or provenance.get("version") != manifest.get("version")
        or provenance.get("candidate_commit") != manifest.get("candidate_commit")
    ):
        raise ReleaseBuildError("candidate provenance identity mismatch")
    expected = {"candidate-manifest.json", "provenance.json"}
    for field in ("mechanical_baseline_files", "candidate_files"):
        records = manifest.get(field)
        if not isinstance(records, dict):
            raise ReleaseBuildError("candidate inventory missing")
        expected.update(records)
        for relative, metadata in records.items():
            path = candidate / relative
            raw = path.read_bytes()
            if metadata != {"sha256": _sha(raw), "size": len(raw)}:
                raise ReleaseBuildError("candidate inventory mismatch")
    actual = {
        path.relative_to(candidate).as_posix()
        for path in candidate.rglob("*")
        if path.is_file()
    }
    if any(
        "__pycache__" in Path(relative).parts or relative.casefold().endswith(".pyc")
        for relative in actual
    ):
        raise ReleaseBuildError("candidate cache artifact rejected")
    if actual != expected or manifest.get("candidate_tree_sha256") != _tree(
        manifest["candidate_files"]
    ):
        raise ReleaseBuildError("candidate tree mismatch")


def _package_source_commit(candidate_commit: object) -> str:
    if candidate_commit == {"status": "pending", "value": "UNCOMMITTED"}:
        return "0" * 40
    if isinstance(candidate_commit, dict):
        candidate_commit = candidate_commit.get("value")
    if (
        isinstance(candidate_commit, str)
        and len(candidate_commit) == 40
        and all(character in "0123456789abcdef" for character in candidate_commit)
    ):
        return candidate_commit
    raise ReleaseBuildError("candidate source commit invalid")


def _binding_commit(value: str | None) -> dict[str, str]:
    if value is None:
        return {"status": "pending", "value": "UNCOMMITTED"}
    if len(value) != 40 or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise ReleaseBuildError("release binding commit invalid")
    return {"status": "bound", "value": value}


def _archive(
    root: Path,
    target: Path,
    *,
    variant: str,
    version: str,
    source_commit: str,
) -> tuple[str, int, dict[str, Any]]:
    if not root.is_dir() or root.is_symlink():
        raise ReleaseBuildError("candidate root invalid")
    try:
        manifest = packaging.build_manifest(
            root,
            variant=variant,
            version=version,
            source_commit=source_commit,
        )
        raw = packaging.build_reproducible_zip(root, manifest)
        target.write_bytes(raw)
        audited, _ = packaging.audit_zip(raw, _sha(raw))
    except (OSError, packaging.PackagingError) as exc:
        raise ReleaseBuildError("package archive invalid") from exc
    if audited != manifest:
        raise ReleaseBuildError("package manifest mismatch")
    return _sha(raw), len(raw), manifest


def build(
    repo: Path,
    *,
    version: str,
    output_root: Path | None = None,
    binding_commit: str | None = None,
) -> dict[str, Any]:
    if not version or any(
        char not in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz._+-"
        for char in version
    ):
        raise ReleaseBuildError("invalid version")
    repo = repo.resolve(strict=True)
    output_root = output_root or repo / "platforms/zcode/releases"
    destination = output_root / version
    if destination.exists() or destination.is_symlink():
        raise ReleaseBuildError("release already exists")
    candidates: dict[str, Any] = {}
    candidate_commit: object | None = None
    with tempfile.TemporaryDirectory(
        prefix=".zcode-release-", dir=output_root
    ) as temporary:
        staging = Path(temporary) / version
        staging.mkdir()
        for variant, skill in (
            ("native", "mb-dispatch"),
            ("generic", "mb-dispatch-any"),
        ):
            candidate = repo / f"platforms/zcode/{skill}/candidates/{version}"
            manifest_path = candidate / "candidate-manifest.json"
            provenance_path = candidate / "provenance.json"
            manifest_raw = manifest_path.read_bytes()
            provenance_raw = provenance_path.read_bytes()
            manifest = json.loads(manifest_raw)
            if (
                manifest.get("version") != version
                or manifest.get("platform") != "zcode"
                or manifest.get("variant") != variant
            ):
                raise ReleaseBuildError("candidate identity mismatch")
            _verify_candidate(candidate, manifest, provenance_raw)
            commit = manifest.get("candidate_commit")
            if candidate_commit is None:
                candidate_commit = commit
            elif candidate_commit != commit:
                raise ReleaseBuildError("candidate commit mismatch")
            archive_name = f"mb-dispatch-{variant}-{version}.zip"
            package_source_commit = _package_source_commit(commit)
            archive_sha, archive_size, package_manifest = _archive(
                candidate / "candidate",
                staging / archive_name,
                variant=variant,
                version=version,
                source_commit=package_source_commit,
            )
            candidates[variant] = {
                "release_id": f"zcode-{variant}-{version}",
                "candidate_tree_sha256": manifest["candidate_tree_sha256"],
                "manifest_sha256": _sha(manifest_raw),
                "provenance_sha256": _sha(provenance_raw),
                "archive_path": f"platforms/zcode/releases/{version}/{archive_name}",
                "archive_sha256": archive_sha,
                "archive_size": archive_size,
                "package_manifest_sha256": _sha(_canonical(package_manifest)),
                "package_source_commit": package_source_commit,
                "package_tree_sha256": package_manifest["tree_sha256"],
            }
        shared = json.loads(
            (
                repo / f"platforms/zcode/overlays/{version}/_shared/shared-core.json"
            ).read_text("utf-8")
        )
        release = {
            "schema_version": 2,
            "platform": "zcode",
            "target_operating_system": "windows",
            "version": version,
            "candidate_commit": candidate_commit,
            "binding_commit": _binding_commit(binding_commit),
            "release_tag": f"zcode-v{version}",
            "shared_core": {
                "version": shared["version"],
                "tree_sha256": shared["tree_sha256"],
            },
            "candidates": candidates,
            "installation_mode": "side-by-side-nondiscoverable-canary",
            "activation_allowed": False,
            "deployment_allowed": False,
            "release_acceptance": "blocked",
            "pending_live_gates": [
                "independent_review",
                "performance_acceptance",
                "real_zcode_loading_and_discovery",
                "zcode_only_deployment_roots_and_isolation",
                "local_fake_provider_canary",
                "legacy_writer_and_direct_resume_drain_proof",
                "explicit_live_execution_authorization",
            ],
        }
        (staging / "release-manifest.json").write_bytes(_canonical(release))
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, destination)
    return release


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--binding-commit")
    args = parser.parse_args(argv)
    try:
        result = build(
            args.repo_root,
            version=args.version,
            output_root=args.output_root,
            binding_commit=args.binding_commit,
        )
    except (OSError, ValueError, ReleaseBuildError):
        print("zcode release build invalid")
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
