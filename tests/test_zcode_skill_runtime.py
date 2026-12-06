import importlib
import io
import json
import sys
import tempfile
import unittest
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
    def write_zcode_catalog(self, root, providers=None):
        path = self.config.zcode_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"provider": providers or {
            "provider-a": {
                "name": "Team A",
                "models": {
                    "model-flash": {"name": "Flash"},
                    "model-strong": {"name": "Strong"},
                },
                "options": {"apiKey": "must-not-leak", "baseURL": "https://secret.example"},
            }
        }}), encoding="utf-8")
        return path

    @classmethod
    def setUpClass(cls):
        names = (
            "api",
            "control",
            "dispatch_config",
            "host_adapter",
            "spawn",
            "zcode_worker_bridge",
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
        cls.bridge = importlib.import_module("zcode_worker_bridge")
        sys.modules["mb_dispatch_core.provider_routing"] = ModuleType(
            "mb_dispatch_core.provider_routing"
        )
        cls.spawn = importlib.import_module("spawn")

    @classmethod
    def tearDownClass(cls):
        for name in tuple(sys.modules):
            if name in {"host_adapter", "api", "control", "dispatch_config", "spawn", "zcode_worker_bridge"} or name.startswith("mb_dispatch_core"):
                sys.modules.pop(name, None)
        for name, module in cls.previous_modules.items():
            sys.modules[name] = module
        del sys.path[:2]

    def test_skill_references_only_existing_runtime_scripts(self):
        skill = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
        for name in ("precheck.py", "spawn.py", "api.py", "control.py", "dispatch_config.py"):
            self.assertIn(name, skill)
            self.assertTrue((SCRIPTS / name).is_file())
        self.assertIn("zcode_worker_bridge.py", skill)
        self.assertTrue((SCRIPTS / "zcode_worker_bridge.py").is_file())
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
        self.assertIn("deepseek::deepseek-flash", {model["id"] for model in config["models"]})
        config["active_mode"] = "single-model"
        for role in self.config.ROLES:
            self.assertEqual(self.config.resolve(config, role)[0]["id"], "z-ai::GLM-5.3-Flash")
            self.assertEqual(
                self.config.resolve_prompt(config, role),
                self.config.DEFAULT_ROLE_PROMPTS[role],
            )

    def test_project_config_is_ignored_and_only_global_can_be_saved(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.write_zcode_catalog(root)
            project = root / "project"
            project.mkdir()
            catalog = self.config.read_zcode_models(root)
            user_config = self.config.default_config(catalog)
            user_config["role_prompts"]["reviewer"] = "全局独立审查指令"
            self.config.save(user_config, scope="user", home=root)
            persisted = json.loads(self.config.user_path(root).read_text(encoding="utf-8"))
            self.assertNotIn("models", persisted)
            persisted_text = json.dumps(persisted)
            for secret_field in ("apiKey", "baseURL", "headers", "token", "options"):
                self.assertNotIn(secret_field, persisted_text)
            legacy = self.config.project_path(project)
            legacy.parent.mkdir(parents=True)
            legacy.write_text(json.dumps({"schema": self.config.SCHEMA, "active_mode": "single-model"}), encoding="utf-8")

            loaded, source = self.config.load(project, home=root)

            self.assertEqual(source, "user")
            self.assertEqual(loaded["role_prompts"]["reviewer"], "全局独立审查指令")
            with self.assertRaisesRegex(self.config.ConfigError, "only global"):
                self.config.save(loaded, scope="project", project_root=project, home=root)
            self.assertTrue(legacy.is_file())

    def test_zcode_catalog_projection_excludes_secrets_disabled_and_deleted(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.write_zcode_catalog(root, {
                "live": {
                    "name": "Live", "apiKey": "secret", "headers": {"x-token": "secret"},
                    "models": {"ok": {"name": "Okay", "token": "secret"}, "gone": {}},
                    "zcode": {"deletedModels": ["gone"]},
                },
                "off": {"enabled": False, "models": {"hidden": {}}},
                "broken": {"systemDisabledReason": "offline", "models": {"hidden": {}}},
            })
            catalog = self.config.read_zcode_models(root)
            self.assertEqual([(item["provider"], item["model"]) for item in catalog], [("live", "ok")])
            serialized = json.dumps(catalog)
            for secret in ("apiKey", "baseURL", "headers", "token", "secret", "systemDisabledReason"):
                self.assertNotIn(secret, serialized)

    def test_worker_and_complex_keep_separate_routes(self):
        config = self.config.default_config()
        config["modes"]["tier"]["roles"]["worker"] = ["z-ai::GLM-5.3-Flash"]
        config["modes"]["tier"]["roles"]["complex"] = ["z-ai::GLM-5.3"]
        self.assertEqual(self.config.resolve(config, "worker")[0]["id"], "z-ai::GLM-5.3-Flash")
        self.assertEqual(self.config.resolve(config, "complex")[0]["id"], "z-ai::GLM-5.3")

    def test_default_worktrees_root_is_short_stable_and_path_isolated(self):
        first = self.spawn.default_worktrees_root(ROOT.parent / "Team" / "PCFto3D")
        again = self.spawn.default_worktrees_root(ROOT.parent / "Team" / "PCFto3D")
        other = self.spawn.default_worktrees_root(ROOT.parent / "Other" / "PCFto3D")
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)
        self.assertEqual(first.parent, Path.home() / "mbw")
        self.assertLessEqual(len(first.name), 24)
        self.assertRegex(first.name, r"^pcfto3d-[0-9a-f]{8}$")

    def test_explicit_worktrees_root_is_preserved(self):
        explicit = Path("C:/custom/existing-root")
        self.assertEqual(
            self.spawn.selected_worktrees_root(explicit, Path("C:/Github/PCFto3D")),
            explicit,
        )

    def test_worktree_path_budget_rejects_before_git_verification(self):
        spec = self.spawn.BranchSpec(24, "t24-role-runtime")
        root = Path(ROOT.anchor) / ("x" * self.spawn.WORKTREE_PATH_LIMIT)
        with self.assertRaisesRegex(
            self.spawn.WorktreePathError, "use a shorter --worktrees-root or branch"
        ):
            self.spawn.verified_worktree(root, spec, ROOT)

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
        self.assertIn("普通 Markdown", worker_input["role_prompt"])
        self.assertIn("不要使用 HTML 实体", worker_input["role_prompt"])
        safe_actual = {key: actual[key] for key in (
            "provider", "model", "reasoning_effort", "service_tier"
        )}
        self.assertEqual(worker_input["route"], safe_actual)
        envelope = json.loads(stdout.getvalue())
        self.assertEqual(envelope["role"], "worker")
        self.assertEqual(envelope["session_id"], "fresh-session")
        self.assertEqual(envelope["actual"], safe_actual)
        self.assertEqual(envelope["result"], result)
        self.assertNotIn("status", envelope)
        self.assertNotIn("https://api.example/v1", stdout.getvalue())

    def test_launch_survives_bytes_output_and_a_stray_non_utf8_byte(self):
        # A real worker report carried Chinese verification text; the old
        # text=True capture decoded it strictly and aborted the launch after
        # the worker had already committed.
        task = {"role": "worker", "task": "t", "ownership": ["src/example.py"], "acceptance": ["a"]}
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
            "verification": ["py -3 smoke.py -> 通过 (exit 0)"],
            "blockers": [],
        }
        reported = {"session_id": "sess-bytes", "result": result, **actual}
        completed = SimpleNamespace(
            returncode=0,
            stdout=b"\xff\xfe noise\n" + json.dumps(reported, ensure_ascii=False).encode("utf-8") + b"\n",
            stderr=b"zcode worker bridge error: \xa1 stray\n",
        )
        argv = [
            "launch", "25", "--branch", "t25-bytes", "--worktrees-root", str(ROOT),
            "--repository-root", str(ROOT), "--site-key", "b" * 64,
            "--task-json", json.dumps(task), "--worker-argv-json", json.dumps(["fake-worker"]),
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
        self.assertNotIn("text", run.call_args.kwargs)
        self.assertEqual(json.loads(stdout.getvalue())["result"], result)
        self.assertEqual(self.spawn._decode_stream("plain"), "plain")
        self.assertEqual(self.spawn._decode_stream(None), "")
        self.assertEqual(self.spawn._decode_stream(b"\xa1ok"), "\ufffdok")

    def test_launch_defaults_to_bundled_zcode_worker_bridge(self):
        task = {
            "role": "worker", "task": "use native bridge",
            "ownership": ["src/example.py"], "acceptance": ["launches"],
        }
        actual = {
            "provider": "provider-a", "model": "model-a",
            "api": "", "reasoning_effort": "high", "service_tier": "standard",
        }
        reported = {
            "session_id": "native-session", **actual,
            "result": {"status": "complete", "changed_files": [], "verification": ["ok"], "blockers": []},
        }
        argv = [
            "launch", "24", "--branch", "t24-role-runtime",
            "--repository-root", str(ROOT), "--site-key", "a" * 64,
            "--task-json", json.dumps(task), "--provider", "provider-a",
            "--model", "model-a", "--api", "", "--reasoning-effort", "high",
            "--service-tier", "standard",
        ]
        completed = SimpleNamespace(returncode=0, stdout=json.dumps(reported) + "\n", stderr="")
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(self.spawn.dispatch_config, "load", return_value=(self.config.default_config(), "default")),
            patch.object(self.spawn.subprocess, "run", return_value=completed) as run,
        ):
            self.assertEqual(self.spawn.main(argv), 0)
        worker_argv = run.call_args.args[0]
        self.assertEqual(worker_argv[0], sys.executable)
        self.assertEqual(Path(worker_argv[1]).name, "zcode_worker_bridge.py")

    def test_invalid_worker_override_reports_the_missing_contract(self):
        task = {
            "role": "worker", "task": "fail clearly",
            "ownership": ["src/example.py"], "acceptance": ["clear error"],
        }
        argv = [
            "launch", "24", "--branch", "t24-role-runtime",
            "--repository-root", str(ROOT), "--site-key", "a" * 64,
            "--task-json", json.dumps(task), "--worker-argv-json", "",
            "--provider", "provider-a", "--model", "model-a", "--api", "api",
            "--reasoning-effort", "high", "--service-tier", "standard",
        ]
        stderr = io.StringIO()
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(self.spawn.dispatch_config, "load", return_value=(self.config.default_config(), "default")),
            patch("sys.stderr", stderr),
        ):
            self.assertEqual(self.spawn.main(argv), 2)
        self.assertIn("worker command is invalid", stderr.getvalue())

    def test_default_bridge_surfaces_only_its_controlled_error(self):
        task = {
            "role": "worker", "task": "fail clearly",
            "ownership": ["src/example.py"], "acceptance": ["clear error"],
        }
        argv = [
            "launch", "24", "--branch", "t24-role-runtime",
            "--repository-root", str(ROOT), "--site-key", "a" * 64,
            "--task-json", json.dumps(task), "--provider", "provider-a",
            "--model", "model-a", "--api", "api", "--reasoning-effort", "high",
            "--service-tier", "standard",
        ]
        completed = SimpleNamespace(
            returncode=2, stdout="",
            stderr="zcode worker bridge error: app-server protocol is unsupported\nprivate detail",
        )
        stderr = io.StringIO()
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(self.spawn.dispatch_config, "load", return_value=(self.config.default_config(), "default")),
            patch.object(self.spawn.subprocess, "run", return_value=completed),
            patch("sys.stderr", stderr),
        ):
            self.assertEqual(self.spawn.main(argv), 2)
        self.assertEqual(
            stderr.getvalue().strip(),
            "zcode worker bridge error: app-server protocol is unsupported",
        )

    def test_default_bridge_environment_excludes_secrets_site_and_proxy(self):
        sentinel = {
            "MB_DISPATCH_SITE_KEY": "site-secret",
            "MB_OTHER_STATE": "state-secret",
            "API_KEY": "api-secret",
            "ACCESS_TOKEN": "token-secret",
            "HTTPS_PROXY": "proxy-secret",
            "UNRELATED_SECRET": "other-secret",
        }
        allowed = {
            "PATH": "safe-path",
            "SystemRoot": "safe-root",
            "LOCALAPPDATA": "safe-local",
            "ZCODE_CLI_PATH": "C:/safe/zcode.cjs",
            "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": "C:/safe/builtin.json",
            "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": "C:/safe/personal.json",
        }
        worker_input = '{"route":{}}'
        with patch.dict(self.spawn.os.environ, {**allowed, **sentinel}, clear=True):
            worker_env = self.spawn._worker_env(worker_input, default_bridge=True)
        self.assertEqual(
            worker_env,
            {**allowed, "MB_DISPATCH_INPUT_JSON": worker_input},
        )

        with patch.dict(
            self.bridge.os.environ,
            {**worker_env, **sentinel},
            clear=True,
        ):
            app_server_env = self.bridge.app_server_env()
        self.assertEqual(app_server_env, worker_env)
        for name in sentinel:
            self.assertNotIn(name, app_server_env)

    def test_custom_worker_keeps_existing_environment_contract(self):
        with patch.dict(
            self.spawn.os.environ,
            {"CUSTOM_COMPAT": "kept", "MB_DISPATCH_SITE_KEY": "legacy-site"},
            clear=True,
        ):
            environment = self.spawn._worker_env(
                "{}", default_bridge=False, site_key="requested-site"
            )
        self.assertEqual(environment["CUSTOM_COMPAT"], "kept")
        self.assertEqual(environment["MB_DISPATCH_SITE_KEY"], "requested-site")
        self.assertEqual(environment["MB_DISPATCH_PLATFORM"], "zcode")

    def test_bridge_handles_runtime_preferences_and_extracts_result(self):
        writes = io.StringIO()
        reads = io.StringIO("\n".join((
            json.dumps({"id": "server-1", "method": "session/requestRuntimePreferences", "params": {}}),
            json.dumps({"id": "1", "result": {"session": {"sessionId": "sess-1"}}}),
        )) + "\n")
        protocol = self.bridge.Protocol(writes, reads)
        self.assertEqual(
            protocol.request("session/create", {}),
            {"session": {"sessionId": "sess-1"}},
        )
        written = [json.loads(line) for line in writes.getvalue().splitlines()]
        self.assertEqual(written[0]["method"], "session/create")
        self.assertFalse(written[1]["result"]["memoryEnabled"])

        snapshot = {
            "messages": [{
                "info": {"role": "assistant"},
                "parts": [{"type": "text", "text": 'done\n{"status":"complete","changed_files":[],"verification":["ok"],"blockers":[]}'}],
            }]
        }
        text = self.bridge._assistant_text(snapshot)
        self.assertEqual(self.bridge._result(text)["status"], "complete")

    def test_bridge_answers_headless_host_requests_without_a_ui(self):
        writes = io.StringIO()
        reads = io.StringIO(json.dumps({"id": "1", "result": {}}) + "\n")
        protocol = self.bridge.Protocol(writes, reads)
        answered = list(self.bridge.HOST_REQUEST_RESULTS)
        rejected = list(self.bridge.HOST_REQUEST_ERRORS)
        for method in answered + rejected:
            protocol._handle_server_request({"id": "srv-" + method, "method": method, "params": {}})
        written = [json.loads(line) for line in writes.getvalue().splitlines()]
        self.assertEqual([line["id"] for line in written], ["srv-" + m for m in answered + rejected])
        for line, method in zip(written, answered + rejected):
            if method in answered:
                self.assertEqual(line["result"], self.bridge.HOST_REQUEST_RESULTS[method])
            else:
                self.assertEqual(line["error"]["code"], -32601)
                self.assertNotIn("result", line)
        self.assertEqual(
            self.bridge.HOST_REQUEST_RESULTS["interaction/requestProviderRuntimeHeaders"],
            {"headersApplied": True, "requestAuth": {}},
        )
        with self.assertRaises(self.bridge.BridgeError):
            protocol._handle_server_request({"id": "srv-other", "method": "interaction/requestPermission"})

    def test_bridge_declines_user_questions_instead_of_aborting_the_worker(self):
        # The app-server validates the answer as {action: accept|decline|cancel,
        # content?, reason?}; decline is its own "nobody answered" path.
        answer = self.bridge.HOST_REQUEST_RESULTS["interaction/requestUserInput"]
        self.assertEqual(answer["action"], "decline")
        self.assertEqual(set(answer), {"action", "reason"})
        writes = io.StringIO()
        reads = io.StringIO("")
        protocol = self.bridge.Protocol(writes, reads)
        protocol._handle_server_request(
            {"id": "srv-q", "method": "interaction/requestUserInput", "params": {"questions": []}}
        )
        self.assertEqual(json.loads(writes.getvalue()), {"id": "srv-q", "result": answer})

    def test_bridge_result_line_is_ascii_and_stdio_is_utf8(self):
        report = {
            "session_id": "sess-u",
            "result": {
                "status": "complete",
                "changed_files": ["tooling/schema_map/README.md"],
                "verification": ["py -3 smoke.py -> 通过 (exit 0)"],
                "blockers": [],
            },
        }
        stdout = io.StringIO()
        with (
            patch.object(self.bridge, "_input", return_value={}),
            patch.object(self.bridge, "run", return_value=report),
            patch("sys.stdout", stdout),
            patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(self.bridge.main(), 0)
        line = stdout.getvalue()
        self.assertTrue(line.isascii(), line)
        self.assertEqual(json.loads(line), report)
        calls = []
        fake = SimpleNamespace(reconfigure=lambda **kwargs: calls.append(kwargs))
        with patch("sys.stdout", fake), patch("sys.stderr", fake):
            self.bridge._utf8_stdio()
        self.assertEqual(calls, [{"encoding": "utf-8", "errors": "replace"}] * 2)

    def test_bridge_create_carries_reasoning_level_inside_model_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            params = self.bridge._create_params(
                {"provider": "p", "model": "m", "reasoning_effort": "high"}, Path(tmp)
            )
            self.assertEqual(
                params["model"],
                {"providerId": "p", "modelId": "m", "options": {"reasoningLevel": "high"}},
            )
            self.assertEqual(params["thoughtLevel"], "high")
            plain = self.bridge._create_params({"provider": "p", "model": "m"}, Path(tmp))
            self.assertEqual(plain["model"], {"providerId": "p", "modelId": "m"})
            self.assertNotIn("thoughtLevel", plain)
            self.assertEqual(params["workspace"]["workspaceKey"], plain["workspace"]["workspaceKey"])

    def test_bridge_reports_only_the_session_error_code(self):
        failed = {"projection": {"status": "error", "lastError": {
            "code": "model_request_failed", "message": "private detail must-not-leak"}}}
        self.assertEqual(self.bridge._error_code(failed), "model_request_failed")
        leak = {"projection": {"status": "error", "lastError": {
            "code": "private/path with spaces", "message": "x"}}}
        self.assertIsNone(self.bridge._error_code(leak))
        self.assertIsNone(self.bridge._error_code({"projection": {"status": "error"}}))
        self.assertIsNone(self.bridge._error_code({}))

    def test_bridge_turns_missing_cli_model_config_into_safe_actionable_error(self):
        writes = io.StringIO()
        reads = io.StringIO(json.dumps({
            "id": "1",
            "error": {
                "code": -32603,
                "message": "Model config is missing. Create private/path with a provider.",
                "data": {"secret": "must-not-leak"},
            },
        }) + "\n")
        protocol = self.bridge.Protocol(writes, reads)
        with self.assertRaisesRegex(
            self.bridge.BridgeError,
            "ZCode app-server model provider is not configured",
        ) as raised:
            protocol.request("session/create", {})
        self.assertNotIn("private/path", str(raised.exception))
        self.assertNotIn("must-not-leak", str(raised.exception))

    def test_launch_uses_configured_role_prompt(self):
        task = {
            "role": "worker",
            "task": "make the smallest change",
            "ownership": ["src/example.py"],
            "acceptance": ["targeted test passes"],
        }
        config = self.config.default_config()
        config["role_prompts"]["worker"] = "全局 worker 指令"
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
            "--repository-root", str(ROOT),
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
            patch.object(self.spawn, "verified_worktree", return_value=ROOT) as verify_worktree,
            patch.object(self.spawn.dispatch_config, "load", return_value=(config, "user")) as load_config,
            patch.object(self.spawn.subprocess, "run", return_value=completed) as run,
        ):
            self.assertEqual(self.spawn.main(argv), 0)
        worker_input = json.loads(run.call_args.kwargs["env"]["MB_DISPATCH_INPUT_JSON"])
        self.assertEqual(
            verify_worktree.call_args.args[0],
            self.spawn.default_worktrees_root(ROOT),
        )
        self.assertTrue(worker_input["role_prompt"].startswith("全局 worker 指令\n\n"))
        self.assertIn("普通 Markdown", worker_input["role_prompt"])
        self.assertEqual(worker_input["route"]["provider"], "provider-a")
        self.assertNotIn("api", worker_input["route"])
        load_config.assert_called_once_with()

    def test_launch_from_config_ignores_project_root_and_exposes_no_endpoint(self):
        task = {
            "role": "worker", "task": "use global route",
            "ownership": ["src/example.py"], "acceptance": ["launches"],
        }
        config = self.config.default_config()
        selected = self.config.resolve(config, "worker")[0]
        reported = {
            "session_id": "fresh-session",
            "provider": selected["provider"], "model": selected["model"],
            "reasoning_effort": selected["reasoning_effort"],
            "service_tier": selected["service_tier"],
            "api": "https://runtime-only.example",
            "result": {"status": "complete", "changed_files": [], "verification": ["ok"], "blockers": []},
        }
        argv = [
            "launch", "24", "--branch", "t24-role-runtime",
            "--worktrees-root", str(ROOT), "--repository-root", str(ROOT),
            "--project-root", str(ROOT / "some-project"),
            "--site-key", "a" * 64, "--task-json", json.dumps(task),
            "--worker-argv-json", json.dumps(["fake-worker"]), "--from-config",
        ]
        completed = SimpleNamespace(returncode=0, stdout=json.dumps(reported) + "\n", stderr="")
        stdout = io.StringIO()
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(self.spawn.dispatch_config, "load", return_value=(config, "user")) as load_config,
            patch.object(self.spawn.subprocess, "run", return_value=completed) as run,
            patch("sys.stdout", stdout),
        ):
            self.assertEqual(self.spawn.main(argv), 0)
        load_config.assert_called_once_with()
        worker_input = json.loads(run.call_args.kwargs["env"]["MB_DISPATCH_INPUT_JSON"])
        expected_route = {key: selected[key] for key in (
            "provider", "model", "reasoning_effort", "service_tier"
        )}
        self.assertEqual(worker_input["route"], expected_route)
        actual = json.loads(stdout.getvalue())["actual"]
        self.assertNotIn("api", actual)
        self.assertEqual(actual, expected_route)
        self.assertNotIn("https://runtime-only.example", stdout.getvalue())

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

    def test_launch_failure_with_session_emits_needs_reconciliation(self):
        task = {
            "role": "reviewer",
            "task": "review only",
            "ownership": ["src/example.py"],
            "acceptance": ["review json exists"],
        }
        argv = [
            "launch",
            "750",
            "--branch",
            "t750-review",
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
        reported = {
            "session_id": "sess_ffc60b69-8289-44cc-904b-7c2aa7259fd6",
            "provider": "provider-a",
            "model": "model-a",
            "reasoning_effort": "high",
            "service_tier": "standard",
        }
        stderr = io.StringIO()
        stdout = io.StringIO()
        completed = SimpleNamespace(
            returncode=2,
            stdout=(json.dumps(reported) + "\n").encode(),
            stderr=b"",
        )
        with (
            patch.object(self.spawn, "verified_worktree", return_value=ROOT),
            patch.object(
                self.spawn.dispatch_config,
                "load",
                return_value=(self.config.default_config(), "default"),
            ),
            patch.object(self.spawn.subprocess, "run", return_value=completed),
            patch("sys.stderr", stderr),
            patch("sys.stdout", stdout),
        ):
            self.assertEqual(self.spawn.main(argv), 2)
        self.assertEqual(stderr.getvalue().strip(), self.spawn.NATIVE_ERROR)
        envelope = json.loads(stdout.getvalue().strip())
        self.assertEqual(envelope["status"], "needs-reconciliation")
        self.assertEqual(envelope["stage"], "worker-exit")
        self.assertEqual(envelope["session_id"], reported["session_id"])
        self.assertEqual(envelope["role"], "reviewer")
        self.assertEqual(envelope["issue"], 750)

    def test_api_help_stays_offline(self):
        stderr = io.StringIO()
        stdout = io.StringIO()
        with (
            patch.object(self.api, "_load_client", side_effect=AssertionError("must stay offline")),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
        ):
            with self.assertRaises(SystemExit) as raised:
                self.api.main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("board", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")

    def test_isolated_spawn_entry_imports_under_dash_I(self):
        completed = __import__("subprocess").run(
            [sys.executable, "-I", str(SCRIPTS / "spawn.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        # #96: sibling import bootstrap must work under -I (dispatch_config found).
        self.assertNotIn("No module named 'dispatch_config'", completed.stderr)
        if sys.version_info < (3, 11):
            # Clean-clone CI may still be on 3.10; mb_dispatch_core.state uses typing.Self.
            self.assertIn("Self", completed.stderr)
            return
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("launch", completed.stdout)


    def test_result_with_endpoint_metadata_is_rejected(self):
        secret_values = (
            "endpoint=https://must-not-leak.example",
            "apiKey=private-value",
            "token=private-value",
            "authorization=Bearer private-value",
            "headers={private-value}",
        )
        for secret in secret_values:
            with self.subTest(secret=secret):
                with self.assertRaises(self.spawn.NativeDispatchError) as raised:
                    self.spawn._result({"result": {
                        "status": "complete", "changed_files": ["safe.py"],
                        "verification": [{"message": [secret]}], "blockers": [],
                    }})
                self.assertEqual(str(raised.exception), self.spawn.NATIVE_ERROR)
                self.assertNotIn(secret, str(raised.exception))

    def test_result_allows_ordinary_pr_and_test_urls(self):
        result = {
            "status": "complete",
            "changed_files": ["safe.py"],
            "verification": [
                "PR: https://gitea.example/repo/pulls/42",
                "report: https://ci.example/runs/7",
            ],
            "blockers": [],
        }
        self.assertEqual(self.spawn._result({"result": result}), result)

    def test_global_load_aligns_saved_routes_to_current_zcode_catalog(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.write_zcode_catalog(root)
            catalog = self.config.read_zcode_models(root)
            user_config = self.config.default_config(catalog)
            user_config["active_mode"] = "flash-all"
            self.config.save(user_config, scope="user", home=root)
            loaded, source = self.config.load(root / "ignored-project", home=root)
            self.assertEqual((loaded["active_mode"], source), ("flash-all", "user"))
            self.assertEqual(loaded["models"], catalog)

    def test_new_zcode_model_is_available_without_changing_saved_route(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.write_zcode_catalog(root)
            config = self.config.default_config(self.config.read_zcode_models(root))
            chosen = config["models"][0]["id"]
            config["modes"]["tier"]["roles"]["worker"] = [chosen]
            self.config.save(config, home=root)
            self.write_zcode_catalog(root, {
                "provider-a": {"name": "Team A", "models": {
                    "model-flash": {"name": "Flash"},
                    "model-strong": {"name": "Strong"},
                    "brand-new": {"name": "New"},
                }}
            })
            loaded, _ = self.config.load(home=root)
            self.assertIn("provider-a::brand-new", {item["id"] for item in loaded["models"]})
            self.assertEqual(loaded["modes"]["tier"]["roles"]["worker"], [chosen])

    def test_stale_saved_route_blocks_spawn_load_and_is_reported_to_ui(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.write_zcode_catalog(root)
            config = self.config.default_config(self.config.read_zcode_models(root))
            stale = config["models"][0]["id"]
            valid = config["models"][1]["id"]
            config["modes"]["tier"]["roles"]["worker"] = [stale, valid]
            self.config.save(config, home=root)
            self.write_zcode_catalog(root, {
                "provider-a": {"name": "Team A", "models": {
                    "model-flash": {}, "model-strong": {},
                }, "zcode": {"deletedModels": ["model-flash"]}}
            })
            with self.assertRaisesRegex(self.config.ConfigError, "全局配置页面重新选择"):
                self.config.load(home=root)
            editable, source, errors = self.config.load_for_control(home=root)
            self.assertEqual(source, "user")
            self.assertTrue(any(error.startswith("tier/worker:") for error in errors))
            self.assertTrue(any(stale in error for error in errors))
            self.assertEqual(editable["modes"]["tier"]["roles"]["worker"], [valid])

    def test_invalid_single_model_configuration_is_rejected(self):
        config = self.config.default_config()
        config["modes"]["single-model"]["roles"]["reviewer"] = ["z-ai::GLM-5.3"]
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

        config = self.config.default_config()
        config["modes"]["single-model"]["roles"]["reviewer"].append("z-ai::GLM-5.3")
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

    def test_single_model_requires_a_flash_model(self):
        config = self.config.default_config()
        for role in self.config.ROLES:
            config["modes"]["single-model"]["roles"][role] = [
                "deepseek::deepseek-flash"
            ]
        self.config.validate(config)

        for role in self.config.ROLES:
            config["modes"]["single-model"]["roles"][role] = ["z-ai::GLM-5.3"]
        with self.assertRaisesRegex(self.config.ConfigError, "纯 Flash"):
            self.config.validate(config)
        config["active_mode"] = "single-model"
        with self.assertRaisesRegex(self.config.ConfigError, "纯 Flash"):
            self.config.resolve(config, "worker")
        with tempfile.TemporaryDirectory() as raw, patch.object(
            self.config, "read_zcode_models", return_value=config["models"]
        ), self.assertRaisesRegex(self.config.ConfigError, "纯 Flash"):
            self.config.save(config, home=Path(raw))

    def test_unavailable_model_entry_is_rejected(self):
        config = self.config.default_config()
        config["models"][0]["enabled"] = False
        with self.assertRaises(self.config.ConfigError):
            self.config.validate(config)

    def test_control_page_is_global_with_read_only_zcode_catalog(self):
        page = (SCRIPTS.parent / "assets" / "control.html").read_text(encoding="utf-8")
        for element_id in (
            "reload", "save", "rolePrompts", "models", "routeWarning",
            "aboutPlatform", "aboutSkill", "aboutScope", "aboutPath", "aboutRelated",
            "currentMode",
        ):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn("全局调度配置", page)
        self.assertIn("适用于所有项目", page)
        self.assertIn("技能包", page)
        self.assertIn("mb-dispatch（native）", page)
        self.assertIn("mb-dispatch-any 是 Codex/.agents 通用调度技能", page)
        self.assertIn("全局配置存储位置", page)
        for label in (
            "'A','按难度分配'", "'B','Flash 执行'", "'C','全员 Flash'",
            "'D','纯 Flash（单模型）'",
        ):
            self.assertIn(label, page)
        self.assertIn("'当前：'+active[0]+' · '+active[1]", page)
        self.assertIn("当前：D · 纯 Flash · ", page)
        self.assertIn('role="status" aria-live="polite"', page)
        self.assertIn('aria-label="工作模式选择"', page)
        self.assertIn('aria-pressed="${id===cfg.active_mode}"', page)
        self.assertIn("cfg.models.filter(isFlash)", page)
        self.assertIn(
            "dirty(); renderModes(); renderRoutes(); return;",
            page,
        )
        self.assertIn("ZCode 模型库（只读）", page)
        self.assertIn("重新读取 ZCode 模型", page)
        self.assertIn("派单已阻断", page)
        self.assertIn("data-role-prompt", page)
        self.assertIn("el('rolePrompts').oninput", page)
        for forbidden in (
            "project-picker", "activeProject", "保存到当前项目", "API 地址",
            "data-edit", "data-delete", "addModel", "apiKey", "baseURL",
        ):
            self.assertNotIn(forbidden, page)

    def test_control_api_loads_and_saves_global_only(self):
        handler = object.__new__(self.control.ControlHandler)
        handler.path = "/api/config?token=test&project=ignored"
        handler.server = SimpleNamespace(token="test")
        response = {}
        handler._json = lambda status, payload: response.update(
            status=status, payload=payload
        )
        with patch.object(
            self.control.dispatch_config, "load_for_control",
            return_value=(self.config.default_config(), "user", []),
        ) as load_config:
            handler.do_GET()
        self.assertEqual(response["status"], 200)
        self.assertEqual(response["payload"]["catalog_source"], "ZCode")
        self.assertEqual(response["payload"]["route_errors"], [])
        self.assertEqual(response["payload"]["about"]["platform"], "ZCode")
        self.assertEqual(response["payload"]["about"]["skill"], "mb-dispatch")
        self.assertEqual(response["payload"]["about"]["variant"], "native")
        self.assertEqual(response["payload"]["about"]["scope"], "全局唯一，适用于所有项目")
        self.assertEqual(
            Path(response["payload"]["about"]["config_path"]),
            self.config.user_path(),
        )
        self.assertIn("Codex/.agents", response["payload"]["about"]["related_skill"])
        self.assertNotIn("project", response["payload"])
        load_config.assert_called_once_with()

        raw = json.dumps({"scope": "project", "project": "ignored", "config": {}}).encode()
        handler.headers = SimpleNamespace(
            get_content_type=lambda: "application/json",
            get=lambda name, default=None: str(len(raw)) if name == "Content-Length" else default,
        )
        handler.rfile = io.BytesIO(raw)
        with patch.object(self.control.dispatch_config, "save") as save_config:
            handler.do_POST()
        self.assertEqual(response["status"], 400)
        self.assertIn("only global", response["payload"]["error"])
        save_config.assert_not_called()


if __name__ == "__main__":
    unittest.main()
