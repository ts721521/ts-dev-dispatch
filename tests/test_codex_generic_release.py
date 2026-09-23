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
            current = root / "skills/dev-dispatch"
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

    def test_d_mode_uses_one_codex_model_for_workers_and_reviewers(self):
        scripts = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        try:
            spawn = load("codex_generic_spawn", scripts / "spawn.py")
            mode = load("codex_generic_mode", scripts / "dispatch_mode.py")
        finally:
            sys.path.remove(str(scripts))
        self.assertIn("single-model", mode.MODES)
        self.assertEqual(
            spawn.worker_route("T3", "single-model", escalate=True)[0],
            spawn.codex_runtime.load_config()["single_model"],
        )
        self.assertEqual(
            spawn.review_route("single-model")[0],
            spawn.codex_runtime.load_config()["single_model"],
        )
        self.assertFalse(spawn.flash_all_escalate("single-model", True, 2))

    def test_build_is_reproducible_and_install_is_atomic(self):
        commit = "a" * 40
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            first = temporary / "first.zip"
            second = temporary / "second.zip"
            one = builder.build(ROOT, first, version="0.1.0-dev.4", source_commit=commit)
            two = builder.build(ROOT, second, version="0.1.0-dev.4", source_commit=commit)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(one["sha256"], two["sha256"])

            codex_root = temporary / "codex"
            current = codex_root / "skills/dev-dispatch"
            current.mkdir(parents=True)
            (current / "keep.txt").write_text("previous dev-dispatch", encoding="utf-8")
            legacy = codex_root / "skills/mb-dispatch-any"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text("legacy router", encoding="utf-8")
            (legacy / "MANIFEST.json").write_text(json.dumps({
                "platform": "codex", "variant": "generic", "version": "0.1.0-dev.3"
            }), encoding="utf-8")
            project_skill = codex_root / "skills/mb-dispatch"
            project_skill.mkdir()
            (project_skill / "SKILL.md").write_text("project-specific", encoding="utf-8")
            result = deploy.install(first, str(one["sha256"]), codex_root)
            self.assertEqual(result["version"], "0.1.0-dev.4")
            self.assertTrue((codex_root / "skills/dev-dispatch/RELEASE.json").is_file())
            self.assertTrue((codex_root / "skill-releases/dev-dispatch/0.1.0-dev.4").is_dir())
            self.assertTrue((codex_root / "skills/.dev-dispatch.backup/keep.txt").is_file())
            self.assertEqual(result["legacy"]["status"], "retired")
            self.assertFalse(legacy.exists())
            self.assertTrue(Path(result["legacy"]["path"]).is_dir())
            self.assertEqual((project_skill / "SKILL.md").read_text(), "project-specific")
            self.assertEqual(
                [path.relative_to(codex_root / "skills/dev-dispatch").as_posix()
                 for path in (codex_root / "skills/dev-dispatch").rglob("SKILL.md")],
                ["SKILL.md"],
            )

    def test_unknown_legacy_entry_is_retained(self):
        with tempfile.TemporaryDirectory() as raw:
            codex_root = Path(raw)
            legacy = codex_root / "skills/mb-dispatch-any"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text("unknown package", encoding="utf-8")
            result = deploy._retire_legacy_generic(codex_root)
            self.assertEqual(result["status"], "retained-unknown")
            self.assertTrue(legacy.is_dir())

    def test_manifest_identifies_codex_generic_release(self):
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "release.zip"
            result = builder.build(
                ROOT, archive, version="0.1.0-dev.4", source_commit="b" * 40
            )
            manifest, _ = builder.packaging.audit_zip(
                archive.read_bytes(), hashlib.sha256(archive.read_bytes()).hexdigest()
            )
            self.assertEqual(manifest["platform"], "codex")
            self.assertEqual(manifest["variant"], "generic")
            release = json.loads(
                (ROOT / "platforms/codex/dev-dispatch/source/RELEASE.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(release["platform"], manifest["platform"])
            self.assertEqual(result["version"], "0.1.0-dev.4")


if __name__ == "__main__":
    unittest.main()
