"""Codex project generation must work without any ZCode installation/configuration."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "platforms/codex/dev-dispatch/source"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CodexProjectTests(unittest.TestCase):
    def test_generate_project_without_provider_config(self):
        for project in ("demo", "s3d-e3d-modelbridge"):
            with self.subTest(project=project):
                self._check_generate(project)

    def _check_generate(self, project):
        init = load("codex_init_test", SOURCE / "anyinit.py")
        sys.path.insert(0, str(SOURCE / "pkg"))
        import bootstrap
        try:
            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw)
                # Keep the generated Windows root inside the existing 240-character budget.
                repo = temp / "r"
                repo.mkdir()
                subprocess.run(["git", "init", "-q", str(repo)], check=True)
                subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                                f"https://example.invalid/team/{project}.git"], check=True)
                dedicated = repo / ".agents/skills/mb-dispatch/SKILL.md"
                dedicated.parent.mkdir(parents=True)
                dedicated.write_text("project-specific skill: preserve", encoding="utf-8")
                (repo / ".mb-dispatch.json").write_text(
                    '{"model_flash":"deepseek-flash","pools":["zcode-pool"]}', encoding="utf-8"
                )
                with patch.object(init, "WORKERS_HOME", temp / "w"), \
                     patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"), \
                     patch.object(bootstrap, "step_labels", return_value=("OK", "offline")), \
                     patch.object(bootstrap, "step_scaffold", return_value=("OK", "offline")):
                    site = init.derive_site(repo)
                    self.assertEqual(site["agent_cli"], "codex")
                    self.assertFalse({"pools", "zcode_cjs", "zcode_v2_config", "model_flash"} & site.keys())
                    # Use a short root so this test measures backend adaptation, not username length.
                    site["workers_root"] = str(temp / "w")
                    self.assertEqual(init.ensure(site), 0)
                    scripts = temp / "w/skill/mb-dispatch/scripts"
                    generated = (scripts / "spawn.py").read_text(encoding="utf-8")
                    self.assertIn('AGENT_CLI = "codex"', generated)
                    self.assertTrue((scripts / "codex_runtime.py").is_file())
                    self.assertTrue((scripts.parent / "WORKFLOW.md").is_file())
                    self.assertFalse((scripts.parent / "SKILL.md").exists())
                    self.assertEqual(dedicated.read_text(), "project-specific skill: preserve")
                    manifest = json.loads((temp / "w/_dispatch/site-manifest.json").read_text())
                    self.assertEqual(manifest["repo_local_path"], str(repo))
                    if project == "s3d-e3d-modelbridge":
                        (repo / ".codex-dispatch.json").write_text(
                            '{"gate_timeout_seconds": 7200}', encoding="utf-8")
                    (repo / "tools").mkdir()
                    (repo / "tools/check_gate.py").write_text("", encoding="utf-8")
                    with patch.object(sys, "stdout"):
                        precheck = load("generated_precheck", scripts / "precheck.py")
                    # dev.27 起 _run_gates 经 gate_job.run 串行执行门4c（#1511 门禁互斥）；
                    # 超时契约的打点随之移到 gate_job.run（原 precheck.subprocess.run 打点
                    # 在新调用链下永不命中——local/full-suite 唯一真实失败，2026-10-31 定位）。
                    with patch.object(precheck.gate_job, "run") as gate:
                        gate.return_value = subprocess.CompletedProcess([], 0, "", "")
                        self.assertTrue(precheck._run_gates(repo)[0])
                    expected = 7200 if project == "s3d-e3d-modelbridge" else 600
                    self.assertEqual(gate.call_args.kwargs["timeout"], expected)
        finally:
            sys.path.remove(str(SOURCE / "pkg"))

    def test_mode_persists_under_codex_home(self):
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {"CODEX_HOME": raw}):
            mode = load("codex_mode_test", SOURCE / "pkg/mb-dispatch/scripts/dispatch_mode.py")
            mode.set_mode("single-model")
            self.assertEqual(mode.MODE_FILE, Path(raw) / "dispatch-mode.json")
            self.assertEqual(mode.load_mode()["mode"], "single-model")

    def test_local_repo_without_remote_and_local_task_card_lifecycle(self):
        init = load("codex_init_local_test", SOURCE / "anyinit.py")
        local_task = load("local_task_test", SOURCE / "pkg/mb-dispatch/scripts/local_task.py")
        ok, report = local_task.self_test()
        self.assertTrue(ok, report)
        with tempfile.TemporaryDirectory() as raw:
            temp = Path(raw)
            repo = temp / "localrepo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            with patch.object(init, "WORKERS_HOME", temp / "w"), \
                 patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"):
                site = init.derive_site(repo)
                self.assertTrue(site.get("local_only"))
                site["workers_root"] = str(temp / "w")
                self.assertEqual(init.ensure(site), 0)
                manifest = json.loads((temp / "w/_dispatch/site-manifest.json").read_text(encoding="utf-8"))
                self.assertTrue(manifest["local_only"])
                self.assertTrue((temp / "w/skill/mb-dispatch/scripts/local_task.py").is_file())


if __name__ == "__main__":
    unittest.main()
