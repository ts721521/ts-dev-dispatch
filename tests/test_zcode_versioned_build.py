from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

from tests.zcode_candidate_support import canonical_zip
from tools import zcode_deploy

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "platforms/zcode/candidate-inputs-0.2.0-dev.1.json"
EXPECTED_CANDIDATE_COMMIT = {
    "status": "bound",
    "value": "918b05d51bf14c369bf6b23c22312bf6f81c399d",
}
EXPECTED_RELEASE_BINDING_COMMIT = {
    "status": "bound",
    "value": "c78daad518b1fb0911f95503111d67aa1df1191c",
}
CANONICAL_ZIP = canonical_zip(ROOT)
SPEC = importlib.util.spec_from_file_location(
    "versioned_zcode_builder", ROOT / "tools/build_zcode_candidates.py"
)
builder = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(builder)
RELEASE_SPEC = importlib.util.spec_from_file_location(
    "versioned_zcode_release_builder", ROOT / "tools/build_zcode_release.py"
)
release_builder = importlib.util.module_from_spec(RELEASE_SPEC)
assert RELEASE_SPEC.loader is not None
RELEASE_SPEC.loader.exec_module(release_builder)


class VersionedZCodeBuildTests(unittest.TestCase):
    def test_builders_reject_python_cache_artifacts(self):
        with self.assertRaises(builder.BuildError):
            builder._safe_relative("candidate/__pycache__/module.pyc")
        with tempfile.TemporaryDirectory() as temporary:
            candidate = Path(temporary)
            payload = candidate / "SKILL.md"
            payload.write_text("skill", encoding="utf-8")
            cache = candidate / "__pycache__"
            cache.mkdir()
            (cache / "module.pyc").write_bytes(b"cache")
            provenance = {
                "platform": "zcode",
                "variant": "native",
                "version": "0.2.0-dev.1",
                "candidate_commit": {"status": "pending", "value": "UNCOMMITTED"},
            }
            provenance_raw = release_builder._canonical(provenance)
            (candidate / "provenance.json").write_bytes(provenance_raw)
            files = {
                "SKILL.md": {
                    "sha256": release_builder._sha(payload.read_bytes()),
                    "size": payload.stat().st_size,
                }
            }
            manifest = {
                **provenance,
                "provenance_sha256": release_builder._sha(provenance_raw),
                "mechanical_baseline_files": {},
                "candidate_files": files,
                "candidate_tree_sha256": release_builder._tree(files),
            }
            with self.assertRaisesRegex(
                release_builder.ReleaseBuildError, "cache artifact"
            ):
                release_builder._verify_candidate(candidate, manifest, provenance_raw)

    def test_dev0_paths_are_unchanged_from_head(self):
        import subprocess

        result = subprocess.run(
            [
                "git",
                "diff",
                "--exit-code",
                "HEAD",
                "--",
                "platforms/zcode/candidate-inputs.json",
                "platforms/zcode/overlays/0.2.0-dev.0",
                "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0",
                "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0",
                "platforms/zcode/releases/0.2.0-dev.0",
            ],
            check=False,
            cwd=ROOT,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout.decode(errors="replace"))

    def test_version_specific_config_builds_only_dev1(self):
        config = json.loads(CONFIG.read_text("utf-8"))
        self.assertEqual(config["version"], "0.2.0-dev.1")
        self.assertEqual(config["candidate_commit"], EXPECTED_CANDIDATE_COMMIT)
        short_root = ROOT if os.name == "nt" else None
        with tempfile.TemporaryDirectory(dir=short_root) as temporary:
            output = Path(temporary).resolve()
            result = builder.build(
                ROOT,
                output,
                CANONICAL_ZIP,
                config_path=CONFIG,
            )
            for variant, skill in (
                ("native", "mb-dispatch"),
                ("generic", "mb-dispatch-any"),
            ):
                self.assertIn(variant, result)
                self.assertTrue(
                    (
                        output
                        / skill
                        / "candidates/0.2.0-dev.1/candidate-manifest.json"
                    ).is_file()
                )
                self.assertFalse((output / skill / "candidates/0.2.0-dev.0").exists())

    def test_release_builder_is_deterministic_and_keeps_deployment_blocked(self):
        with (
            tempfile.TemporaryDirectory() as first,
            tempfile.TemporaryDirectory() as second,
        ):
            one = Path(first).resolve()
            two = Path(second).resolve()
            result = release_builder.build(ROOT, version="0.2.0-dev.1", output_root=one)
            release_builder.build(ROOT, version="0.2.0-dev.1", output_root=two)
            self.assertFalse(result["deployment_allowed"])
            self.assertFalse(result["activation_allowed"])
            self.assertEqual(
                result["installation_mode"],
                "side-by-side-nondiscoverable-canary",
            )
            self.assertEqual(result["release_acceptance"], "blocked")
            self.assertEqual(result["target_operating_system"], "windows")
            self.assertNotIn(
                "macos_real_machine_validation", result["pending_live_gates"]
            )
            self.assertEqual(result["candidate_commit"], EXPECTED_CANDIDATE_COMMIT)
            for variant in ("native", "generic"):
                name = f"mb-dispatch-{variant}-0.2.0-dev.1.zip"
                self.assertEqual(
                    (one / "0.2.0-dev.1" / name).read_bytes(),
                    (two / "0.2.0-dev.1" / name).read_bytes(),
                )

    def test_release_archives_install_without_switch_round_trip(self):
        short_root = ROOT if os.name == "nt" else None
        with tempfile.TemporaryDirectory(dir=short_root) as temporary:
            root = Path(temporary).resolve()
            repository = root / "repository"
            commit = {"status": "pending", "value": "UNCOMMITTED"}
            for variant, skill in (
                ("native", "mb-dispatch"),
                ("generic", "mb-dispatch-any"),
            ):
                candidate_root = (
                    repository / f"platforms/zcode/{skill}/candidates/0.2.0-dev.1"
                )
                payload = candidate_root / "candidate"
                payload.mkdir(parents=True)
                raw = f"---\nname: {skill}\n---\n".encode()
                (payload / "SKILL.md").write_bytes(raw)
                files = {
                    "candidate/SKILL.md": {
                        "sha256": release_builder._sha(raw),
                        "size": len(raw),
                    }
                }
                provenance = {
                    "platform": "zcode",
                    "variant": variant,
                    "version": "0.2.0-dev.1",
                    "candidate_commit": commit,
                }
                provenance_raw = release_builder._canonical(provenance)
                (candidate_root / "provenance.json").write_bytes(provenance_raw)
                manifest = {
                    "platform": "zcode",
                    "variant": variant,
                    "version": "0.2.0-dev.1",
                    "candidate_commit": commit,
                    "provenance_sha256": release_builder._sha(provenance_raw),
                    "mechanical_baseline_files": {},
                    "candidate_files": files,
                    "candidate_tree_sha256": release_builder._tree(files),
                }
                (candidate_root / "candidate-manifest.json").write_bytes(
                    release_builder._canonical(manifest)
                )
            shared = repository / "platforms/zcode/overlays/0.2.0-dev.1/_shared"
            shared.mkdir(parents=True)
            (shared / "shared-core.json").write_text(
                json.dumps({"version": "0.2.0-dev.1", "tree_sha256": "c" * 64}),
                encoding="utf-8",
            )
            output = root / "release-output"
            output.mkdir()
            release = release_builder.build(
                repository, version="0.2.0-dev.1", output_root=output
            )
            site = zcode_deploy.identity.parse_site_identity(
                "https://example.com/owner/repo", platform="zcode"
            )
            namespace = zcode_deploy.identity.derive_consumer_namespaces(
                site, "activation-v1"
            )["pointer"]
            product = root / "product"
            (product / "resources").mkdir(parents=True)
            app_asar = product / "resources" / "app.asar"
            build_info = product / "build-info.json"
            app_asar.write_bytes(b"zcode-app")
            build_info.write_bytes(b"zcode-build")
            for variant in ("native", "generic"):
                install_root = root / f"install-{variant}"
                install_root.mkdir()
                resolver_evidence = {
                    "zcode_build_sha256": hashlib.sha256(b"zcode-build").hexdigest(),
                    "zcode_build_info_path": str(build_info),
                    "app_asar_sha256": hashlib.sha256(b"zcode-app").hexdigest(),
                    "app_asar_path": str(app_asar),
                    "zcode_user_root": str(install_root),
                    "agents_root": str(root / "agents"),
                    "resolved_skill_root": str(install_root / "skills" / "mb-dispatch"),
                    "precedence": ["zcode_user_root", "agents_root"],
                }
                layout = zcode_deploy.prepare_layout(
                    install_root,
                    namespace,
                    codex_shared_root=root / "codex-shared",
                    resolver_evidence=resolver_evidence,
                    execute=True,
                )
                record = release["candidates"][variant]
                archive = (
                    output / "0.2.0-dev.1" / f"mb-dispatch-{variant}-0.2.0-dev.1.zip"
                )
                installed = zcode_deploy.install_without_switch(
                    archive,
                    record["archive_sha256"],
                    layout,
                    release_id=record["release_id"],
                    revision=1,
                    execute=True,
                    codex_shared_root=root / "codex-shared",
                    resolver_evidence=resolver_evidence,
                )
                self.assertEqual(installed.variant, variant)
                self.assertTrue((installed.directory / "MANIFEST.json").is_file())
                self.assertFalse(layout.pointer.exists())

    def test_checked_in_dev1_release_matches_fresh_release_build(self):
        checked = ROOT / "platforms/zcode/releases/0.2.0-dev.1"
        manifest = json.loads((checked / "release-manifest.json").read_text("utf-8"))
        self.assertEqual(manifest["version"], "0.2.0-dev.1")
        self.assertEqual(
            manifest["binding_commit"], EXPECTED_RELEASE_BINDING_COMMIT
        )
        self.assertFalse(manifest["deployment_allowed"])
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary).resolve()
            rebuilt = release_builder.build(
                ROOT,
                version="0.2.0-dev.1",
                output_root=output,
                binding_commit=EXPECTED_RELEASE_BINDING_COMMIT["value"],
            )
            self.assertEqual(manifest, rebuilt)
            for variant in ("native", "generic"):
                name = f"mb-dispatch-{variant}-0.2.0-dev.1.zip"
                checked_raw = (checked / name).read_bytes()
                self.assertEqual(
                    checked_raw,
                    (output / "0.2.0-dev.1" / name).read_bytes(),
                )
                package_manifest, _ = zcode_deploy.packaging.audit_zip(
                    checked_raw, manifest["candidates"][variant]["archive_sha256"]
                )
                self.assertEqual(
                    package_manifest["tree_sha256"],
                    manifest["candidates"][variant]["package_tree_sha256"],
                )

    def test_checked_in_release_installs_without_pointer_switch(self):
        checked = ROOT / "platforms/zcode/releases/0.2.0-dev.1"
        release = json.loads((checked / "release-manifest.json").read_text("utf-8"))
        short_parent = Path(ROOT.anchor) / "Temp" if os.name == "nt" else ROOT
        if not short_parent.is_dir():
            short_parent = ROOT
        with tempfile.TemporaryDirectory(dir=short_parent, prefix="z") as temporary:
            root = Path(temporary).resolve()
            site = zcode_deploy.identity.parse_site_identity(
                "https://example.com/owner/repo", platform="zcode"
            )
            namespace = zcode_deploy.identity.derive_consumer_namespaces(
                site, "activation-v1"
            )["pointer"]
            product = root / "p"
            (product / "resources").mkdir(parents=True)
            app_asar = product / "resources" / "app.asar"
            build_info = product / "build-info.json"
            app_asar.write_bytes(b"zcode-app")
            build_info.write_bytes(b"zcode-build")
            for variant in ("native", "generic"):
                install_root = root / variant
                install_root.mkdir()
                evidence = {
                    "zcode_build_sha256": hashlib.sha256(b"zcode-build").hexdigest(),
                    "zcode_build_info_path": str(build_info),
                    "app_asar_sha256": hashlib.sha256(b"zcode-app").hexdigest(),
                    "app_asar_path": str(app_asar),
                    "zcode_user_root": str(install_root),
                    "agents_root": str(root / "agents"),
                    "resolved_skill_root": str(install_root / "skills" / "mb-dispatch"),
                    "precedence": ["zcode_user_root", "agents_root"],
                }
                layout = zcode_deploy.prepare_layout(
                    install_root,
                    namespace,
                    codex_shared_root=root / "codex-shared",
                    resolver_evidence=evidence,
                    execute=True,
                )
                if os.name == "nt" and variant == "native":
                    reviewer_path = (
                        Path(r"C:\Users\admin\.zcode")
                        / "platform=zcode"
                        / "schema=activation-v1"
                        / f"site={namespace.site_key}"
                        / "releases"
                        / "zcode-native-0.2.0-dev.1"
                        / "zcode-install-12345678"
                        / ("zcode-" + "1" * 32)
                        / "project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core/_activation_macos.py"
                    )
                    self.assertGreaterEqual(len(str(reviewer_path)), 269)
                record = release["candidates"][variant]
                installed = zcode_deploy.install_without_switch(
                    checked / f"mb-dispatch-{variant}-0.2.0-dev.1.zip",
                    record["archive_sha256"],
                    layout,
                    release_id=record["release_id"],
                    revision=1,
                    execute=True,
                    codex_shared_root=root / "codex-shared",
                    resolver_evidence=evidence,
                )
                self.assertEqual(installed.tree_sha256, record["package_tree_sha256"])
                self.assertFalse(layout.pointer.exists())


if __name__ == "__main__":
    unittest.main()
