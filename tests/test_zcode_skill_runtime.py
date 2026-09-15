import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/zcode/skill/mb-dispatch/scripts"
CORE = ROOT / "src"


class _Transaction:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, _table, key):
        return self.values.get(key)

    def put(self, _table, key, value):
        self.values[key] = value


class _Store:
    def __init__(self):
        self.values = {}

    def transaction(self):
        return _Transaction(self.values)


class LeanZCodeRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = (
            "api",
            "control",
            "dispatch_config",
            "host_adapter",
            "spawn",
            "mb_dispatch_core",
            "mb_dispatch_core.identity",
            "mb_dispatch_core.provider_routing",
            "mb_dispatch_core.state",
        )
        cls.previous_modules = {
            name: sys.modules.pop(name) for name in names if name in sys.modules
        }
        sys.path[:0] = [str(SCRIPTS), str(CORE)]
        cls.api = importlib.import_module("api")
        cls.config = importlib.import_module("dispatch_config")
        cls.control = importlib.import_module("control")
        cls.host = importlib.import_module("host_adapter")
        sys.modules["mb_dispatch_core.provider_routing"] = ModuleType(
            "mb_dispatch_core.provider_routing"
        )
        cls.spawn = importlib.import_module("spawn")

    @classmethod
    def tearDownClass(cls):
        for name in tuple(sys.modules):
            if name in {"host_adapter", "api", "control", "dispatch_config", "spawn"} or name.startswith("mb_dispatch_core"):
                sys.modules.pop(name, None)
        for name, module in cls.previous_modules.items():
            sys.modules[name] = module
        del sys.path[:2]

    def test_skill_references_only_existing_runtime_scripts(self):
        skill = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
        for name in ("precheck.py", "spawn.py", "api.py", "control.py", "dispatch_config.py"):
            self.assertIn(name, skill)
            self.assertTrue((SCRIPTS / name).is_file())
        for removed in ("patrol.py", "appserver.py", "hud.py", "quota_state.py"):
            self.assertNotIn(removed, skill)
            self.assertFalse((SCRIPTS / removed).exists())

    def test_private_http_and_https_are_allowed(self):
        self.assertTrue(self.host._trusted_origin("http://192.168.3.2:8418/api/v1"))
        self.assertTrue(self.host._trusted_origin("http://127.0.0.1:8418"))
        self.assertTrue(self.host._trusted_origin("https://gitea.example/api/v1"))

    def test_public_http_and_embedded_credentials_are_rejected(self):
        self.assertFalse(self.host._trusted_origin("http://8.8.8.8/api/v1"))
        self.assertFalse(self.host._trusted_origin("http://user:pass@127.0.0.1"))

    def test_repeated_mutation_reconciles_without_second_write(self):
        store = _Store()
        calls = []

        def transport(operation):
            calls.append(operation)
            return 201, {"id": 7}

        kwargs = {
            "payload": {"body": "done"},
            "store": store,
            "reconcile": lambda _: (200, {"id": 7}),
            "operation_id": "issue-7-comment",
        }
        first = self.api.request(transport, "POST", "/comments", **kwargs)
        second = self.api.request(transport, "POST", "/comments", **kwargs)
        self.assertEqual(first, (201, {"id": 7}))
        self.assertEqual(second, (200, {"id": 7}))
        self.assertEqual(len(calls), 1)

    def test_default_modes_and_single_model_resolution(self):
        config = self.config.default_config()
        self.config.validate(config)
        self.assertEqual(set(config["modes"]), set(self.config.MODES))
        self.assertIn("deepseek-flash", {model["id"] for model in config["models"]})
        config["active_mode"] = "single-model"
        for role in self.config.ROLES:
            self.assertEqual(self.config.resolve(config, role)[0]["id"], "glm-flash")
            self.assertEqual(
                self.config.resolve_prompt(config, role),
                self.config.DEFAULT_ROLE_PROMPTS[role],
            )

    def test_old_project_config_inherits_user_role_prompts(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "project"
            project.mkdir()
            user_config = self.config.default_config()
            user_config["role_prompts"]["reviewer"] = "用户级独立审查指令"
            self.config.save(user_config, scope="user", home=root)
            project_config = self.config.default_config()
            del project_config["role_prompts"]
            self.config.save(project_config, scope="project", project_root=project)

            loaded, source = self.config.load(project, home=root)

            self.assertEqual(source, "project")
            self.assertEqual(loaded["role_prompts"]["reviewer"], "用户级独立审查指令")
            self.assertEqual(
                loaded["role_prompts"]["worker"],
                self.config.DEFAULT_ROLE_PROMPTS["worker"],
            )

    def test_complete_project_config_ignores_broken_user_config(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "project"
            project.mkdir()
            self.config.user_path(root).parent.mkdir(parents=True)
            self.config.user_path(root).write_text("{broken", encoding="utf-8")
            project_config = self.config.default_config()
            project_config["role_prompts"]["worker"] = "完整项目指令"
            self.config.save(project_config, scope="project", project_root=project)

            loaded, source = self.config.load(project, home=root)

            self.assertEqual(source, "project")
            self.assertEqual(loaded["role_prompts"]["worker"], "完整项目指令")

    def test_worker_and_complex_keep_separate_routes(self):
        config = self.config.default_config()
        config["modes"]["tier"]["roles"]["worker"] = ["glm-flash"]
        config["modes"]["tier"]["roles"]["complex"] = ["glm-strong"]
        self.assertEqual(self.config.resolve(config, "worker")[0]["id"], "glm-flash")
        self.assertEqual(self.config.resolve(config, "complex")[0]["id"], "glm-strong")

    def test_launch_passes_one_task_input_and_returns_role_session_and_result(self):
        task = {
            "role": "worker",
            "task": "make the smallest change",
            "ownership": ["src/example.py"],
            "acceptance": ["targeted test passes"],
        }
        actual = {
            "provider": "provider-a",
            "model": "model-a",
            "api": "https://api.example/v1",
            "reasoning_effort": "high",
            "service_tier": "standard",
        }
        result = {
            "status": "complete",
            "changed_files": ["src/example.py"],
            "verification": ["unit test passed"],
            "blockers": [],
            "knowledge_status": "none",
        }
        reported = {"session_id": "fresh-session", "result": result, **actual}
        completed = SimpleNamespace(
            returncode=0,
            stdout=json.dumps(reported) + "\n",
            stderr="",
        )
        argv = [
            "launch",
            "24",
            "--branch",
            "t24-role-runtime",
            "--worktrees-root",
            str(ROOT),
            "--repository-root",
            str(ROOT),
            "--site-key",
            "a" * 64,
            "--task-json",
            json.dumps(task),
            "--worker-argv-json",
            json.dumps(["fake-worker"]),
        ]
        for name, value in actual.items():
            argv.extend((f"--{name.replace('_', '-')}", value))
        stdout = io.StringIO()
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(
                self.spawn.dispatch_config,
                "load",
                return_value=(self.config.default_config(), "default"),
            ),
            patch.object(self.spawn.subprocess, "run", return_value=completed) as run,
            patch("sys.stdout", stdout),
        ):
            self.assertEqual(self.spawn.main(argv), 0)
        worker_input = json.loads(run.call_args.kwargs["env"]["MB_DISPATCH_INPUT_JSON"])
        self.assertEqual(worker_input["task"], task)
        self.assertIn("ownership", worker_input["role_prompt"])
        envelope = json.loads(stdout.getvalue())
        self.assertEqual(envelope["role"], "worker")
        self.assertEqual(envelope["session_id"], "fresh-session")
        self.assertEqual(envelope["actual"], actual)
        self.assertEqual(envelope["result"], result)
        self.assertNotIn("status", envelope)

    def test_launch_uses_configured_role_prompt(self):
        task = {
            "role": "worker",
            "task": "make the smallest change",
            "ownership": ["src/example.py"],
            "acceptance": ["targeted test passes"],
        }
        config = self.config.default_config()
        config["role_prompts"]["worker"] = "项目专用 worker 指令"
        reported = {
            "session_id": "fresh-session",
            "provider": "provider-a",
            "model": "model-a",
            "api": "https://api.example/v1",
            "reasoning_effort": "high",
            "service_tier": "standard",
            "result": {
                "status": "complete",
                "changed_files": [],
                "verification": ["unit test passed"],
                "blockers": [],
            },
        }
        argv = [
            "launch", "24", "--branch", "t24-role-runtime",
            "--worktrees-root", str(ROOT), "--repository-root", str(ROOT),
            "--site-key", "a" * 64, "--task-json", json.dumps(task),
            "--worker-argv-json", json.dumps(["fake-worker"]),
            "--provider", "provider-a", "--model", "model-a",
            "--api", "https://api.example/v1", "--reasoning-effort", "high",
            "--service-tier", "standard",
        ]
        completed = SimpleNamespace(
            returncode=0, stdout=json.dumps(reported) + "\n", stderr=""
        )
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(self.spawn.dispatch_config, "load", return_value=(config, "project")),
            patch.object(self.spawn.subprocess, "run", return_value=completed) as run,
        ):
            self.assertEqual(self.spawn.main(argv), 0)
        worker_input = json.loads(run.call_args.kwargs["env"]["MB_DISPATCH_INPUT_JSON"])
        self.assertEqual(worker_input["role_prompt"], "项目专用 worker 指令")

    def test_launch_failure_keeps_fixed_stderr_and_nonzero_exit(self):
        task = {
            "role": "worker",
            "task": "fail",
            "ownership": ["src/example.py"],
            "acceptance": ["failure is fixed"],
        }
        argv = [
            "launch",
            "24",
            "--branch",
            "t24-role-runtime",
            "--worktrees-root",
            str(ROOT),
            "--repository-root",
            str(ROOT),
            "--site-key",
            "a" * 64,
            "--task-json",
            json.dumps(task),
            "--worker-argv-json",
            json.dumps(["fake-worker"]),
            "--provider",
            "provider-a",
            "--model",
            "model-a",
            "--api",
            "https://api.example/v1",
            "--reasoning-effort",
            "high",
            "--service-tier",
            "standard",
        ]
        stderr = io.StringIO()
        completed = SimpleNamespace(returncode=1, stdout="", stderr="private failure")
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(
                self.spawn.dispatch_config,
                "load",
                return_value=(self.config.default_config(), "default"),
            ),
            patch.object(self.spawn.subprocess, "run", return_value=completed),
            patch("sys.stderr", stderr),
        ):
            self.assertEqual(self.spawn.main(argv), 2)
        self.assertEqual(stderr.getvalue().strip(), self.spawn.NATIVE_ERROR)

    def test_project_configuration_overrides_user_default(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "project"
            project.mkdir()
            user_config = self.config.default_config()
            user_config["active_mode"] = "flash-all"
            self.config.save(user_config, scope="user", home=root)
            loaded, source = self.config.load(project, home=root)
            self.assertEqual((loaded["active_mode"], source), ("flash-all", "user"))
            project_config = self.config.default_config()
            project_config["active_mode"] = "single-model"
            self.config.save(project_config, scope="project", project_root=project)
            loaded, source = self.config.load(project, home=root)
            self.assertEqual((loaded["active_mode"], source), ("single-model", "project"))

    def test_invalid_single_model_configuration_is_rejected(self):
        config = self.config.default_config()
        config["modes"]["single-model"]["roles"]["reviewer"] = ["glm-strong"]
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

        config = self.config.default_config()
        config["modes"]["single-model"]["roles"]["reviewer"].append("glm-strong")
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

    def test_route_without_enabled_model_is_rejected(self):
        config = self.config.default_config()
        config["modes"]["tier"]["roles"]["worker"] = ["deepseek-flash"]
        for model in config["models"]:
            if model["id"] == "deepseek-flash":
                model["enabled"] = False
        config["active_mode"] = "flash-everything"
        self.config.validate(config)

        config["active_mode"] = "tier"
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

    def test_control_page_exposes_project_scope_and_fast_role_editing(self):
        page = (SCRIPTS.parent / "assets" / "control.html").read_text(encoding="utf-8")
        for element_id in (
            "projectName",
            "projectLabel",
            "project",
            "browseProject",
            "applyProject",
            "projectLoadState",
            "projectCandidates",
            "scopeLabel",
            "rolePrompts",
        ):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn("正在配置的项目", page)
        self.assertIn("加载项目配置", page)
        self.assertIn("选择项目文件夹…", page)
        self.assertIn("/api/project-picker?token=", page)
        self.assertIn("showProjectCandidates(body)", page)
        self.assertIn("let activeProject =", page)
        self.assertIn("load(el('project').value)", page)
        self.assertIn("activeProject = body.project", page)
        self.assertIn("el('save').disabled = pending", page)
        self.assertLess(
            page.index("if (!configResponse.ok)"),
            page.index("activeProject = body.project"),
        )
        self.assertIn("project: activeProject", page)
        self.assertNotIn('id="projectButton"', page)
        self.assertNotIn("projectEdit').classList", page)
        self.assertIn("现在生效的配置来源", page)
        self.assertIn("本次编辑 / 保存目标", page)
        self.assertIn('<section class="role-prompts"', page)
        self.assertNotIn('<details class="role-prompts"', page)
        self.assertIn("保存到当前项目", page)
        self.assertIn("保存为全局默认", page)
        self.assertIn("el('save').textContent = projectScope", page)
        self.assertIn("data-role-prompt", page)
        self.assertIn("el('models').oninput", page)
        self.assertIn("el('rolePrompts').oninput", page)
        self.assertIn("refreshModelLabels(item.id)", page)

    def test_control_canonicalizes_project_and_rejects_invalid_paths(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "project"
            project.mkdir()
            relative = os.path.relpath(project, Path.cwd())
            self.assertEqual(self.control.canonical_project(relative), project.resolve())

            handler = object.__new__(self.control.ControlHandler)
            handler.path = "/api/config?token=test&project=" + urllib.parse.quote(relative)
            handler.server = SimpleNamespace(token="test")
            response = {}
            handler._json = lambda status, payload: response.update(
                status=status, payload=payload
            )
            with patch.object(
                self.control.dispatch_config,
                "load",
                return_value=(self.config.default_config(), "default"),
            ) as load_config:
                handler.do_GET()
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["payload"]["project"], str(project.resolve()))
            load_config.assert_called_once_with(project.resolve())

            with self.assertRaisesRegex(self.config.ConfigError, "项目目录不存在"):
                self.control.canonical_project(str(root / "missing"))

            file_path = root / "file.txt"
            file_path.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(self.config.ConfigError, "必须是目录"):
                self.control.canonical_project(str(file_path))

    def test_project_picker_identifies_project_or_direct_child_candidates(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "direct-project"
            project.mkdir()
            (project / ".git").mkdir()
            nested = root / "collection" / "nested-project"
            nested.mkdir(parents=True)
            (nested / ".git").write_text("gitdir: elsewhere", encoding="utf-8")

            direct = self.control.project_picker_result(str(project))
            self.assertEqual(direct["project"], str(project.resolve()))
            self.assertEqual(direct["candidates"], [])

            collection = self.control.project_picker_result(str(root))
            self.assertEqual(collection["project"], "")
            self.assertEqual(collection["candidates"], [str(project.resolve())])
            self.assertNotIn(str(nested.resolve()), collection["candidates"])
            self.assertEqual(self.control.project_picker_result(""), {"cancelled": True})

    def test_project_picker_api_preserves_cancel_and_reports_picker_errors(self):
        handler = object.__new__(self.control.ControlHandler)
        handler.path = "/api/project-picker?token=test"
        handler.server = SimpleNamespace(token="test")
        response = {}
        handler._json = lambda status, payload: response.update(
            status=status, payload=payload
        )

        with patch.object(self.control, "choose_project_directory", return_value=""):
            handler.do_POST()
        self.assertEqual(response, {"status": 200, "payload": {"cancelled": True}})

        with patch.object(
            self.control,
            "choose_project_directory",
            side_effect=self.config.ConfigError("选择器不可用"),
        ):
            handler.do_POST()
        self.assertEqual(response["status"], 400)
        self.assertEqual(response["payload"]["error"], "选择器不可用")


if __name__ == "__main__":
    unittest.main()
