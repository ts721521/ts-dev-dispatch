import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tools import build_zcode_release, zcode_deploy

packaging = zcode_deploy.packaging


COMMIT = "1" * 40


class LeanZCodeInstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.zcode = self.root / "zcode"
        self.codex = self.root / "codex"
        self.codex.mkdir()

    def archive(self, marker="new", *, variant="native", nested=False):
        source = self.root / f"source-{marker}-{variant}-{nested}"
        payload = (
            source / "project" / ".zcode" / "skills" / "mb-dispatch"
            if nested
            else source
        )
        payload.mkdir(parents=True)
        (payload / "SKILL.md").write_text(f"# {marker}\n", encoding="utf-8")
        (payload / "marker.txt").write_text(marker, encoding="utf-8")
        scripts = payload / "scripts"
        core = scripts / "mb_dispatch_core"
        core.mkdir(parents=True)
        (scripts / "precheck.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        for name in ("identity.py", "state.py", "provider_routing.py"):
            (core / name).write_text("", encoding="utf-8")
        manifest = packaging.build_manifest(
            source, variant=variant, source_commit=COMMIT, version="1.0.0"
        )
        raw = packaging.build_reproducible_zip(source, manifest)
        path = self.root / f"{marker}-{variant}-{nested}.zip"
        path.write_bytes(raw)
        return path, hashlib.sha256(raw).hexdigest(), manifest

    def installed_marker(self):
        return (self.zcode / "skills" / "mb-dispatch" / "marker.txt").read_text(
            encoding="utf-8"
        )

    def test_roots_must_be_disjoint(self):
        for zcode, codex in (
            (self.zcode, self.zcode),
            (self.zcode, self.zcode / "codex"),
            (self.codex / "zcode", self.codex),
        ):
            with (
                self.subTest(zcode=zcode, codex=codex),
                self.assertRaises(zcode_deploy.DeploymentError),
            ):
                zcode_deploy.validate_roots(zcode, codex)

    def test_linked_root_is_rejected(self):
        self.zcode.mkdir()
        with (
            mock.patch.object(
                zcode_deploy.packaging, "_is_link_or_reparse", return_value=True
            ),
            self.assertRaisesRegex(zcode_deploy.DeploymentError, "links"),
        ):
            zcode_deploy.validate_roots(self.zcode, self.codex)

    def test_archive_digest_is_verified_before_mutation(self):
        archive, _, _ = self.archive()
        with self.assertRaises(zcode_deploy.DeploymentError):
            zcode_deploy.install_native(archive, "0" * 64, self.zcode, self.codex)
        self.assertFalse((self.zcode / "skills" / "mb-dispatch").exists())
        self.assertFalse((self.zcode / "skills" / ".mb-dispatch.new").exists())

    def test_generic_archive_is_rejected(self):
        archive, digest, _ = self.archive(variant="generic")
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "native"):
            zcode_deploy.install_native(archive, digest, self.zcode, self.codex)
        self.assertFalse((self.zcode / "skills" / "mb-dispatch").exists())
        self.assertFalse((self.zcode / "skills" / ".mb-dispatch.extract").exists())

    def test_first_install_supports_nested_native_package_and_orders_smokes(self):
        archive, digest, manifest = self.archive(nested=True)
        calls = []

        def discover(path):
            calls.append(("discover", path))
            return True

        def functional_smoke(path):
            calls.append(("functional", path))
            return True

        result = zcode_deploy.install_native(
            archive,
            digest,
            self.zcode,
            self.codex,
            discover=discover,
            functional_smoke=functional_smoke,
        )
        self.assertEqual([name for name, _ in calls], ["discover", "functional"])
        self.assertTrue(all(path == result.directory for _, path in calls))
        self.assertEqual(result.tree_sha256, manifest["tree_sha256"])
        self.assertIsNone(result.backup)
        self.assertEqual(self.installed_marker(), "new")

    def test_replacement_keeps_only_one_backup(self):
        first, first_digest, _ = self.archive("first")
        second, second_digest, _ = self.archive("second")
        third, third_digest, _ = self.archive("third")
        zcode_deploy.install_native(first, first_digest, self.zcode, self.codex)
        zcode_deploy.install_native(second, second_digest, self.zcode, self.codex)
        result = zcode_deploy.install_native(
            third, third_digest, self.zcode, self.codex
        )
        self.assertEqual(self.installed_marker(), "third")
        self.assertEqual(
            (result.backup / "marker.txt").read_text(encoding="utf-8"), "second"
        )
        self.assertEqual(
            [path.name for path in (self.zcode / "skills").glob("*.backup")],
            [".mb-dispatch.backup"],
        )

    def test_discovery_failure_restores_previous_version(self):
        old, old_digest, _ = self.archive("old")
        new, new_digest, _ = self.archive("new")
        zcode_deploy.install_native(old, old_digest, self.zcode, self.codex)
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "discovery"):
            zcode_deploy.install_native(
                new,
                new_digest,
                self.zcode,
                self.codex,
                discover=lambda _: False,
            )
        self.assertEqual(self.installed_marker(), "old")

    def test_functional_failure_restores_and_runs_after_discovery(self):
        old, old_digest, _ = self.archive("old")
        new, new_digest, _ = self.archive("new")
        zcode_deploy.install_native(old, old_digest, self.zcode, self.codex)
        calls = []
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "functional"):
            zcode_deploy.install_native(
                new,
                new_digest,
                self.zcode,
                self.codex,
                discover=lambda _: calls.append("discover") or True,
                functional_smoke=lambda _: calls.append("functional") or False,
            )
        self.assertEqual(calls, ["discover", "functional"])
        self.assertEqual(self.installed_marker(), "old")

    def test_callback_exception_restores_failed_first_install(self):
        archive, digest, _ = self.archive()

        def fail(_):
            raise RuntimeError("boom")

        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "discovery"):
            zcode_deploy.install_native(
                archive, digest, self.zcode, self.codex, discover=fail
            )
        self.assertFalse((self.zcode / "skills" / "mb-dispatch").exists())

    def test_unsafe_zip_member_is_rejected(self):
        archive, _, _ = self.archive()
        output = io.BytesIO()
        with (
            zipfile.ZipFile(archive) as source,
            zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as target,
        ):
            for info in source.infolist():
                target.writestr(info, source.read(info))
            target.writestr("../escape.txt", "escape")
        unsafe = self.root / "unsafe.zip"
        unsafe.write_bytes(output.getvalue())
        digest = hashlib.sha256(output.getvalue()).hexdigest()
        with self.assertRaises(zcode_deploy.DeploymentError):
            zcode_deploy.install_native(unsafe, digest, self.zcode, self.codex)
        self.assertFalse((self.root / "escape.txt").exists())

    def test_cli_preview_is_read_only_and_execute_installs(self):
        archive, digest, _ = self.archive()
        args = [
            "install",
            "--archive",
            str(archive),
            "--sha",
            digest,
            "--zcode-root",
            str(self.zcode),
            "--codex-root",
            str(self.codex),
        ]
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(zcode_deploy.main(args), 0)
        self.assertTrue(json.loads(output.getvalue())["result"]["would_execute"])
        self.assertFalse(self.zcode.exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(zcode_deploy.main([*args, "--execute"]), 0)
        self.assertEqual(self.installed_marker(), "new")

    def test_builder_packages_single_native_source_with_runtime_core(self):
        archive = self.root / "built.zip"
        result = build_zcode_release.build(
            Path(__file__).resolve().parents[1],
            archive,
            version="1.0.0",
            source_commit=COMMIT,
        )
        manifest, names = packaging.audit_zip(archive.read_bytes(), result["sha256"])
        self.assertEqual(manifest["variant"], "native")
        self.assertIn("SKILL.md", names)
        self.assertIn("scripts/mb_dispatch_core/provider_routing.py", names)
        self.assertFalse(
            any("__pycache__" in name or name.endswith(".pyc") for name in names)
        )
        self.assertFalse(
            any("candidate" in name or "mechanical-baseline" in name for name in names)
        )


if __name__ == "__main__":
    unittest.main()
