import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
# The pack includes the two reviewed deploy helpers from tools/.
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(SCRIPTS))
try:
    import codex_generic_deploy  # noqa: F401
    import skill_update as up
finally:
    sys.path.remove(str(SCRIPTS))
    sys.path.remove(str(ROOT / "tools"))


def release(version, *, digest=True, draft=False):
    return {"tag_name": up.TAG_PREFIX + version, "draft": draft, "assets": [{
        "name": f"ts-dev-dispatch-{version}.zip", "size": 3,
        "digest": "sha256:" + "a" * 64 if digest else None,
    }]}


class SkillUpdateTests(unittest.TestCase):
    def test_github_selects_newest_complete_release(self):
        result = subprocess.CompletedProcess([], 0, json.dumps([
            release("0.1.0-dev.9"), release("0.1.0-dev.10"),
            release("0.1.0-dev.11", digest=False), release("0.1.0-dev.12", draft=True),
        ]).encode())
        with patch.object(up, "_github_cli", return_value="gh"), patch.object(up.subprocess, "run", return_value=result):
            self.assertEqual(up.github_release()["version"], "0.1.0-dev.10")

    def test_offline_hub_zip_only_and_no_downgrade(self):
        with tempfile.TemporaryDirectory() as raw:
            hub = Path(raw)
            version = "0.1.0-dev.43"
            folder = hub / up.ds.RELEASES_SUBDIR / f"v{version}"
            folder.mkdir(parents=True)
            zipname = f"ts-dev-dispatch-{version}.zip"
            (folder / zipname).write_bytes(b"zip")
            (folder / "build-manifest.json").write_text(json.dumps({"version": version,
                "skill_archive": {"filename": zipname,"sha256": "a" * 64}}), encoding="utf-8")
            with patch.object(up.telemetry, "resolve_hub_dir", return_value=hub), \
                 patch.object(up, "github_release", return_value=None), \
                 patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.44"):
                self.assertEqual(up.lan_release(hub)["version"], version)
                self.assertEqual(up.update(hub, hub, check=True)["status"], "current")

    def test_check_only_no_download(self):
        import codex_generic_deploy
        candidate = {"version": "0.1.0-dev.44", "source": "github"}
        with patch.object(up, "github_release", return_value=candidate), \
             patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.43"), \
             patch.object(codex_generic_deploy, "install") as install:
            self.assertEqual(up.update(ROOT, ROOT, check=True)["status"], "available")
            install.assert_not_called()

    def test_bad_digest_never_installs(self):
        import codex_generic_deploy
        with tempfile.TemporaryDirectory() as raw:
            archive = Path(raw) / "ts-dev-dispatch-0.1.0-dev.44.zip"
            archive.write_bytes(b"bad")
            candidate = {"version": "0.1.0-dev.44", "source": "hub", "name": archive.name,
                         "sha256": "a" * 64, "path": archive}
            with patch.object(up, "github_release", return_value=None), \
                 patch.object(up, "lan_release", return_value=candidate), \
                 patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.43"), \
                 patch.object(codex_generic_deploy, "install") as install:
                with self.assertRaises(ValueError):
                    up.update(ROOT, ROOT)
                install.assert_not_called()

    def test_verified_upgrade_calls_existing_installer(self):
        import codex_generic_deploy
        import codex_release_packaging
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = root / "ts-dev-dispatch-0.1.0-dev.44.zip"
            archive.write_bytes(b"zip")
            candidate = {"version": "0.1.0-dev.44", "source": "hub", "name": archive.name,
                         "sha256": "a" * 64, "path": archive}
            manifest = {"version": candidate["version"], "platform": "codex", "variant": "generic"}
            with patch.object(up, "github_release", return_value=None), \
                 patch.object(up, "lan_release", return_value=candidate), \
                 patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.43"), \
                 patch.object(codex_release_packaging, "audit_zip", return_value=(manifest, {})), \
                 patch.object(codex_generic_deploy, "install") as install:
                self.assertEqual(up.update(root, root)["status"], "updated")
                install.assert_called_once()
                self.assertEqual(install.call_args.args[1:], (candidate["sha256"], root))
                self.assertTrue(install.call_args.kwargs["forbid_downgrade"])
                install.reset_mock()
                with patch.object(up.ds, "_detect_installed_version", side_effect=["0.1.0-dev.43", "0.1.0-dev.44"]):
                    self.assertEqual(up.update(root, root)["status"], "current")
                    install.assert_not_called()

    def test_github_cli_ignores_project_and_relative_paths(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project, trusted = root / "project", root / "trusted"
            project.mkdir()
            trusted.mkdir()
            (project / ".git").mkdir()
            child = project / "src"
            child.mkdir()
            name = "gh.exe" if os.name == "nt" else "gh"
            for folder in (project, trusted):
                (folder / name).touch()
                (folder / name).chmod(0o755)
            with patch.object(up.Path, "cwd", return_value=child),                  patch.object(up.os, "get_exec_path", return_value=[".", str(project), str(trusted)]):
                self.assertEqual(up._github_cli(), str(trusted / name))

    def test_download_failure_falls_back_to_hub(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            version = "0.1.0-dev.44"
            name = f"ts-dev-dispatch-{version}.zip"
            archive = root / name
            archive.write_bytes(b"zip")
            gh = {"source": "github", "version": version, "name": name, "gh": "gh", "tag": up.TAG_PREFIX + version, "sha256": "a" * 64}
            hub = {"source": "hub", "version": version, "name": name, "sha256": "a" * 64, "path": archive}
            stage = root / "stage"
            stage.mkdir()
            with patch.object(up, "github_release", return_value=gh),                  patch.object(up, "lan_release", return_value=hub),                  patch.object(up.subprocess, "run", side_effect=subprocess.TimeoutExpired("gh", 20)):
                result = up._prepare("0.1.0-dev.43", root, stage, False)
                self.assertEqual(result["source"], "hub")
                self.assertEqual((stage / name).read_bytes(), b"zip")
                hub["sha256"] = "b" * 64
                with self.assertRaises(ValueError):
                    up._prepare("0.1.0-dev.43", root, stage, False)

    def test_tree_mismatch_never_installs(self):
        import codex_generic_deploy
        import codex_release_packaging
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = root / "ts-dev-dispatch-0.1.0-dev.44.zip"
            archive.write_bytes(b"zip")
            candidate = {"version": "0.1.0-dev.44", "source": "hub", "name": archive.name,
                         "sha256": "a" * 64, "tree_sha256": "b" * 64, "path": archive}
            manifest = {"version": candidate["version"], "platform": "codex", "variant": "generic",
                        "tree_sha256": "c" * 64}
            with patch.object(up, "github_release", return_value=None),                  patch.object(up, "lan_release", return_value=candidate),                  patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.43"),                  patch.object(codex_release_packaging, "audit_zip", return_value=(manifest, {})),                  patch.object(codex_generic_deploy, "install") as install:
                with self.assertRaises(ValueError):
                    up.update(root, root)
                install.assert_not_called()

    def test_bounded_timeout_never_reaches_installer(self):
        import codex_generic_deploy
        with patch.object(up.ds, "_detect_installed_version", return_value="0.1.0-dev.43"),              patch.object(up.subprocess, "run", side_effect=subprocess.TimeoutExpired("prepare", 45)),              patch.object(codex_generic_deploy, "install") as install:
            with self.assertRaises(subprocess.TimeoutExpired):
                up.update(ROOT, ROOT, bounded=True)
            install.assert_not_called()

    def test_auto_opt_out(self):
        with patch.dict(os.environ, {"TS_DISPATCH_AUTO_UPDATE": "off"}):
            self.assertFalse(up.auto_enabled())
