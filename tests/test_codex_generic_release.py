import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("build_codex_generic", ROOT / "tools/build_codex_generic.py")
deploy = load("codex_generic_deploy", ROOT / "tools/codex_generic_deploy.py")


class CodexGenericReleaseTests(unittest.TestCase):
    def test_locked_current_install_is_preserved(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            current = root / "skills/mb-dispatch-any"
            current.mkdir(parents=True)
            marker = current / "keep.txt"
            marker.write_text("existing installation")
            release = root / "release"
            release.mkdir()
            with patch.object(deploy, "_check_payload"), \
                 patch.object(deploy.os, "replace", side_effect=PermissionError("locked")), \
                 self.assertRaises(PermissionError):
                deploy._publish_release(release, root)
            self.assertEqual(marker.read_text(), "existing installation")

    def test_catalog_binds_published_generic_release(self):
        catalog = json.loads((ROOT / "platforms/codex/catalog.json").read_text(encoding="utf-8"))
        release_path = ROOT / catalog["published_release"]
        release = json.loads(release_path.read_text(encoding="utf-8"))
        self.assertEqual(catalog["version"], release["version"])
        self.assertEqual(catalog["generic_release"]["tree_sha256"], release["tree_sha256"])
        self.assertEqual(catalog["generic_release"]["archive_sha256"], release["archive_sha256"])

    def test_d_mode_uses_one_flash_model_for_workers_and_reviewers(self):
        scripts = ROOT / "platforms/codex/mb-dispatch-any/source/pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        try:
            spawn = load("codex_generic_spawn", scripts / "spawn.py")
            mode = load("codex_generic_mode", scripts / "dispatch_mode.py")
        finally:
            sys.path.remove(str(scripts))
        self.assertIn("single-model", mode.MODES)
        self.assertEqual(
            spawn.worker_route("T3", "single-model", escalate=True)[:2],
            (spawn.FLASH_ALL_MODEL, spawn.FLASH_ALL_TURNS),
        )
        self.assertEqual(
            spawn.review_route("single-model")[:2],
            (spawn.FLASH_ALL_MODEL, spawn.FLASH_ALL_TURNS),
        )
        self.assertFalse(spawn.flash_all_escalate("single-model", True, 2))

    def test_build_is_reproducible_and_install_is_atomic(self):
        commit = "a" * 40
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            first = temporary / "first.zip"
            second = temporary / "second.zip"
            one = builder.build(ROOT, first, version="0.1.0-dev.2", source_commit=commit)
            two = builder.build(ROOT, second, version="0.1.0-dev.2", source_commit=commit)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(one["sha256"], two["sha256"])

            codex_root = temporary / "codex"
            legacy = codex_root / "skills/mb-dispatch-any"
            (legacy / "pkg/mb-dispatch").mkdir(parents=True)
            (legacy / "SKILL.md").write_text("legacy router", encoding="utf-8")
            (legacy / "pkg/mb-dispatch/SKILL.md").write_text("legacy payload", encoding="utf-8")
            result = deploy.install(first, str(one["sha256"]), codex_root)
            self.assertEqual(result["version"], "0.1.0-dev.2")
            self.assertTrue((codex_root / "skills/mb-dispatch-any/RELEASE.json").is_file())
            self.assertTrue((codex_root / "skill-releases/mb-dispatch-any/0.1.0-dev.2").is_dir())
            self.assertTrue((codex_root / "skills/.mb-dispatch-any.backup/SKILL.md").is_file())

    def test_manifest_identifies_codex_generic_release(self):
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "release.zip"
            result = builder.build(
                ROOT, archive, version="0.1.0-dev.2", source_commit="b" * 40
            )
            manifest, _ = builder.packaging.audit_zip(
                archive.read_bytes(), hashlib.sha256(archive.read_bytes()).hexdigest()
            )
            self.assertEqual(manifest["platform"], "codex")
            self.assertEqual(manifest["variant"], "generic")
            release = json.loads(
                (ROOT / "platforms/codex/mb-dispatch-any/source/RELEASE.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(release["platform"], manifest["platform"])
            self.assertEqual(result["version"], "0.1.0-dev.2")


if __name__ == "__main__":
    unittest.main()
