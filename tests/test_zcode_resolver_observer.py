import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from tools.observe_zcode_resolver import IsolationError, validate_zcode_isolation


class ResolverObserverTests(unittest.TestCase):
    def test_read_only_observation_does_not_create_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            deployment = base / "zcode-only"
            result = validate_zcode_isolation(
                deployment, codex_shared_root=base / "codex-shared"
            )
            self.assertFalse(deployment.exists())
            self.assertFalse(result["mutation_performed"])
            self.assertTrue(result["path_isolation_valid"])
            self.assertFalse(result["resolver_isolated"])

    def test_resolver_isolation_requires_complete_precedence_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            product = base / "product"
            (product / "resources").mkdir(parents=True)
            app_asar = product / "resources" / "app.asar"
            build_info = product / "build-info.json"
            app_asar.write_bytes(b"zcode-app")
            build_info.write_bytes(b"zcode-build")
            evidence = {
                "zcode_build_sha256": hashlib.sha256(b"zcode-build").hexdigest(),
                "zcode_build_info_path": str(build_info),
                "app_asar_sha256": hashlib.sha256(b"zcode-app").hexdigest(),
                "app_asar_path": str(app_asar),
                "zcode_user_root": str(base / "zcode-user"),
                "agents_root": str(base / "agents"),
                "resolved_skill_root": str(
                    base / "zcode-user" / "skills" / "mb-dispatch"
                ),
                "precedence": ["zcode_user_root", "agents_root"],
            }
            result = validate_zcode_isolation(
                base / "zcode-user",
                codex_shared_root=base / "codex",
                resolver_evidence=evidence,
            )
            self.assertTrue(result["resolver_isolated"])
            with self.assertRaises(IsolationError):
                validate_zcode_isolation(
                    base / "zcode-user",
                    codex_shared_root=base / "codex",
                    resolver_evidence={
                        **evidence,
                        "precedence": ["agents_root", "zcode_user_root"],
                    },
                )

    def test_self_reported_hash_or_unbound_roots_never_become_isolated(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            product = base / "product"
            (product / "resources").mkdir(parents=True)
            app_asar = product / "resources" / "app.asar"
            build_info = product / "build-info.json"
            app_asar.write_bytes(b"real-app")
            build_info.write_bytes(b"real-build")
            unrelated_build = base / "unrelated-build.json"
            unrelated_build.write_bytes(b"real-build")
            user_root = base / "zcode-user"
            evidence = {
                "zcode_build_sha256": hashlib.sha256(b"real-build").hexdigest(),
                "zcode_build_info_path": str(build_info),
                "app_asar_sha256": hashlib.sha256(b"real-app").hexdigest(),
                "app_asar_path": str(app_asar),
                "zcode_user_root": str(user_root),
                "agents_root": str(base / "agents"),
                "resolved_skill_root": str(user_root / "skills" / "mb-dispatch"),
                "precedence": ["zcode_user_root", "agents_root"],
            }
            for deployment, changed in (
                (base / "other-root", {}),
                (user_root, {"app_asar_sha256": "0" * 64}),
                (user_root, {"zcode_build_info_path": str(unrelated_build)}),
                (
                    user_root,
                    {"resolved_skill_root": str(user_root / "skills" / "other")},
                ),
            ):
                with self.subTest(changed=changed), self.assertRaises(IsolationError):
                    validate_zcode_isolation(
                        deployment,
                        codex_shared_root=base / "codex",
                        resolver_evidence={**evidence, **changed},
                    )
            self.assertFalse(user_root.exists())

    def test_rejects_codex_shared_same_or_containing_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            shared = Path(temporary).resolve() / "shared"
            for deployment in (shared, shared / "zcode", shared.parent):
                with (
                    self.subTest(deployment=deployment),
                    self.assertRaises(IsolationError),
                ):
                    validate_zcode_isolation(deployment, codex_shared_root=shared)

    def test_rejects_link_escape_and_overlapping_discovery_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            target = base / "target"
            target.mkdir()
            link = base / "link"
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError:
                self.skipTest("symlink unavailable")
            with self.assertRaises(IsolationError):
                validate_zcode_isolation(
                    link / "zcode", codex_shared_root=base / "codex"
                )
            root = base / "zcode"
            with self.assertRaises(IsolationError):
                validate_zcode_isolation(
                    root,
                    codex_shared_root=base / "codex",
                    scan_root=root / "scan",
                    payload_root=root / "scan" / "payload",
                )

    @unittest.skipUnless(os.name == "nt", "Windows path aliases")
    def test_rejects_unc_and_device_aliases(self):
        for path in (r"\\server\share\zcode", r"\\?\C:\zcode", r"\\.\C:\zcode"):
            with self.subTest(path=path), self.assertRaises(IsolationError):
                validate_zcode_isolation(path, codex_shared_root=r"C:\codex")
